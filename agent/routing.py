# Path selection: shortest, random multipath and key-aware Dijkstra with hysteresis.

from __future__ import annotations

import heapq
import math
import random
from collections import deque
from dataclasses import dataclass

from traffic.generator import COMMAND, TELEMETRY

INF = math.inf

HOP_COST = 1.0
ALPHA = 4.0               # ASSUMPTION: weight on pool emptiness
BETA = 0.5                # ASSUMPTION: weight on slow key rate
REF_RATE_BPS = 8_000.0    # ASSUMPTION: a "typical" link rate (rate term = BETA at this rate)
HYSTERESIS = 0.20         # keep the current path unless the best is >20% cheaper
TELEMETRY_MARGIN = 0.02   # ASSUMPTION: telemetry needs >2% of the pool above the reserve


# link cost functions
# A link is a dict: {"fullness", "key_rate", "has_min_key", "suspect", "down"}.
def key_aware_cost(link: dict, reserve: float = 0.0) -> float:
    # `reserve` is the share of every pool kept for commands only.
    if link["down"] or link["suspect"] or not link["has_min_key"] or link["key_rate"] <= 0:
        return INF
    fullness = min(1.0, max(0.0, link["fullness"]))
    if reserve > 0.0:
        fullness = (fullness - reserve) / (1.0 - reserve)
        if fullness <= TELEMETRY_MARGIN:
            return INF
    emptiness = 1.0 - fullness
    return HOP_COST + ALPHA * emptiness ** 2 + BETA * REF_RATE_BPS / link["key_rate"]


def hop_cost(link: dict) -> float:
    # Naive cost: every usable hop costs 1. Ignores key level and the suspect flag.
    return INF if link["down"] else HOP_COST


def safe_hop_cost(link: dict) -> float:
    # Hop count, but a link flagged as eavesdropped is avoided (key-aware fallback).
    return INF if (link["down"] or link["suspect"]) else HOP_COST


def link_key(a: str, b: str) -> tuple:
    return (a, b) if a <= b else (b, a)


# shortest path
def build_adjacency(links: dict, cost_fn) -> dict:
    # {node: [(neighbor, cost), ...]} from a {(a, b): link} map, skipping infinite costs.
    adj = {}
    for (a, b), link in links.items():
        c = cost_fn(link)
        if c == INF:
            continue
        adj.setdefault(a, []).append((b, c))
        adj.setdefault(b, []).append((a, c))
    for node in adj:
        adj[node].sort()                      # deterministic: by neighbor name
    return adj


def shortest_path(adj: dict, src: str, dst: str, avoid=frozenset()):
    # Dijkstra.
    if src == dst:
        return [src], 0.0
    dist = {src: 0.0}
    prev = {}
    done = set()
    heap = [(0.0, src)]
    while heap:
        d, u = heapq.heappop(heap)
        if u in done:
            continue
        done.add(u)
        if u == dst:
            break
        for v, c in adj.get(u, ()):
            if v in avoid:
                continue
            nd = d + c
            if nd < dist.get(v, INF) - 1e-12:
                dist[v] = nd
                prev[v] = u
                heapq.heappush(heap, (nd, v))
    if dst not in prev:
        return None, INF
    path = [dst]
    while path[-1] != src:
        path.append(prev[path[-1]])
    path.reverse()
    return path, dist[dst]


def path_cost(links: dict, path: list, cost_fn) -> float:
    total = 0.0
    for a, b in zip(path, path[1:]):
        link = links.get(link_key(a, b))
        if link is None:
            return INF
        total += cost_fn(link)
    return total


# the router (one per agent)
@dataclass
class Route:
    path: list
    next_hop: str
    cost: float
    degraded: bool = False     # key was wanted but no key-aware path existed


