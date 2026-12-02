# Positions -> distance -> key rate -> QBER -> key pools, every tick.

from __future__ import annotations

import math
from dataclasses import dataclass

from world.kd_model import key_rate
from world.key_pool import KeyPool, BLOCK_BITS
from world.qkd_link import QKDLink

DEFAULT_CAPACITY_BITS = 100_000     # ASSUMPTION: ~390 AES-256 blocks of buffer per link
DEFAULT_MAX_RANGE_M = 1_500.0       # ASSUMPTION: beyond this, no QKD link at all
DEFAULT_MOVE_SPEED_MPS = 0.5        # ASSUMPTION: faster than hover jitter => "moving"


def link_key(a: str, b: str) -> tuple:
    # Canonical (sorted) name of the link between two nodes, so (A,B) == (B,A).
    return tuple(sorted((a, b)))


def _distance(p, q) -> float:
    return math.sqrt(sum((pi - qi) ** 2 for pi, qi in zip(p, q)))


@dataclass
class LinkState:
    # Latest known state of one link (refreshed by every update()).
    distance_m: float = 0.0
    key_rate_bps: float = 0.0     # nominal k(d) for this tick (0 if the link is down)
    fill_bits: float = 0.0        # key actually added to the pool this tick
    qber_est: float = 0.0
    qber_true: float = 0.0
    moving: bool = False
    suspect: bool = False
    down: bool = False
    down_reason: str = ""
    alarm: bool = False           # an alarm fired THIS tick


class LinkManager:
    def __init__(self, links, capacity_bits: float = DEFAULT_CAPACITY_BITS,
                 reserve_fraction: float = 0.20, prefill_fraction: float = 0.0,
                 max_range_m: float = DEFAULT_MAX_RANGE_M,
                 move_speed_mps: float = DEFAULT_MOVE_SPEED_MPS,
                 rate_scale: float = 1.0, seed=0, qkd_kwargs: dict = None):
        # links : iterable of (node_a, node_b) pairs that carry QKD equipment.
        if not 0.0 <= prefill_fraction <= 1.0:
            raise ValueError("prefill_fraction must be in [0, 1]")
        qkd_kwargs = dict(qkd_kwargs or {})

        self.links = []
        for a, b in links:
            if a == b:
                raise ValueError(f"a link needs two different nodes, got ({a}, {b})")
            lk = link_key(a, b)
            if lk not in self.links:
                self.links.append(lk)

        self.max_range_m = max_range_m
        self.move_speed_mps = move_speed_mps
        self.rate_scale = rate_scale
        self.time = 0.0

        self.pools = {}
        self.qkd = {}
        self.state = {}
        for lk in self.links:
            pool = KeyPool(capacity_bits, reserve_fraction)
            pool.fill(prefill_fraction * capacity_bits)
            self.pools[lk] = pool
            self.qkd[lk] = QKDLink(seed=f"{seed}:{lk[0]}-{lk[1]}", **qkd_kwargs)
            self.state[lk] = LinkState()
        self._prev_positions = {}

    # accessors
    def _lk(self, a: str, b: str) -> tuple:
        lk = link_key(a, b)
        if lk not in self.pools:
            raise KeyError(f"no QKD link between {a} and {b}")
        return lk

    def pool(self, a: str, b: str) -> KeyPool:
        return self.pools[self._lk(a, b)]

    def link(self, a: str, b: str) -> QKDLink:
        return self.qkd[self._lk(a, b)]

    def link_state(self, a: str, b: str) -> LinkState:
        return self.state[self._lk(a, b)]

    def neighbors(self, node: str) -> set:
        # Nodes that share a QKD link with `node`.
        return {b if a == node else a for a, b in self.links if node in (a, b)}

    # attack injection
    def set_eavesdropper(self, a: str, b: str, fraction: float) -> None:
        self.qkd[self._lk(a, b)].set_eavesdropper(fraction)

    def clear_eavesdropper(self, a: str, b: str) -> None:
        self.qkd[self._lk(a, b)].clear_eavesdropper()

    # the tick
    def update(self, positions: dict, dt: float = 1.0) -> list:
        # Advance every link by one tick of `dt` seconds.
        if dt <= 0:
            raise ValueError("dt must be positive")

        moving_nodes = set()
        for node, pos in positions.items():
            prev = self._prev_positions.get(node)
            if prev is not None and _distance(prev, pos) / dt > self.move_speed_mps:
                moving_nodes.add(node)

        events = []
        for lk in self.links:
            a, b = lk
            st = self.state[lk]
            st.alarm = False
            st.fill_bits = 0.0
            st.key_rate_bps = 0.0

            if a not in positions or b not in positions:
                st.down, st.down_reason = True, "node_missing"
                continue

            dist = _distance(positions[a], positions[b])
            st.distance_m = dist
            if dist > self.max_range_m:
                st.down, st.down_reason = True, "out_of_range"
                continue

            st.down, st.down_reason = False, ""
            st.moving = a in moving_nodes or b in moving_nodes
            rate = key_rate(dist, moving=st.moving, scale=self.rate_scale)
            res = self.qkd[lk].process_round(rate * dt, dist, st.moving)
            self.pools[lk].fill(res.kept_bits)

            st.key_rate_bps = rate
            st.fill_bits = res.kept_bits
            st.qber_est = res.qber_est
            st.qber_true = res.qber_true
            st.suspect = res.suspect
            st.alarm = res.alarm
            if res.flagged_now:
                events.append(("flagged", lk))
            if res.cleared_now:
                events.append(("cleared", lk))

        self._prev_positions = dict(positions)
        self.time += dt
        return events

    # what the rest of the system reads
    def snapshot(self) -> dict:
        # {link: {...}} for routing, agents, and metrics.
        out = {}
        for lk in self.links:
            st, pool = self.state[lk], self.pools[lk]
            out[lk] = {
                "distance": st.distance_m,
                "key_rate": st.key_rate_bps,          # nominal k(d), bps
                "fill_rate": st.fill_bits,            # bits actually added last tick
                "level": pool.level,
                "fullness": pool.fullness(),
                "qber": st.qber_est,
                "suspect": st.suspect,
                "down": st.down,
                "usable": not (st.suspect or st.down),
                "has_min_key": pool.level >= BLOCK_BITS,
                "moving": st.moving,
            }
        return out

    def total_depletions(self) -> int:
        # Draws that left a pool at exactly zero (rare; see KeyPool). Prefer shortfalls.
        return sum(p.depletion_events for p in self.pools.values())

    def total_shortfalls(self) -> int:
        # Requests refused for lack of key, summed over all links: messages that lost QKD protection.
        return sum(p.shortfalls for p in self.pools.values())

    def summary(self) -> dict:
        return {lk: {"pool": repr(self.pools[lk]), "shortfalls": self.pools[lk].shortfalls,
                     "qkd": self.qkd[lk].stats()}
                for lk in self.links}


