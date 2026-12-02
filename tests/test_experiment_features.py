# Tests for the features added for the final experiments: the random-multipath baseline,
# the flagged-link rules, the attack/failure/battery metrics, and the topology generator.
import math
from collections import Counter

import pytest

from agent.agent import AgentConfig, Simulation, KinematicFlight, ATTACK_EVENTS
from agent.routing import Router, safe_hop_cost, hop_cost
from agent.scheduler import Scheduler, QKD, STANDARD
from experiments import topologies as T
from traffic.generator import COMMAND, TELEMETRY, ROUTINE
from world.key_pool import KeyPool, BLOCK_BITS


def L(f=0.9, sus=False, down=False, mk=True):
    return {"fullness": f, "key_rate": 7500.0, "suspect": sus, "down": down, "has_min_key": mk}


DIAMOND = {("BASE", "H1"): L(), ("BASE", "H2"): L(), ("D2", "H1"): L(), ("D2", "H2"): L(),
           ("D1", "H1"): L()}


def cfg(routing, refresh=True, priority=True, reposition=False, **kw):
    return AgentConfig(routing=routing, use_refresh=refresh, use_priority=priority,
                       reposition=reposition, **kw)


# random multipath
def test_random_multipath_splits_equal_cost_paths_evenly():
    r = Router("random_multipath", seed=3)
    r.begin_tick(DIAMOND)
    c = Counter(r.route("D2", "BASE", TELEMETRY).next_hop for _ in range(2000))
    assert set(c) == {"H1", "H2"} and abs(c["H1"] - c["H2"]) < 200


def test_random_multipath_only_uses_fewest_hop_paths_and_is_seeded():
    r = Router("random_multipath", seed=3)
    r.begin_tick(DIAMOND)
    assert all(len(r.route("D2", "BASE", COMMAND).path) == 3 for _ in range(50))
    assert r.route("D1", "BASE", COMMAND).path == ["D1", "H1", "BASE"]
    a, b = Router("random_multipath", seed=9), Router("random_multipath", seed=9)
    a.begin_tick(DIAMOND), b.begin_tick(DIAMOND)
    assert [a.route("D2", "BASE", 1).next_hop for _ in range(30)] == \
           [b.route("D2", "BASE", 1).next_hop for _ in range(30)]


def test_random_multipath_ignores_key_and_suspect_flags():
    links = dict(DIAMOND)
    links[("BASE", "H1")] = L(f=0.0, sus=True, mk=False)
    r = Router("random_multipath", seed=1)
    r.begin_tick(links)
    assert "H1" in {r.route("D2", "BASE", COMMAND).next_hop for _ in range(100)}


# flagged links
def test_safe_hop_cost_avoids_flagged_links():
    assert safe_hop_cost(L(sus=True)) == math.inf and hop_cost(L(sus=True)) == 1.0


def test_degraded_fallback_steers_around_a_flagged_link():
    links = {k: L(mk=False) for k in DIAMOND}                 # no key anywhere
    links[("BASE", "H1")] = L(mk=False, sus=True)             # and H1-BASE is eavesdropped
    r = Router("key_aware")
    r.begin_tick(links)
    route = r.route("D2", "BASE", COMMAND)
    assert route.degraded and route.path == ["D2", "H2", "BASE"]


def test_routine_traffic_avoids_a_flagged_link_under_key_aware_policy():
    links = dict(DIAMOND)
    links[("BASE", "H1")] = L(sus=True)
    r = Router("key_aware")
    r.begin_tick(links)
    assert r.route("D2", "BASE", ROUTINE).path == ["D2", "H2", "BASE"]


class HW:
    def __init__(self):
        self.pool = KeyPool(10_000, 0.2)
        self.pool.fill(10_000)
        self.ok = True

    def consume(self, peer, bits, is_command):
        return self.ok and self.pool.consume(bits, is_command)

    def fullness(self, peer):
        return self.pool.fullness()

    def trusted(self, peer):
        return self.ok


def test_session_key_is_retired_the_moment_a_link_is_flagged():
    hw, s = HW(), Scheduler(refresh_s=5.0)
    assert s.protect(TELEMETRY, "H1", hw, 0.0) == QKD
    hw.ok = False                                             # QBER alarm on this link
    assert s.protect(TELEMETRY, "H1", hw, 1.0) == STANDARD    # session no longer used
    hw.ok = True
    assert s.protect(TELEMETRY, "H1", hw, 2.0) == QKD         # fresh key once trusted again
    assert hw.pool.level == 10_000 - 2 * BLOCK_BITS


# attack metrics
@pytest.fixture(scope="module")
def attack_runs():
    return {p: Simulation(cfg(p), load=300, seed=1).run(80, ATTACK_EVENTS)
            for p in ("shortest", "key_aware")}