class Router:
    POLICIES = ("shortest", "key_aware", "random_multipath")

    def __init__(self, policy: str = "key_aware", hysteresis: float = HYSTERESIS,
                 reserve_fraction: float = 0.0, seed=0):
        if policy not in self.POLICIES:
            raise ValueError(f"policy must be one of {self.POLICIES}")
        self.policy = policy
        self.rng = random.Random(seed)      # only used by random_multipath
        self.hysteresis = hysteresis
        self.reserve = reserve_fraction     # command-only share of every pool
        self._links = {}
        self._adj = {}            # per-tick cache: kind -> adjacency
        self._cache = {}          # per-tick cache: (me, dst, kind) -> Route
        self._current = {}        # hysteresis memory: (me, dst, kind) -> path

    def begin_tick(self, links: dict) -> None:
        # Give the router this agent's current view of the network (call once per round).
        self._links = links
        self._adj = {}
        self._cache = {}
        self._hops = {}

    def _hop_distances(self, dst: str, avoid: frozenset) -> dict:
        # Fewest-hops distance from every node to `dst` (BFS), never passing `avoid`.
        key = (dst, avoid)
        if key not in self._hops:
            adj = self._adjacency("plain")
            dist, q = {dst: 0}, deque([dst])
            while q:
                u = q.popleft()
                for v, _ in adj.get(u, ()):
                    if v not in dist and v not in avoid:
                        dist[v] = dist[u] + 1
                        q.append(v)
            self._hops[key] = dist
        return self._hops[key]

    def _random_multipath(self, me: str, dst: str, avoid: frozenset):
        # Random walk down the fewest-hops gradient: a random equal-cost path.
        dist = self._hop_distances(dst, avoid)
        if me not in dist:
            return None
        path = [me]
        while path[-1] != dst:
            u = path[-1]
            nxt = sorted(v for v, _ in self._adjacency("plain").get(u, ())
                         if dist.get(v) == dist[u] - 1)
            path.append(self.rng.choice(nxt))
        return Route(path, path[1], float(len(path) - 1), False)

    def _cost_fn(self, kind: str):
        if kind == "key":                       # commands: may use the reserve
            return key_aware_cost
        if kind == "keytel":                    # telemetry: may not
            return lambda link: key_aware_cost(link, self.reserve)
        if kind == "safe":                      # no key needed, but stay off flagged links
            return safe_hop_cost
        return hop_cost

    def _adjacency(self, kind: str) -> dict:
        if kind not in self._adj:
            self._adj[kind] = build_adjacency(self._links, self._cost_fn(kind))
        return self._adj[kind]

    def _search(self, me: str, dst: str, kind: str, avoid=frozenset()):
        # Best path for this kind, applying hysteresis. Returns (path, cost) or (None, INF).
        cost_fn = self._cost_fn(kind)
        best, best_cost = shortest_path(self._adjacency(kind), me, dst, avoid)
        memo = (me, dst, kind)
        if best is None:
            self._current.pop(memo, None)
            return None, INF
        cur = self._current.get(memo)
        if cur is not None and cur != best and not (set(cur[1:]) & avoid):
            cur_cost = path_cost(self._links, cur, cost_fn)
            if cur_cost < INF and cur_cost <= best_cost * (1.0 + self.hysteresis):
                best, best_cost = cur, cur_cost          # not clearly worse: stay put
        self._current[memo] = best
        return best, best_cost

    def route(self, me: str, dst: str, tier: int, avoid=()):
        # Route for a message of this tier from `me` to `dst`, or None if unreachable.
        if me == dst:
            return Route([me], me, 0.0)
        avoid = frozenset(avoid)
        if self.policy == "random_multipath":
            return self._random_multipath(me, dst, avoid)     # fresh choice per message
        if self.policy == "key_aware":
            kind = {COMMAND: "key", TELEMETRY: "keytel"}.get(tier, "safe")
        else:
            kind = "plain"
        ck = (me, dst, kind, avoid)
        if ck in self._cache:
            return self._cache[ck]

        path, cost = self._search(me, dst, kind, avoid)
        degraded = False
        if path is None and kind != "plain":
            # Fallbacks, in order:
            #  1. fewest hops avoiding flagged links;
            #  2. the same, but allowed to go BACK through a drone this message already
            #     visited. Needed because news of a flag takes a tick to spread: a neighbour
            #     that has not heard yet may hand me a message whose only clean way on is back
            #     through it. (It cannot ping-pong: that neighbour then has me in its
            #     visited set and goes another way; hop_limit bounds it regardless.)
            #  3. any path at all (the message still travels under standard encryption).
            for fallback, av in (("safe", avoid), ("safe", frozenset()), ("plain", avoid)):
                if fallback == kind and av is avoid:
                    continue
                path, cost = self._search(me, dst, fallback, av)
                if path is not None:
                    degraded = kind in ("key", "keytel")
                    break
        route = Route(path, path[1], cost, degraded) if path else None
        self._cache[ck] = route
        return route