# demo
if __name__ == "__main__":
    BASE = (150.0, 520.0, 0.0)
    D1 = (0.0, 0.0, 50.0)
    H1_HOME = (150.0, 220.0, 60.0)

    lm = LinkManager(links=[("D1", "H1"), ("H1", "BASE")], prefill_fraction=0.5, seed=7)
    COMMANDS_PER_SEC = 25          # each takes one 256-bit block from the H1-BASE pool

    print("Demo: D1 -- H1 -- BASE.  Steady command traffic drains the H1-BASE pool.")
    print("  t=20..34 eavesdropper taps H1-BASE (80%);  t=45..64 H1 flies 100 m toward BASE\n")
    print(f"{'t':>3} {'dist m':>7} {'k(d) bps':>9} {'QBER est':>9} {'status':>10} "
          f"{'pool bits':>10} {'cmds ok':>8}  note")

    h1 = H1_HOME
    for t in range(0, 80):
        if t == 20:
            lm.set_eavesdropper("H1", "BASE", 0.8)
        if t == 35:
            lm.clear_eavesdropper("H1", "BASE")
        if 45 <= t < 65:                       # fly 5 m/s toward BASE for 20 s = 100 m
            h1 = (h1[0], h1[1] + 5.0, h1[2])

        events = lm.update({"D1": D1, "H1": h1, "BASE": BASE}, dt=1.0)

        pool = lm.pool("H1", "BASE")
        ok = sum(pool.consume(BLOCK_BITS, is_command=True) for _ in range(COMMANDS_PER_SEC))
        st = lm.link_state("H1", "BASE")
        status = "SUSPECT" if st.suspect else ("moving" if st.moving else "ok")
        note = ", ".join(f"{name.upper()}" for name, _ in events)
        if t % 5 == 0 or events:
            print(f"{t:>3} {st.distance_m:>7.0f} {st.key_rate_bps:>9,.0f} "
                  f"{st.qber_est:>9.1%} {status:>10} {pool.level:>10,.0f} "
                  f"{ok:>5}/{COMMANDS_PER_SEC}  {note}")

    print(f"\nRefused requests (shortfalls): {lm.total_shortfalls()}   "
          f"exact-zero depletions: {lm.total_depletions()}")
    print(f"H1-BASE link stats: {lm.link('H1', 'BASE').stats()}")
