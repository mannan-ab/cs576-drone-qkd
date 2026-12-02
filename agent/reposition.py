# Key-aware repositioning: move a starved hub to a candidate spot that raises key supply.

from __future__ import annotations

import math
from dataclasses import dataclass

from world.kd_model import key_rate


@dataclass
class RepositionConfig:
    low_fullness: float = 0.20
    trigger_s: float = 30.0
    recover_fullness: float = 0.60
    recover_s: float = 90.0
    cooldown_s: float = 60.0
    step_m: float = 50.0
    leash_m: float = 200.0
    min_sep_m: float = 20.0
    max_range_m: float = 1500.0
    min_battery_pct: float = 30.0
    move_cost_pct: float = 1.0
    speed_mps: float = 5.0
    min_gain: float = 0.02
    stay_s: float = 60.0
    motion_factor: float = 0.89          # key-rate multiplier while moving (matches kd_model)
    return_home: bool = True


@dataclass
class Decision:
    target: tuple
    reason: str
    gain_bps: float = 0.0


class RepositionController:
    def __init__(self, home, config: RepositionConfig = None, enabled: bool = True):
        self.home = tuple(float(v) for v in home)
        self.cfg = config or RepositionConfig()
        self.enabled = enabled
        self._low_since = {}
        self._healthy_since = None
        self._next_ok = -math.inf
        self.moves = []                  # log of (time, target, reason)

    # main entry point
    def decide(self, now: float, pos, battery: float, links: dict, neighbor_pos: dict,
               others_pos: dict):
        # pos : my current (x, y, z) links : MY links, {peer: {"fullness", "suspect", "down", ...}} neighbor_pos : {peer: (x, y, z)} for my link partners (from adverts) others_pos : {node: (x, y, z)} for every other known drone (separation check) Returns a Decision, or None to stay put.
        if not self.enabled:
            return None
        pos = tuple(pos)
        self._track(now, links)
        if now < self._next_ok:
            return None
        if battery < self.cfg.min_battery_pct + self.cfg.move_cost_pct:
            return None

        starving = sorted(p for p, t0 in self._low_since.items()
                          if now - t0 >= self.cfg.trigger_s)
        if starving:
            return self._relocate(now, pos, links, neighbor_pos, others_pos, starving)
        return self._go_home(now, pos, others_pos)

    # tracking
    def _track(self, now: float, links: dict) -> None:
        usable = {p: i for p, i in links.items() if not (i["suspect"] or i["down"])}
        for peer, info in links.items():
            if peer in usable and info["fullness"] <= self.cfg.low_fullness:
                self._low_since.setdefault(peer, now)
            else:
                self._low_since.pop(peer, None)
        healthy = bool(usable) and all(
            i["fullness"] >= self.cfg.recover_fullness for i in usable.values())
        if healthy:
            if self._healthy_since is None:
                self._healthy_since = now
        else:
            self._healthy_since = None

    # scoring and legality
    def _score(self, where, links: dict, neighbor_pos: dict):
        # Weighted key supply if the hub hovered at `where`; None if a link would break.
        total = 0.0
        for peer, info in links.items():
            if info["suspect"] or info["down"] or peer not in neighbor_pos:
                continue
            d = math.dist(where, neighbor_pos[peer])
            if d > self.cfg.max_range_m:
                return None
            weight = max(0.05, 1.0 - info["fullness"])
            total += weight * key_rate(d)
        return total

    def _legal(self, cand, others_pos: dict, check_leash: bool = True) -> bool:
        if check_leash and math.dist(cand, self.home) > self.cfg.leash_m + 1e-9:
            return False
        return all(math.dist(cand, p) >= self.cfg.min_sep_m for p in others_pos.values())

    def _candidates(self, pos):
        step = self.cfg.step_m
        for k in range(8):
            a = k * math.pi / 4.0
            yield (pos[0] + step * math.cos(a), pos[1] + step * math.sin(a), pos[2])

    # the two kinds of move
    def _relocate(self, now, pos, links, neighbor_pos, others_pos, starving):
        current = self._score(pos, links, neighbor_pos)
        if not current or current <= 0:
            return None
        best = None
        for cand in self._candidates(pos):
            if not self._legal(cand, others_pos):
                continue
            s = self._score(cand, links, neighbor_pos)
            if s is not None and (best is None or s > best[0]):
                best = (s, cand)
        if best is None:
            return None
        gain = best[0] - current
        transit_s = self.cfg.step_m / self.cfg.speed_mps
        key_lost = (1.0 - self.cfg.motion_factor) * current * transit_s
        if gain < self.cfg.min_gain * current or gain * self.cfg.stay_s <= key_lost:
            return None
        return self._commit(now, best[1], "starved: " + ",".join(starving), gain)

    def _go_home(self, now, pos, others_pos):
        if not self.cfg.return_home or self._healthy_since is None:
            return None
        if now - self._healthy_since < self.cfg.recover_s:
            return None
        away = math.dist(pos, self.home)
        if away <= 5.0:
            return None
        f = min(self.cfg.step_m, away) / away
        target = tuple(p + f * (h - p) for p, h in zip(pos, self.home))
        if not self._legal(target, others_pos, check_leash=False):
            return None
        return self._commit(now, target, "healthy: returning home", 0.0)

    def _commit(self, now, target, reason, gain) -> Decision:
        self._next_ok = now + self.cfg.cooldown_s
        self.moves.append((now, target, reason))
        return Decision(target, reason, gain)
