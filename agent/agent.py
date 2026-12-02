# Per-drone agent: local hardware view, link-state map, routing, scheduling and repositioning.

from __future__ import annotations

import argparse
import math
import multiprocessing as mp
import time
from collections import Counter
from dataclasses import dataclass

from agent.link_state import (Advert, DataMsg, NetworkMap, SimNetwork, UdpTransport,
                              decode, encode)
from agent.reposition import RepositionConfig, RepositionController
from agent.routing import Router
from agent.scheduler import QKD, Scheduler
from traffic.generator import COMMAND, ROUTINE, TELEMETRY, TIER_NAMES, TrafficGenerator
from world.link_manager import LinkManager, link_key

# the drone's view of its own equipment


class Hardware:
    # Everything one drone can see and do with its own equipment. The agent uses ONLY this.

    def position(self):
        raise NotImplementedError

    def battery(self) -> float:
        raise NotImplementedError

    def links(self) -> dict:
        # MY links only: {peer: {fullness, key_rate, has_min_key, suspect, down, distance}}.
        raise NotImplementedError

    def fullness(self, peer: str) -> float:
        raise NotImplementedError

    def consume(self, peer: str, bits: float, is_command: bool) -> bool:
        # Draw key from the pool shared with `peer`. False if refused.
        raise NotImplementedError

    def goto(self, target) -> None:
        # Ask the flight stack to fly to `target` (x, y, z).
        raise NotImplementedError

    def trusted(self, peer: str) -> bool:
        # False while my link to `peer` is flagged (QBER alarm) or down.
        info = self.links().get(peer)
        return bool(info) and not (info["suspect"] or info["down"])


class WorldHardware(Hardware):
    # Hardware backed by the simulated world: a LinkManager plus a flight model.

    def __init__(self, node: str, lm: LinkManager, flight: "KinematicFlight"):
        self.node, self.lm, self.flight = node, lm, flight

    def position(self):
        return self.flight.position(self.node)

    def battery(self) -> float:
        return self.flight.battery_of(self.node)

    def links(self) -> dict:
        snap = self.lm.snapshot()
        out = {}
        for peer in self.lm.neighbors(self.node):
            s = snap[link_key(self.node, peer)]
            out[peer] = {"distance": s["distance"], "key_rate": s["key_rate"],
                         "fullness": s["fullness"], "level": s["level"],
                         "has_min_key": s["has_min_key"], "suspect": s["suspect"],
                         "down": s["down"], "qber": s["qber"]}
        return out

    def fullness(self, peer: str) -> float:
        return self.lm.pool(self.node, peer).fullness()

    def consume(self, peer: str, bits: float, is_command: bool) -> bool:
        # The key-management system never releases key from a flagged or dead link:
        # that key cannot be trusted, so a message can never be protected with it.
        state = self.lm.link_state(self.node, peer)
        pool = self.lm.pool(self.node, peer)
        if state.suspect or state.down:
            pool.shortfalls += 1
            return False
        return pool.consume(bits, is_command)

    def goto(self, target) -> None:
        self.flight.goto(self.node, target)

    def trusted(self, peer: str) -> bool:
        st = self.lm.link_state(self.node, peer)
        return not (st.suspect or st.down)


class KinematicFlight:
    # Stand-in for a flight stack: drones move in a straight line toward a target at constant speed and drain battery.

    HOVER_DRAIN_PCT_PER_S = 0.02        # ASSUMPTION: a light drone, ~83 min hover
    MOVE_DRAIN_PCT_PER_S = 0.04         # ASSUMPTION: extra while flying
    # Tian et al. (PRL 2024): their octocopter carrying the full QKD payload flew for more
    # than 40 minutes. Hubs carry QKD gear, so we give them a 40-minute battery.
    QKD_HUB_HOVER_DRAIN_PCT_PER_S = 100.0 / (40 * 60)

    def __init__(self, positions: dict, fixed=(), speed_mps: float = 5.0,
                 hover_drain: dict = None):
        self._pos = {n: tuple(float(v) for v in p) for n, p in positions.items()}
        self._target = {}
        self._fixed = set(fixed)
        self._battery = {n: 100.0 for n in positions}
        self._hover_drain = dict(hover_drain or {})
        self.speed = speed_mps
        self.distance_flown = {n: 0.0 for n in positions}
        self.move_seconds = {n: 0.0 for n in positions}

    def goto(self, node: str, target) -> None:
        if node in self._fixed or node not in self._pos:
            return
        self._target[node] = tuple(float(v) for v in target)

    def step(self, dt: float) -> None:
        for node in list(self._pos):
            if node in self._fixed:
                continue
            drain = self._hover_drain.get(node, self.HOVER_DRAIN_PCT_PER_S)
            tgt = self._target.get(node)
            if tgt is not None:
                p = self._pos[node]
                d = math.dist(p, tgt)
                move = min(d, self.speed * dt)
                if d < 1e-9 or move >= d:
                    self._pos[node] = tgt
                    del self._target[node]
                else:
                    f = move / d
                    self._pos[node] = tuple(a + f * (b - a) for a, b in zip(p, tgt))
                self.distance_flown[node] += move
                self.move_seconds[node] += dt
                drain += self.MOVE_DRAIN_PCT_PER_S
            self._battery[node] = max(0.0, self._battery[node] - drain * dt)

    def remove(self, node: str) -> None:
        self._pos.pop(node, None)
        self._target.pop(node, None)

    def positions(self) -> dict:
        return dict(self._pos)

    def position(self, node: str):
        return self._pos[node]

    def battery_of(self, node: str) -> float:
        return self._battery.get(node, 0.0)