def test_attack_is_detected_in_the_tick_it_starts(attack_runs):
    for res in attack_runs.values():
        assert res.attacks[0]["detection_s"] == 0.0


def test_key_aware_reroutes_at_once_and_never_crosses_the_attacked_link(attack_runs):
    a = attack_runs["key_aware"].attacks[0]
    assert a["reroute_s"] == 0.0 and a["sensitive_hops_over_attacked_link"] == 0


def test_shortest_path_keeps_sending_past_the_eavesdropper(attack_runs):
    a = attack_runs["shortest"].attacks[0]
    assert a["reroute_s"] is None
    assert a["unprotected_hops_over_attacked_link"] > 1000


def test_no_message_is_ever_protected_with_key_from_a_flagged_link(attack_runs):
    assert all(r.flagged_key_hops == 0 for r in attack_runs.values())


def test_trust_returns_five_rounds_after_the_attack(attack_runs):
    a = attack_runs["key_aware"].attacks[0]
    assert a["trust_restored_s_after_attack"] == 4.0          # rounds 60..64: 5 clean rounds


def test_row_has_every_headline_metric(attack_runs):
    row = attack_runs["key_aware"].row()
    for k in ("commands_pct", "telemetry_pct", "sensitive_pct", "delivery_pct",
              "refused_requests", "mean_sensitive_hops", "reroute_s", "detection_s",
              "flagged_key_hops", "reposition_battery_pct"):
        assert k in row


# failures
def test_hub_failure_mesh_keeps_delivering_and_key_aware_holds_protection_longer():
    kw = dict(topology=T.mesh(), load=300, seed=1)
    smart = Simulation(cfg("key_aware"), **kw).run(60, [(30, "kill", "H2")])
    naive = Simulation(cfg("shortest"), **kw).run(60, [(30, "kill", "H2")])
    assert smart.delivery_rate() == pytest.approx(100.0)      # nothing lost: map converged
    assert all("H2" not in a.known_nodes() for n, a in smart.sim.agents.items() if n != "H2")
    s, n = smart.failures[0], naive.failures[0]
    assert s["holds_above_90pct_s"] > n["holds_above_90pct_s"]
    # losing a hub halves the gateway's key supply: no policy fully recovers at this load
    assert s["recovery_s"] is None and n["recovery_s"] is None


def test_recovery_is_zero_when_there_is_no_dip():
    res = Simulation(cfg("key_aware"), topology=T.mesh(), load=60, seed=1).run(
        50, [(25, "kill", "H2")])
    assert res.failures[0]["recovery_s"] == 0.0
    assert res.failures[0]["holds_above_90pct_s"] is None


def test_unknown_event_kind_is_rejected():
    sim = Simulation(cfg("key_aware"), load=0, seed=1)
    with pytest.raises(ValueError):
        sim.apply_event((0, "explode", "H1"), 0.0)


# battery
def test_qkd_hubs_have_a_40_minute_battery():
    f = KinematicFlight({"H1": (0, 0, 60), "D1": (0, 0, 50)},
                        hover_drain={"H1": KinematicFlight.QKD_HUB_HOVER_DRAIN_PCT_PER_S})
    for _ in range(600):
        f.step(1.0)
    assert f.battery_of("H1") == pytest.approx(75.0)          # 10 of 40 minutes used
    assert f.battery_of("D1") > f.battery_of("H1")


def test_repositioning_battery_is_charged_only_for_flying():
    res = Simulation(cfg("key_aware", reposition=True), load=300, seed=1,
                     rate_scale=0.5).run(130, ATTACK_EVENTS)
    assert len(res.moves) >= 1 and res.reposition_battery_pct > 0
    idle = Simulation(cfg("key_aware", reposition=True), load=100, seed=1).run(60, ())
    assert idle.moves == [] and idle.reposition_battery_pct == 0


# topologies
@pytest.mark.parametrize("n", [6, 20, 50])
def test_generated_topologies_are_connected_spaced_and_seeded(n):
    t = T.generate(n, seed=4)
    assert len(t["hubs"]) + len(t["field"]) == n
    assert T._connected(list(t["positions"]), t["links"])
    drones = [p for k, p in t["positions"].items() if k.startswith("D")]
    assert all(math.dist(a, b) >= 120 - 1e-6 for i, a in enumerate(drones)
               for b in drones[i + 1:])
    assert T.generate(n, seed=4) == t and T.generate(n, seed=5) != t


def test_mesh_adds_drone_to_drone_links():
    assert ("D1", "D2") in T.mesh()["links"] and ("D1", "D2") not in T.demo()["links"]
