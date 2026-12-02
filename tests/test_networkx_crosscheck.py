# Cross-check: the agents' own Dijkstra (agent/routing.py, dependency-free so it can run on a
# drone) finds paths exactly as cheap as NetworkX's reference implementation, on random
# networks with random key-pool states. Skipped if NetworkX is not installed.

import random

import pytest

nx = pytest.importorskip("networkx")

from agent.routing import (INF, build_adjacency, hop_cost, key_aware_cost, path_cost,  # noqa
                           safe_hop_cost, shortest_path)
from experiments.topologies import generate  # noqa: E402


def random_links(seed):
    rng = random.Random(seed)
    topo = generate(rng.choice([8, 12, 20, 30]), seed=seed)
    links = {}
    for a, b in topo["links"]:
        lk = (a, b) if a <= b else (b, a)
        full = rng.random()
        links[lk] = {"fullness": full, "key_rate": rng.uniform(500, 80_000),
                     "has_min_key": full > 0.01, "suspect": rng.random() < 0.1,
                     "down": rng.random() < 0.05}
    return topo, links


@pytest.mark.parametrize("seed", range(25))
@pytest.mark.parametrize("cost_name", ["key_aware", "key_aware_tel", "hop", "safe"])
def test_dijkstra_matches_networkx(seed, cost_name):
    cost_fn = {"key_aware": key_aware_cost, "key_aware_tel": lambda l: key_aware_cost(l, 0.2),
               "hop": hop_cost, "safe": safe_hop_cost}[cost_name]
    topo, links = random_links(seed)
    g = nx.Graph()
    for (a, b), link in links.items():
        c = cost_fn(link)
        if c < INF:
            g.add_edge(a, b, weight=c)
    adj = build_adjacency(links, cost_fn)
    for src in topo["field"][:5]:
        ours, cost = shortest_path(adj, src, "BASE")
        if src not in g or "BASE" not in g or not nx.has_path(g, src, "BASE"):
            assert ours is None
            continue
        ref = nx.dijkstra_path_length(g, src, "BASE", weight="weight")
        assert cost == pytest.approx(ref, rel=1e-9)
        assert path_cost(links, ours, cost_fn) == pytest.approx(ref, rel=1e-9)
        assert ours[0] == src and ours[-1] == "BASE"
        assert all(g.has_edge(u, v) for u, v in zip(ours, ours[1:]))