# the agent
@dataclass
class AgentConfig:
    routing: str = "key_aware"          # "shortest" | "key_aware"
    use_refresh: bool = True            # key refresh (session keys) vs a block per message
    use_priority: bool = True           # tiers, reserve, graceful degradation
    reposition: bool = True             # hubs may fly toward more key
    hop_limit: int = 12                 # messages are dropped after this many hops (loops)
    map_max_age: int = 5                # ticks before a silent drone is forgotten
    dead_after: int = 3                 # silent neighbour => report its link as down
    reposition_cfg: RepositionConfig = None
    reserve_fraction: float = 0.20      # command-only share of every pool (with priority on)


class Agent:
    def __init__(self, node: str, hardware: Hardware, transport, config: AgentConfig = None,
                 home=None, is_hub: bool = False, seed=0):
        self.node = node
        self.hw = hardware
        self.transport = transport
        self.cfg = config or AgentConfig()
        self.map = NetworkMap(node, self.cfg.map_max_age)
        reserve = self.cfg.reserve_fraction if self.cfg.use_priority else 0.0
        self.router = Router(self.cfg.routing, reserve_fraction=reserve, seed=f"{seed}:{node}")
        self.scheduler = Scheduler(self.cfg.use_refresh, self.cfg.use_priority,
                                   skip_below=self.cfg.reserve_fraction)
        self.repo = RepositionController(home or hardware.position(), self.cfg.reposition_cfg,
                                         enabled=is_hub and self.cfg.reposition)
        self.last_heard = {}             # neighbour -> tick we last received anything from it
        self.delivered = []              # messages that reached me as their destination
        self.drops = Counter()
        self.counters = Counter()
        self.moves = []
        self.links_view = {}             # my merged picture of every link I know about
        self._hw_links = {}
        self._own_adv = None
        self._seq = 0
        self._tick = 0
        self._now = 0.0
        self._queue = []
        self._inbox_adv = []
        self._inbox_data = []
        # Optional measurement hook: observer(node, next_hop, msg, verdict, now). Used only by
        # the experiment harness to record ground-truth metrics; the agent never reads it.
        self.observer = None

    # receiving
    def _pull(self) -> None:
        for frm, raw in self.transport.poll():
            self.last_heard[frm] = self._tick
            try:
                msg = decode(raw)
            except ValueError:
                self.counters["malformed"] += 1
                continue
            if isinstance(msg, Advert):
                self._inbox_adv.append((frm, msg))
            else:
                self._inbox_data.append(msg)

    # building my adverts
    def _reports(self, hw_links: dict) -> list:
        out = []
        for peer, info in sorted(hw_links.items()):
            silent = (self._tick > self.cfg.dead_after and
                      self._tick - self.last_heard.get(peer, 0) > self.cfg.dead_after)
            out.append({"peer": peer, "fullness": round(info["fullness"], 4),
                        "key_rate": round(info["key_rate"], 1),
                        "has_min_key": bool(info["has_min_key"]),
                        "suspect": bool(info["suspect"]),
                        "down": bool(info["down"] or silent)})
        return out

    def _refresh_view(self, hw_links: dict) -> None:
        self._hw_links = hw_links
        self.links_view = self.map.links()
        self.router.begin_tick(self.links_view)

    # phase 1: control plane
    def control_phase(self, tick: int, now: float) -> None:
        self._tick, self._now = tick, now
        self._pull()
        hw_links = self.hw.links()
        peers = [p for p, i in hw_links.items() if not i["down"]]

        for frm, adv in self._inbox_adv:                     # news from neighbours
            if adv.origin != self.node and self.map.accept(adv, tick):
                self.counters["adverts_accepted"] += 1
                raw = encode(adv)
                for p in peers:                              # flood it onward
                    if p != frm and p != adv.origin:
                        self.transport.send(p, raw, delay=1)
                        self.counters["adverts_forwarded"] += 1
        self._inbox_adv = []

        self._seq += 1                                       # my own advert (also a heartbeat)
        self._own_adv = Advert(self.node, self._seq, list(self.hw.position()),
                               self._reports(hw_links), now)
        self.map.accept(self._own_adv, tick)
        raw = encode(self._own_adv)
        for p in peers:
            self.transport.send(p, raw, delay=1)
            self.counters["adverts_sent"] += 1

        self.map.expire(tick)                                # forget drones that went silent
        self._refresh_view(hw_links)

    # traffic
    def originate(self, msg: DataMsg) -> None:
        self._queue.append(msg)
        self.counters["originated"] += 1

    # phase 2: data plane
    def data_phase(self, tick: int, now: float) -> int:
        # Handle queued and arrived messages. Returns how many were handled.
        self._tick, self._now = tick, now
        self._pull()
        batch = self._queue + self._inbox_data
        self._queue, self._inbox_data = [], []
        if not batch:
            return 0
        hw_links = self.hw.links()                           # live view of MY links
        if self._own_adv is not None:
            self._own_adv.links = self._reports(hw_links)
        self._refresh_view(hw_links)
        for msg in batch:
            self._handle(msg)
        return len(batch)

    def _handle(self, msg: DataMsg) -> None:
        if msg.dst == self.node:
            self.delivered.append({"msg_id": msg.msg_id, "tier": msg.tier, "hops": msg.hops,
                                   "qkd_hops": msg.qkd_hops, "t": self._now,
                                   "degraded": msg.degraded,
                                   "path": msg.visited + [self.node]})
            return
        if msg.ttl <= 0 or msg.hops >= self.cfg.hop_limit:
            self.drops["ttl"] += 1
            return
        route = self.router.route(self.node, msg.dst, msg.tier, avoid=msg.visited)
        if route is None:
            self.drops["no_route"] += 1
            return
        info = self._hw_links.get(route.next_hop)
        if info is None or info["down"]:
            self.drops["link_down"] += 1
            return
        verdict = self.scheduler.protect(msg.tier, route.next_hop, self.hw, self._now)
        if self.observer is not None:
            self.observer(self.node, route.next_hop, msg, verdict, self._now)
        msg.hops += 1
        msg.ttl -= 1
        msg.visited.append(self.node)
        if verdict == QKD:
            msg.qkd_hops += 1
        if route.degraded:
            msg.degraded = True
        self.transport.send(route.next_hop, encode(msg), delay=0)
        self.counters["forwarded"] += 1

    # phase 3: maintenance
    def maintenance_phase(self, tick: int, now: float) -> None:
        if not self.repo.enabled:
            return
        hw_links = self.hw.links()
        pos = self.map.positions()
        neighbor_pos = {p: pos[p] for p in hw_links if p in pos}
        others = {n: p for n, p in pos.items() if n != self.node}
        decision = self.repo.decide(now, self.hw.position(), self.hw.battery(),
                                    hw_links, neighbor_pos, others)
        if decision is not None:
            self.hw.goto(decision.target)
            self.moves.append((now, decision.target, decision.reason))

    def known_nodes(self) -> set:
        return self.map.alive_nodes()


