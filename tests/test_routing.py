import pytest
from agent.routing import (key_aware_cost, hop_cost, build_adjacency, shortest_path, path_cost,
                           Router, INF, HYSTERESIS, TELEMETRY_MARGIN)
from traffic.generator import COMMAND, TELEMETRY, ROUTINE


def L(f=0.9, r=7500.0, sus=False, down=False, mk=True):
    return {"fullness": f, "key_rate": r, "suspect": sus, "down": down, "has_min_key": mk}


# A diamond: D2 reaches BASE through H1 or H2 (a tie); D1 only through H1.
def diamond(over=None):
    links = {("BASE", "H1"): L(), ("BASE", "H2"): L(), ("D2", "H1"): L(),
             ("D2", "H2"): L(), ("D1", "H1"): L()}
    links.update(over or {})
    return links


# cost functions
def test_key_aware_cost_is_finite_for_a_healthy_link():
    assert 1.0 < key_aware_cost(L()) < 3.0


@pytest.mark.parametrize("bad", [L(sus=True), L(down=True), L(mk=False), L(r=0.0)])
def test_key_aware_cost_forbids_unusable_links(bad):
    assert key_aware_cost(bad) == INF


def test_cost_rises_as_the_pool_empties_and_as_rate_falls():
    costs = [key_aware_cost(L(f=f)) for f in (0.9, 0.6, 0.3, 0.1)]
    assert costs == sorted(costs) and len(set(costs)) == 4
    assert key_aware_cost(L(r=2000)) > key_aware_cost(L(r=8000)) > key_aware_cost(L(r=40000))


def test_cost_grows_steeply_near_empty():
    gap_high = key_aware_cost(L(f=0.8)) - key_aware_cost(L(f=0.9))
    gap_low = key_aware_cost(L(f=0.1)) - key_aware_cost(L(f=0.2))
    assert gap_low > 5 * gap_high


def test_telemetry_treats_the_reserve_as_empty_but_commands_do_not():
    low = L(f=0.15)                                   # inside a 20% reserve
    assert key_aware_cost(low, reserve=0.0) < INF     # commands may use it
    assert key_aware_cost(low, reserve=0.20) == INF   # telemetry may not
    assert key_aware_cost(L(f=0.20 + TELEMETRY_MARGIN * 0.8 * 0.5), 0.20) == INF
    assert key_aware_cost(L(f=0.5), reserve=0.20) < INF


def test_hop_cost_ignores_key_levels_and_suspect_flag():
    assert hop_cost(L(f=0.0)) == hop_cost(L(f=1.0)) == hop_cost(L(sus=True)) == 1.0
    assert hop_cost(L(down=True)) == INF


# shortest path
def test_shortest_path_basic_and_unreachable():
    adj = build_adjacency(diamond(), hop_cost)
    path, cost = shortest_path(adj, "D1", "BASE")
    assert path == ["D1", "H1", "BASE"] and cost == 2.0
    assert shortest_path(adj, "D1", "NOWHERE") == (None, INF)
    assert shortest_path(adj, "D1", "D1") == (["D1"], 0.0)


def test_ties_go_to_the_lexicographically_smaller_route():
    adj = build_adjacency(diamond(), hop_cost)
    assert shortest_path(adj, "D2", "BASE")[0] == ["D2", "H1", "BASE"]


def test_avoid_removes_relays():
    adj = build_adjacency(diamond(), hop_cost)
    assert shortest_path(adj, "D2", "BASE", avoid={"H1"})[0] == ["D2", "H2", "BASE"]
    assert shortest_path(adj, "D2", "BASE", avoid={"H1", "H2"}) == (None, INF)


def test_infinite_cost_links_are_left_out_of_the_graph():
    adj = build_adjacency(diamond({("BASE", "H1"): L(sus=True)}), key_aware_cost)
    assert "BASE" not in [n for n, _ in adj["H1"]]           # the forbidden link is not an edge
    assert "H1" not in [n for n, _ in adj["BASE"]]
    # D1 can still get out, the long way round
    assert shortest_path(adj, "D1", "BASE")[0] == ["D1", "H1", "D2", "H2", "BASE"]


def test_path_cost_sums_links_and_is_infinite_for_missing_links():
    links = diamond()
    assert path_cost(links, ["D2", "H1", "BASE"], hop_cost) == 2.0
    assert path_cost(links, ["D2", "BASE"], hop_cost) == INF


# the router
def make(policy, links, reserve=0.0):
    r = Router(policy, reserve_fraction=reserve)
    r.begin_tick(links)
    return r


