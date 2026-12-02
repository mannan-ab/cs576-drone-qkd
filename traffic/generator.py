# Poisson message generator for command, telemetry and routine traffic.

from __future__ import annotations

import math
import random
from dataclasses import dataclass

COMMAND, TELEMETRY, ROUTINE = 1, 2, 3
TIER_NAMES = {COMMAND: "command", TELEMETRY: "telemetry", ROUTINE: "routine"}

# ASSUMPTIONS (illustrative): message sizes in bits and the share of each tier.
TIER_SIZE_BITS = {COMMAND: 800, TELEMETRY: 8_000, ROUTINE: 80_000}
DEFAULT_WEIGHTS = {COMMAND: 0.15, TELEMETRY: 0.35, ROUTINE: 0.50}


@dataclass
class Message:
    msg_id: int
    tier: int
    size_bits: int
    source: str
    dest: str
    created_t: float


class TrafficGenerator:
    def __init__(self, nodes, gateway: str, load_per_sec: float = 20.0, seed=0,
                 weights: dict = None):
        # nodes : the field nodes that exchange traffic with the gateway.
        self.nodes = [n for n in nodes if n != gateway]
        if not self.nodes:
            raise ValueError("need at least one non-gateway node")
        if load_per_sec < 0:
            raise ValueError("load_per_sec cannot be negative")
        self.gateway = gateway
        self.load = float(load_per_sec)
        self.rng = random.Random(seed)
        self.weights = dict(weights or DEFAULT_WEIGHTS)
        self._tiers = sorted(self.weights)
        self._w = [self.weights[t] for t in self._tiers]
        self._next_id = 0

    def step(self, t: float, dt: float) -> list:
        # Return the Messages that arrive during [t, t + dt).
        out = []
        for _ in range(self._poisson(self.load * dt)):
            tier = self.rng.choices(self._tiers, weights=self._w)[0]
            node = self.rng.choice(self.nodes)
            src, dst = (self.gateway, node) if tier == COMMAND else (node, self.gateway)
            out.append(Message(self._next_id, tier, TIER_SIZE_BITS[tier], src, dst, t))
            self._next_id += 1
        return out

    def _poisson(self, lam: float) -> int:
        # Poisson sample: Knuth's method for small lambda, normal approximation for large.
        if lam <= 0:
            return 0
        if lam > 30:
            return max(0, int(round(self.rng.gauss(lam, math.sqrt(lam)))))
        limit, k, p = math.exp(-lam), 0, 1.0
        while True:
            p *= self.rng.random()
            if p <= limit:
                return k
            k += 1