# local simulation harness
def demo_topology() -> dict:
    # BASE (ground) -- two hubs -- four field drones.
    return {
        "positions": {"BASE": (300, 0, 0), "H1": (150, 250, 60), "H2": (450, 250, 60),
                      "D1": (0, 500, 50), "D2": (250, 500, 50),
                      "D3": (350, 500, 50), "D4": (500, 500, 50)},
        "links": [("BASE", "H1"), ("BASE", "H2"), ("H1", "H2"),
                  ("H1", "D1"), ("H1", "D2"), ("H1", "D3"),
                  ("H2", "D2"), ("H2", "D3"), ("H2", "D4")],
        "hubs": ["H1", "H2"], "gateway": "BASE", "field": ["D1", "D2", "D3", "D4"],
    }


class Simulation:
    # Runs every agent in lock-step against one simulated world.

    def __init__(self, config: AgentConfig = None, topology: dict = None, load: float = 300.0,
                 seed: int = 1, rate_scale: float = 1.0, capacity_bits: float = 100_000,
                 prefill: float = 0.5, loss: float = 0.0, warmup_ticks: int = 6,
                 record_trace: bool = True, flight=None):
        self.cfg = config or AgentConfig()
        self.topo = topology or demo_topology()
        self.gateway = self.topo["gateway"]
        self.warmup_ticks = warmup_ticks
        self.dt = 1.0
        # No priority scheduling => no protected reserve either (a fair naive baseline).
        reserve = self.cfg.reserve_fraction if self.cfg.use_priority else 0.0
        self.lm = LinkManager(self.topo["links"], capacity_bits=capacity_bits,
                              reserve_fraction=reserve, prefill_fraction=prefill,
                              rate_scale=rate_scale, seed=seed)
        # `flight` swaps the flight model: None = KinematicFlight; an object with the same
        # interface (flight/px4_flight.PX4Flight, flight/trajectory.ReplayFlight ...); or a
        # callable (positions, fixed, hover_drain) -> such an object.
        hover = {h: KinematicFlight.QKD_HUB_HOVER_DRAIN_PCT_PER_S for h in self.topo["hubs"]}
        if flight is None:
            self.flight = KinematicFlight(self.topo["positions"], fixed=[self.gateway],
                                          hover_drain=hover)
        elif callable(flight) and not hasattr(flight, "positions"):
            self.flight = flight(self.topo["positions"], [self.gateway], hover)
        else:
            self.flight = flight
        self.net = SimNetwork(loss=loss, seed=seed)
        self.agents = {}
        for node, pos in self.topo["positions"].items():
            self.agents[node] = Agent(node, WorldHardware(node, self.lm, self.flight),
                                      self.net.endpoint(node), self.cfg, home=pos,
                                      is_hub=node in self.topo["hubs"], seed=seed)
            self.agents[node].observer = self._observe
        self.alive = set(self.agents)
        self.traffic = TrafficGenerator(self.topo["field"], self.gateway, load, seed)
        self.records = {}                # msg_id -> (tier, created_t)
        self.endpoints = {}              # msg_id -> (source, dest)
        self.log = []                    # (t, text)
        self.events = []                 # structured: {"t", "kind", ...}
        self.attacks = []                # {"link", "start", "end", "frac", "flagged", "cleared"}
        self.attack_hops = []            # sensitive hops over an attacked link: (t, link, verdict)
        self.flagged_key_hops = 0        # QKD hops that drew key from a flagged link (must be 0)
        self.record_trace = record_trace
        self.trace = []                  # per tick: link fullness/rate/suspect, hub pos/battery
        self._tick = 0

    # ground-truth measurement (never visible to agents)
    def _observe(self, node, nxt, msg, verdict, now):
        if msg.tier == ROUTINE:
            return
        lk = link_key(node, nxt)
        if verdict == QKD and self.lm.state[lk].suspect:
            self.flagged_key_hops += 1
        if self.lm.qkd[lk].eve_fraction > 0:
            self.attack_hops.append((now, lk, verdict))

    # scenario events
    def apply_event(self, ev, t):
        kind = ev[1]
        if kind == "eavesdrop":
            _, _, a, b, frac = ev
            self.lm.set_eavesdropper(a, b, frac)
            self.log.append((t, f"ATTACK  eavesdropper taps {a}-{b} ({frac:.0%})"))
            self.attacks.append({"link": link_key(a, b), "start": t, "end": None, "frac": frac,
                                 "flagged": None, "cleared": None})
        elif kind == "clear":
            self.lm.clear_eavesdropper(ev[2], ev[3])
            self.log.append((t, f"attack on {ev[2]}-{ev[3]} stops"))
            for at in self.attacks:
                if at["link"] == link_key(ev[2], ev[3]) and at["end"] is None:
                    at["end"] = t
        elif kind == "kill":
            node = ev[2]
            self.alive.discard(node)
            self.flight.remove(node)
            self.log.append((t, f"FAILURE drone {node} lost"))
        else:
            raise ValueError(f"unknown event kind {kind!r}")
        self.events.append({"t": t, "kind": kind, "args": list(ev[2:])})

    # the loop
    def tick(self, k: int, t: float) -> None:
        # Advance the whole network by one tick (k = tick number, t = scenario time, which is negative during warm-up).
        self.flight.step(self.dt)
        positions = self.flight.positions()
        self.net.set_positions(positions)
        self.net.begin_tick(k)
        for ev in self.lm.update(positions, self.dt):
            self.log.append((t, f"link {ev[1][0]}-{ev[1][1]} {ev[0].upper()}"))
            for at in self.attacks:
                if at["link"] == ev[1]:
                    if ev[0] == "flagged" and at["flagged"] is None:
                        at["flagged"] = t
                    elif ev[0] == "cleared" and at["flagged"] is not None \
                            and at["cleared"] is None and at["end"] is not None:
                        at["cleared"] = t
        if self.record_trace and t >= 0:
            snap = self.lm.snapshot()
            self.trace.append({
                "t": t,
                "links": {f"{a}-{b}": (round(v["fullness"], 4), round(v["key_rate"], 1),
                                       v["suspect"], v["down"]) for (a, b), v in snap.items()},
                "hubs": {h: (tuple(round(c, 1) for c in positions[h]),
                             round(self.flight.battery_of(h), 3))
                         for h in self.topo["hubs"] if h in positions}})
        live = [self.agents[n] for n in sorted(self.alive)]
        for a in live:
            a.control_phase(k, t)
        if t >= 0:
            for m in self.traffic.step(t, self.dt):
                if m.source in self.alive:
                    self.records[m.msg_id] = (m.tier, t)
                    self.endpoints[m.msg_id] = (m.source, m.dest)
                    self.agents[m.source].originate(
                        DataMsg(m.msg_id, m.tier, m.size_bits, m.source, m.dest, t,
                                ttl=self.cfg.hop_limit))
        for _ in range(20):                           # let messages travel hop by hop
            if sum(a.data_phase(k, t) for a in live) == 0:
                break
        for a in live:
            a.maintenance_phase(k, t)

    def run(self, duration_s: int = 90, events=()) -> "Results":
        events = sorted(events, key=lambda e: e[0])
        ei = 0
        for k in range(self.warmup_ticks + int(duration_s)):
            t = float(k - self.warmup_ticks)
            while ei < len(events) and events[ei][0] <= t:
                self.apply_event(events[ei], t)
                ei += 1
            self.tick(k, t)
        return Results(self)