def test_shortest_policy_ignores_a_drained_link_and_a_suspect_one():
    drained = diamond({("BASE", "H1"): L(f=0.02)})
    assert make("shortest", drained).route("D2", "BASE", TELEMETRY).path == ["D2", "H1", "BASE"]
    suspect = diamond({("BASE", "H1"): L(sus=True)})
    assert make("shortest", suspect).route("D2", "BASE", COMMAND).path == ["D2", "H1", "BASE"]


def test_key_aware_policy_steers_around_a_drained_or_suspect_link():
    for bad in (L(f=0.05), L(sus=True), L(mk=False)):
        r = make("key_aware", diamond({("BASE", "H1"): bad}))
        assert r.route("D2", "BASE", COMMAND).path == ["D2", "H2", "BASE"]


def test_routine_traffic_never_uses_key_aware_routing():
    links = diamond({("BASE", "H1"): L(f=0.02)})
    assert make("key_aware", links).route("D2", "BASE", ROUTINE).path == ["D2", "H1", "BASE"]
    assert make("key_aware", links).route("D2", "BASE", TELEMETRY).path == ["D2", "H2", "BASE"]


def test_telemetry_routes_around_a_link_sitting_in_the_reserve():
    links = diamond({("BASE", "H1"): L(f=0.15), ("BASE", "H2"): L(f=0.9)})
    r = make("key_aware", links, reserve=0.20)
    assert r.route("D2", "BASE", TELEMETRY).path == ["D2", "H2", "BASE"]   # telemetry avoids it
    r = make("key_aware", {**links, ("D2", "H2"): L(f=0.9)}, reserve=0.20)
    assert r.route("D2", "BASE", COMMAND).next_hop in ("H1", "H2")           # commands may use it


def test_fallback_is_degraded_but_still_delivers():
    dead = {k: L(mk=False) for k in diamond()}
    route = make("key_aware", dead).route("D2", "BASE", COMMAND)
    assert route.degraded is True and route.path[0] == "D2" and route.path[-1] == "BASE"
    healthy = make("key_aware", diamond()).route("D2", "BASE", COMMAND)
    assert healthy.degraded is False


def test_unreachable_destination_returns_none():
    assert make("key_aware", diamond()).route("D1", "NOWHERE", COMMAND) is None


def test_route_to_self():
    r = make("key_aware", diamond()).route("D1", "D1", COMMAND)
    assert r.path == ["D1"] and r.cost == 0.0


def test_avoid_prevents_loops():
    r = make("key_aware", diamond())
    assert r.route("D2", "BASE", COMMAND, avoid={"H1"}).path == ["D2", "H2", "BASE"]
    # every way on is through a visited drone: the plain router gives up ...
    assert make("shortest", diamond()).route("D2", "BASE", COMMAND,
                                             avoid={"H1", "H2"}) is None
    # ... the key-aware router steps back through one (a flagged-link detour), degraded
    back = r.route("D2", "BASE", COMMAND, avoid={"H1", "H2"})
    assert back.degraded and back.path[0] == "D2" and back.path[-1] == "BASE"


def test_next_hop_is_the_second_node_of_the_path():
    route = make("shortest", diamond()).route("D1", "BASE", COMMAND)
    assert route.next_hop == route.path[1] == "H1"


# hysteresis
def test_hysteresis_holds_the_current_path_against_a_small_improvement():
    r = Router("key_aware")
    r.begin_tick(diamond())
    assert r.route("D2", "BASE", COMMAND).path == ["D2", "H1", "BASE"]          # the tie goes to H1
    # H1's link gets a little worse: H2 is cheaper but by well under 20%
    slightly = diamond({("BASE", "H1"): L(f=0.7)})
    cur = path_cost(slightly, ["D2", "H1", "BASE"], key_aware_cost)
    alt = path_cost(slightly, ["D2", "H2", "BASE"], key_aware_cost)
    assert alt < cur <= alt * (1 + HYSTERESIS)
    r.begin_tick(slightly)
    assert r.route("D2", "BASE", COMMAND).path == ["D2", "H1", "BASE"]          # stays put


def test_hysteresis_yields_to_a_clear_improvement():
    r = Router("key_aware")
    r.begin_tick(diamond())
    r.route("D2", "BASE", COMMAND)
    r.begin_tick(diamond({("BASE", "H1"): L(f=0.1)}))
    assert r.route("D2", "BASE", COMMAND).path == ["D2", "H2", "BASE"]


def test_hysteresis_never_keeps_a_broken_path():
    r = Router("key_aware")
    r.begin_tick(diamond())
    r.route("D2", "BASE", COMMAND)
    r.begin_tick(diamond({("BASE", "H1"): L(sus=True)}))
    assert r.route("D2", "BASE", COMMAND).path == ["D2", "H2", "BASE"]


def test_invalid_policy_raises():
    with pytest.raises(ValueError):
        Router("random")
