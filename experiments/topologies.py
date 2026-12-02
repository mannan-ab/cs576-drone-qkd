# Network layouts: demo, mesh and random topologies.

from __future__ import annotations

import math
import random

from agent.agent import demo_topology


def demo() -> dict:
    return demo_topology()


def mesh() -> dict:
    t = demo_topology()
    t["links"] = list(t["links"]) + [("D1", "D2"), ("D3", "D4")]
    return t


def _connected(nodes, links) -> bool:
    adj = {n: set() for n in nodes}
    for a, b in links:
        adj[a].add(b)
        adj[b].add(a)
    seen, stack = set(), [next(iter(nodes))]
    while stack:
        u = stack.pop()
        if u not in seen:
            seen.add(u)
            stack.extend(adj[u] - seen)
    return len(seen) == len(nodes)


def generate(n_drones: int, seed: int = 0, hub_share: float = 0.25,
             link_range_m: float = 420.0, min_sep_m: float = 120.0) -> dict:
    # A random but realistic layout: BASE on the ground; hubs on an arc 250-320 m out; field drones scattered 450-750 m out in a widening fan.
    if n_drones < 3:
        raise ValueError("need at least 3 drones")
    rng = random.Random(seed)
    n_hubs = max(2, round(n_drones * hub_share))
    n_field = n_drones - n_hubs
    def place(pos, fn):
        for _ in range(400):
            p = fn()
            if all(math.dist(p, q) >= min_sep_m for k, q in pos.items() if k != "BASE"):
                return p
        return None

    grow = max(1.0, math.sqrt(n_drones / 8.0))
    for _attempt in range(200):
        pos = {"BASE": (0.0, 0.0, 0.0)}
        spread = min(math.pi * 0.9, 0.35 * n_hubs)
        ok = True
        for i in range(n_hubs):
            a = -spread / 2 + spread * (i + 0.5) / n_hubs + rng.uniform(-0.05, 0.05)
            r = rng.uniform(250, 320)
            p = (r * math.sin(a), r * math.cos(a), 60.0)
            pos[f"H{i + 1}"] = p
        for i in range(n_field):
            fspread = min(math.pi * 0.95, 0.30 * n_field + 0.3)

            def draw():
                a = -fspread / 2 + fspread * rng.random()
                r = rng.uniform(450, 450 + 300 * grow)
                return (r * math.sin(a), r * math.cos(a), 50.0)
            p = place(pos, draw)
            if p is None:
                ok = False
                break
            pos[f"D{i + 1}"] = p
        if not ok:
            continue

        hubs = [f"H{i + 1}" for i in range(n_hubs)]
        field = [f"D{i + 1}" for i in range(n_field)]
        links = set()
        for h in hubs:
            links.add(("BASE", h))
        for a, b in zip(hubs, hubs[1:]):
            links.add(tuple(sorted((a, b))))
        for d in field:
            near = sorted((math.dist(pos[d], pos[o]), o) for o in pos
                          if o not in (d, "BASE"))
            for dist, o in near[:3]:
                if dist <= link_range_m:
                    links.add(tuple(sorted((d, o))))
        if _connected(list(pos), links) and all(
                any(d in lk for lk in links) for d in field):
            return {"positions": pos, "links": sorted(links), "hubs": hubs,
                    "gateway": "BASE", "field": field}
    raise RuntimeError("could not generate a connected layout; try another seed")


if __name__ == "__main__":
    for n in (6, 20, 50):
        t = generate(n, seed=1)
        lens = [math.dist(t["positions"][a], t["positions"][b]) for a, b in t["links"]]
        print(f"{n:>3} drones: {len(t['hubs'])} hubs, {len(t['field'])} field, "
              f"{len(t['links'])} links, link length {min(lens):.0f}-{max(lens):.0f} m "
              f"(mean {sum(lens) / len(lens):.0f})")