class Results:
    def __init__(self, sim: Simulation):
        delivered = {}
        for a in sim.agents.values():
            for d in a.delivered:
                delivered[d["msg_id"]] = d
        self.per_tier = {}
        self.windows = {}
        for tier in (COMMAND, TELEMETRY, ROUTINE):
            ids = [i for i, (tr, _) in sim.records.items() if tr == tier]
            got = [delivered[i] for i in ids if i in delivered]
            prot = [d for d in got if d["hops"] > 0 and d["qkd_hops"] == d["hops"]]
            self.per_tier[tier] = {
                "originated": len(ids), "delivered": len(got), "protected": len(prot),
                "mean_hops": (sum(d["hops"] for d in got) / len(got)) if got else 0.0}
        for i, (tier, created) in sim.records.items():
            if tier == ROUTINE:
                continue
            w = int(created // 10) * 10
            o, p = self.windows.get(w, (0, 0))
            d = delivered.get(i)
            ok = d is not None and d["hops"] > 0 and d["qkd_hops"] == d["hops"]
            self.windows[w] = (o + 1, p + (1 if ok else 0))
        self.shortfalls = sim.lm.total_shortfalls()
        self.drops = sum((a.drops for a in sim.agents.values()), Counter())
        self.net = dict(sim.net.stats)
        self.moves = [(a.node, *m) for a in sim.agents.values() for m in a.moves]
        self.log = sorted(sim.log)
        self.flown_m = sum(sim.flight.distance_flown.values())
        self.sim = sim
        self._delivered = delivered

        # per-second sensitive series: second -> [sent, protected]
        self.series = {}
        for i, (tier, created) in sim.records.items():
            if tier == ROUTINE:
                continue
            sec = int(created)
            d = delivered.get(i)
            ok = d is not None and d["hops"] > 0 and d["qkd_hops"] == d["hops"]
            row = self.series.setdefault(sec, [0, 0])
            row[0] += 1
            row[1] += 1 if ok else 0

        # latency proxy: hops per delivered sensitive message
        sens = [delivered[i] for i, (tr, _) in sim.records.items()
                if tr != ROUTINE and i in delivered]
        self.mean_sensitive_hops = (sum(d["hops"] for d in sens) / len(sens)) if sens else 0.0

        # battery: what each hub used, and the part caused by flying (repositioning)
        f = sim.flight
        self.hub_battery_used = {h: round(100.0 - f.battery_of(h), 3) for h in sim.topo["hubs"]}
        move_drain = getattr(f, "MOVE_DRAIN_PCT_PER_S", KinematicFlight.MOVE_DRAIN_PCT_PER_S)
        self.reposition_battery_pct = round(sum(
            f.move_seconds.get(h, 0.0) * move_drain for h in sim.topo["hubs"]), 3)

        # attacks
        self.flagged_key_hops = sim.flagged_key_hops
        self.attacks = []
        for at in sim.attacks:
            end = at["end"] if at["end"] is not None else float(max(self.series or [0]) + 1)
            hops = [(t, v) for t, lk, v in sim.attack_hops
                    if lk == at["link"] and at["start"] <= t < end]
            unprot = sum(1 for _, v in hops if v != QKD)
            last = max((t for t, _ in hops), default=None)
            if last is None:
                reroute = 0.0                       # no sensitive message ever crossed it
            elif last >= end - 5:
                reroute = None                      # traffic kept using it: never rerouted
            else:
                reroute = last - at["start"] + 1.0
            self.attacks.append({
                "link": "-".join(at["link"]), "start": at["start"], "end": at["end"],
                "detection_s": (None if at["flagged"] is None
                                else at["flagged"] - at["start"]),
                "reroute_s": reroute,
                "sensitive_hops_over_attacked_link": len(hops),
                "unprotected_hops_over_attacked_link": unprot,
                "trust_restored_s_after_attack": (None if at["cleared"] is None
                                                   or at["end"] is None
                                                   else at["cleared"] - at["end"])})

        # failures
        self.failures = []
        for ev in sim.events:
            if ev["kind"] != "kill":
                continue
            node, tf = ev["args"][0], ev["t"]
            cut = [i for i, (sv, dv) in sim.endpoints.items()
                   if node in (sv, dv) and sim.records[i][1] >= tf]
            lost = sum(1 for i in cut if i not in delivered)
            self.failures.append({"node": node, "t": tf,
                                  "recovery_s": self.recovery_time(tf, exclude=node),
                                  "holds_above_90pct_s": self.holds_for(tf, exclude=node),
                                  "messages_to_lost_drone_undeliverable": lost})

    def protected_series(self, exclude: str = None) -> dict:
        # second -> fraction of sensitive messages protected; optionally ignore messages to or from one node (e.g.
        sim, out = self.sim, {}
        for i, (tier, created) in sim.records.items():
            if tier == ROUTINE:
                continue
            if exclude is not None and exclude in sim.endpoints.get(i, ()):
                continue
            d = self._delivered.get(i)
            ok = d is not None and d["hops"] > 0 and d["qkd_hops"] == d["hops"]
            row = out.setdefault(int(created), [0, 0])
            row[0] += 1
            row[1] += 1 if ok else 0
        return {s: p / n for s, (n, p) in out.items() if n}

    def recovery_time(self, t_fail: float, exclude: str = None, tol: float = 0.02,
                      window: int = 5):
        # Seconds after t_fail until protection (for drones still reachable) is back -- and stays back -- within `tol` of its level in the 20 s before the failure, judged on 5-second means.
        ser = self.protected_series(exclude)
        before = [ser[s] for s in range(int(t_fail) - 20, int(t_fail)) if s in ser]
        if not before:
            return None
        base = sum(before) / len(before)
        last = max(ser)
        bad = []
        for s in range(int(t_fail), last - window + 2):
            win = [ser[x] for x in range(s, s + window) if x in ser]
            if len(win) == window and sum(win) / window < base - tol:
                bad.append(s)
        if not bad:
            return 0.0
        if max(bad) + window > last - 5:
            return None                          # degraded right up to the end of the run
        return float(max(bad) + window - t_fail)

    def holds_for(self, t_fail: float, level: float = 0.90, exclude: str = None,
                  window: int = 5):
        # Seconds after t_fail until the 5-s mean protection first falls below `level` (for drones still reachable).
        ser = self.protected_series(exclude)
        last = max(ser) if ser else int(t_fail)
        for s in range(int(t_fail), last - window + 2):
            win = [ser[x] for x in range(s, s + window) if x in ser]
            if len(win) == window and sum(win) / window < level:
                return float(s - t_fail)
        return None

    def row(self) -> dict:
        # One flat dict of headline metrics (for CSV).
        at = self.attacks[0] if self.attacks else {}
        fl = self.failures[0] if self.failures else {}
        return {
            "commands_pct": round(self.rate(COMMAND), 3),
            "telemetry_pct": round(self.rate(TELEMETRY), 3),
            "sensitive_pct": round(self.sensitive_rate(), 3),
            "delivery_pct": round(self.delivery_rate(), 3),
            "refused_requests": self.shortfalls,
            "mean_sensitive_hops": round(self.mean_sensitive_hops, 4),
            "moves": len(self.moves),
            "flown_m": round(self.flown_m, 1),
            "reposition_battery_pct": self.reposition_battery_pct,
            "flagged_key_hops": self.flagged_key_hops,
            "detection_s": at.get("detection_s"),
            "reroute_s": at.get("reroute_s"),
            "unprotected_hops_over_attacked_link": at.get("unprotected_hops_over_attacked_link"),
            "recovery_s": fl.get("recovery_s"),
            "holds_above_90pct_s": fl.get("holds_above_90pct_s"),
            "hop_limit_drops": self.drops.get("ttl", 0),
        }

    def rate(self, tier: int) -> float:
        s = self.per_tier[tier]
        return 100.0 * s["protected"] / s["originated"] if s["originated"] else 0.0

    def sensitive_rate(self) -> float:
        o = sum(self.per_tier[t]["originated"] for t in (COMMAND, TELEMETRY))
        p = sum(self.per_tier[t]["protected"] for t in (COMMAND, TELEMETRY))
        return 100.0 * p / o if o else 0.0

    def delivery_rate(self) -> float:
        o = sum(s["originated"] for s in self.per_tier.values())
        d = sum(s["delivered"] for s in self.per_tier.values())
        return 100.0 * d / o if o else 0.0


# demos
ATTACK_EVENTS = [(40, "eavesdrop", "BASE", "H1", 0.8), (60, "clear", "BASE", "H1")]


def run_scenario(duration: int = 90, load: float = 300.0, seed: int = 1) -> None:
    print("Scenario: BASE - H1/H2 - D1..D4, full system (key-aware + refresh + priority +"
          " repositioning)")
    print(f"load {load:.0f} msgs/s, {duration}s; eavesdropper taps BASE-H1 from t=40 to t=60\n")
    res = Simulation(AgentConfig(), load=load, seed=seed).run(duration, ATTACK_EVENTS)
    print("Events:")
    for t, text in res.log:
        print(f"  t={t:>4.0f}s  {text}")
    for node, t, target, reason in sorted(res.moves, key=lambda m: m[1]):
        print(f"  t={t:>4.0f}s  {node} flies to ({target[0]:.0f}, {target[1]:.0f}, "
              f"{target[2]:.0f})  [{reason}]")
    print("\nSensitive messages (commands + telemetry) fully QKD-protected, per 10 s window:")
    for w in sorted(res.windows):
        o, p = res.windows[w]
        bar = "#" * int(30 * p / o) if o else ""
        print(f"  t={w:>3}-{w + 10:<3}  {100 * p / o if o else 0:>5.1f}%  {bar}")
    print_summary(res)


def print_summary(res: Results) -> None:
    print(f"\n{'tier':>10} {'sent':>7} {'delivered':>10} {'QKD-protected':>14} {'rate':>7} "
          f"{'avg hops':>9}")
    for tier in (COMMAND, TELEMETRY):
        s = res.per_tier[tier]
        print(f"{TIER_NAMES[tier]:>10} {s['originated']:>7} {s['delivered']:>10} "
              f"{s['protected']:>14} {res.rate(tier):>6.1f}% {s['mean_hops']:>9.2f}")
    r = res.per_tier[ROUTINE]
    print(f"{'routine':>10} {r['originated']:>7} {r['delivered']:>10} {'(standard enc.)':>14}")
    print(f"\nSensitive protected: {res.sensitive_rate():.1f}%   delivery: "
          f"{res.delivery_rate():.1f}%   key requests refused: {res.shortfalls}   "
          f"drops: {dict(res.drops) or 'none'}")


def _cfg(routing, refresh, priority, reposition):
    return AgentConfig(routing=routing, use_refresh=refresh, use_priority=priority,
                       reposition=reposition)


ABLATION = [
    ("1 naive: shortest, QKD for all", _cfg("shortest", False, False, False)),
    ("2 shortest + priorities only", _cfg("shortest", False, True, False)),
    ("3 naive + key refresh", _cfg("shortest", True, False, False)),
    ("4 + priority scheduling", _cfg("shortest", True, True, False)),
    ("4r  ...with random multipath instead", _cfg("random_multipath", True, True, False)),
    ("5 + key-aware routing", _cfg("key_aware", True, True, False)),
    ("6 + repositioning (full)", _cfg("key_aware", True, True, True)),
]


def run_compare(duration: int = 90, load: float = 300.0, seed: int = 1,
                rate_scale: float = 1.0) -> None:
    print(f"Same traffic, same attack, same seed -- {duration}s, {load:.0f} msgs/s, "
          f"key rate x{rate_scale}; eavesdropper on BASE-H1 t=40-60\n")
    print(f"{'configuration':<34} {'commands':>9} {'telemetry':>10} {'sensitive':>10} "
          f"{'refused':>8} {'moves':>6}")
    for name, cfg in ABLATION:
        res = Simulation(cfg, load=load, seed=seed, rate_scale=rate_scale).run(
            duration, ATTACK_EVENTS)
        print(f"{name:<34} {res.rate(COMMAND):>8.1f}% {res.rate(TELEMETRY):>9.1f}% "
              f"{res.sensitive_rate():>9.1f}% {res.shortfalls:>8} {len(res.moves):>6}")


# real processes over real UDP
def _udp_worker(node, ports, topo, ticks, period, out_q):
    # One OS process = one drone. Its world is a private replica of the (static) layout.
    lm = LinkManager(topo["links"], prefill_fraction=0.5, seed=1)
    flight = KinematicFlight(topo["positions"], fixed=list(topo["positions"]))
    transport = UdpTransport(node, ports[node], ports)
    agent = Agent(node, WorldHardware(node, lm, flight), transport,
                  AgentConfig(reposition=False), is_hub=False)
    for k in range(ticks):
        lm.update(flight.positions(), 1.0)
        agent.control_phase(k, float(k))
        time.sleep(period)
    agent._pull()
    route = agent.router.route(node, topo["gateway"], TELEMETRY) if node != topo["gateway"] \
        else None
    out_q.put((node, sorted(agent.known_nodes()), len(agent.links_view),
               route.path if route else None, dict(agent.counters)))
    transport.close()


def run_udp_demo(ticks: int = 25, period: float = 0.2) -> bool:
    topo = demo_topology()
    nodes = sorted(topo["positions"])
    print(f"Launching {len(nodes)} separate OS processes, one per drone, talking over UDP "
          f"on localhost.\nEach starts knowing only its own links. Running {ticks} ticks "
          f"({ticks * period:.0f}s)...\n")
    ports = UdpTransport.free_ports(nodes)
    q = mp.Queue()
    procs = [mp.Process(target=_udp_worker, args=(n, ports, topo, ticks, period, q))
             for n in nodes]
    for p in procs:
        p.start()
    rows = sorted(q.get(timeout=60) for _ in nodes)
    for p in procs:
        p.join(timeout=10)
    n_links = len(topo["links"])
    print(f"{'drone':>6} {'learned about':>14} {'links known':>12} {'path to BASE':<26} "
          f"{'adverts sent/fwd':>17}")
    ok = True
    for node, known, nlinks, path, c in rows:
        ok &= (len(known) == len(nodes) and nlinks == n_links)
        print(f"{node:>6} {len(known):>10}/{len(nodes)} {nlinks:>9}/{n_links} "
              f"{(' > '.join(path) if path else '-'):<26} "
              f"{c.get('adverts_sent', 0):>8}/{c.get('adverts_forwarded', 0):<8}")
    print("\nEvery drone reconstructed the whole network from messages alone."
          if ok else "\nSome drones had not converged yet (try more ticks).")
    return ok


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the drone agents.")
    ap.add_argument("--compare", action="store_true", help="baselines vs the full system")
    ap.add_argument("--udp-demo", action="store_true", help="separate processes over UDP")
    ap.add_argument("--duration", type=int, default=90)
    ap.add_argument("--load", type=float, default=300.0, help="messages per second")
    ap.add_argument("--rate-scale", type=float, default=1.0, help="scale key rates (sweep)")
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    if args.udp_demo:
        run_udp_demo()
    elif args.compare:
        run_compare(args.duration, args.load, args.seed, args.rate_scale)
    else:
        run_scenario(args.duration, args.load, args.seed)


if __name__ == "__main__":
    main()
