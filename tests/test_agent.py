import math
import time
import pytest
from agent.agent import (Agent, AgentConfig, Hardware, Simulation, WorldHardware,
                         KinematicFlight, ATTACK_EVENTS)
from agent.link_state import DataMsg, SimNetwork, UdpTransport
from traffic.generator import COMMAND, TELEMETRY
from world.link_manager import LinkManager

NAIVE = AgentConfig(routing="shortest", use_refresh=False, use_priority=False, reposition=False)
SMART = AgentConfig(routing="key_aware", use_refresh=True, use_priority=True, reposition=False)
FULL = AgentConfig(routing="key_aware", use_refresh=True, use_priority=True, reposition=True)


def warmed(config=SMART, **kw):
    # A simulation that has finished warming up (maps converged), with no background traffic.
    sim = Simulation(config, load=0, seed=1, **kw)
    for k in range(sim.warmup_ticks):
        sim.tick(k, float(k - sim.warmup_ticks))
    sim.k = sim.warmup_ticks
    return sim


def step(sim, n=1):
    for _ in range(n):
        sim.tick(sim.k, float(sim.k - sim.warmup_ticks))
        sim.k += 1


def send(sim, src, dst, tier=COMMAND, mid=900):
    # Inject one message, run one tick, return the destination's delivery record (or None).
    sim.agents[src].originate(DataMsg(mid, tier, 800, src, dst, 0.0))
    step(sim)
    agent = sim.agents.get(dst)
    got = [d for d in agent.delivered if d["msg_id"] == mid] if agent else []
    return got[0] if got else None


def drain(sim, a, b):
    # Empty a link's pool and keep it empty (as if heavy load were eating every new block).
    pool = sim.lm.pool(a, b)
    pool.level = 0.0
    pool.fill = lambda bits: None


# distribution: what an agent can and cannot see
def test_every_agent_rebuilds_the_whole_network_from_messages():
    sim = warmed()
    for name, agent in sim.agents.items():
        assert agent.known_nodes() == set(sim.agents), name
        assert len(agent.links_view) == 9, name


def test_hardware_exposes_only_the_drones_own_links():
    sim = warmed()
    assert set(sim.agents["H1"].hw.links()) == {"BASE", "H2", "D1", "D2", "D3"}
    assert set(sim.agents["D1"].hw.links()) == {"H1"}
    assert set(sim.agents["BASE"].hw.links()) == {"H1", "H2"}


def test_agents_hold_no_reference_to_the_world():
    sim = warmed()
    for agent in sim.agents.values():
        assert isinstance(agent.hw, WorldHardware)
        assert not any(isinstance(v, (LinkManager, KinematicFlight, Simulation))
                       for v in vars(agent).values())


def test_agents_talk_only_in_bytes():
    sim = warmed()
    step(sim)
    queued = [item for ep in sim.net._endpoints.values() for item in ep._queue]
    assert queued and all(isinstance(data, bytes) for _, _, data in queued)


def test_news_of_an_attack_reaches_a_drone_three_hops_away():
    sim = warmed()
    sim.lm.set_eavesdropper("BASE", "H1", 0.9)
    step(sim, 5)
    assert sim.agents["D4"].links_view[("BASE", "H1")]["suspect"] is True


# delivery and protection
def test_a_command_is_delivered_and_protected_on_every_hop():
    sim = warmed()
    d = send(sim, "BASE", "D2")
    assert d is not None
    assert d["hops"] == 2 and d["qkd_hops"] == 2
    assert d["path"][0] == "BASE" and d["path"][-1] == "D2" and len(d["path"]) == 3


def test_a_message_to_an_unknown_destination_is_dropped_cleanly():
    sim = warmed()
    assert send(sim, "BASE", "NOWHERE") is None
    assert sim.agents["BASE"].drops["no_route"] == 1


def test_a_message_out_of_hops_is_dropped():
    sim = warmed()
    sim.agents["H1"]._tick = 99
    sim.agents["H1"]._handle(DataMsg(1, COMMAND, 800, "BASE", "D1", 0.0, ttl=0))
    assert sim.agents["H1"].drops["ttl"] == 1


def test_garbage_on_the_radio_is_ignored():
    sim = warmed()
    sim.net.begin_tick(sim.k)
    sim.net.endpoint("D1").send("H1", b"\x00\xffnot a message", delay=0)
    step(sim)
    assert sim.agents["H1"].counters["malformed"] == 1


# key-aware routing vs the naive baseline
def test_key_aware_routing_swerves_around_a_drained_link_the_naive_router_does_not():
    smart, naive = warmed(SMART), warmed(NAIVE)
    for sim in (smart, naive):
        drain(sim, "BASE", "H1")
    d = send(smart, "BASE", "D2")
    assert d["path"] == ["BASE", "H2", "D2"] and d["qkd_hops"] == d["hops"] == 2
    d = send(naive, "BASE", "D2")
    assert d["path"] == ["BASE", "H1", "D2"]                  # the tie-break piles onto H1
    assert d["qkd_hops"] < d["hops"]                          # ...and the drained link fails it


def test_an_eavesdropped_link_gets_no_key_and_key_aware_traffic_avoids_it():
    smart, naive = warmed(SMART), warmed(NAIVE)
    for sim in (smart, naive):
        sim.lm.set_eavesdropper("BASE", "H1", 0.9)
        step(sim)                                             # the link is flagged this tick
    level = naive.lm.pool("BASE", "H1").level
    d = send(naive, "BASE", "D2", mid=901)
    assert d["path"] == ["BASE", "H1", "D2"] and d["qkd_hops"] < d["hops"]
    assert naive.lm.pool("BASE", "H1").level == level         # no key was released from it
    d = send(smart, "BASE", "D2", mid=902)
    assert d["path"] == ["BASE", "H2", "D2"] and d["qkd_hops"] == d["hops"]


# failures
def test_a_lost_hub_is_forgotten_and_traffic_reroutes_around_it():
    sim = warmed(SMART)
    sim.apply_event((0, "kill", "H2"), 0.0)
    step(sim, 8)
    assert "H2" not in sim.agents["BASE"].known_nodes()
    d = send(sim, "BASE", "D2")
    assert d["path"] == ["BASE", "H1", "D2"]
    assert send(sim, "BASE", "D4", mid=901) is None           # D4's only route was through H2
    assert sim.agents["BASE"].drops["no_route"] >= 1


class StaticHW(Hardware):
    # A drone whose hardware never reports a problem -- so only missing heartbeats can tell.
    def __init__(self, peers, pos=(0.0, 0.0, 50.0)):
        self.peers, self.pos = peers, pos

    def position(self):
        return self.pos

    def battery(self):
        return 100.0

    def links(self):
        return {p: {"fullness": 0.9, "key_rate": 7500.0, "has_min_key": True, "suspect": False,
                    "down": False, "distance": 300.0, "level": 90_000.0, "qber": 0.03}
                for p in self.peers}

    def fullness(self, peer):
        return 0.9

    def consume(self, peer, bits, is_command):
        return True

    def goto(self, target):
        pass


def line_of_agents(transports):
    layout = {"A": ["B"], "B": ["A", "C"], "C": ["B"]}
    return {n: Agent(n, StaticHW(layout[n]), transports[n], AgentConfig(reposition=False))
            for n in layout}


def test_a_silent_neighbour_is_reported_down_even_if_the_hardware_says_nothing():
    net = SimNetwork()
    net.set_positions({"A": (0, 0, 0), "B": (100, 0, 0), "C": (200, 0, 0)})
    agents = line_of_agents({n: net.endpoint(n) for n in "ABC"})
    for k in range(6):
        net.begin_tick(k)
        for a in agents.values():
            a.control_phase(k, float(k))
    assert agents["A"].links_view[("A", "B")]["down"] is False
    for k in range(6, 11):                                    # B falls silent...
        net.begin_tick(k)
        for n in "AC":
            agents[n].control_phase(k, float(k))
    assert agents["A"].links_view[("A", "B")]["down"] is True    # ...first reported down
    for k in range(11, 16):
        net.begin_tick(k)
        for n in "AC":
            agents[n].control_phase(k, float(k))
    assert "B" not in agents["A"].known_nodes()                  # ...then forgotten entirely
    assert ("A", "B") not in agents["A"].links_view


# the real UDP path
def test_agents_converge_over_real_udp_sockets():
    transports = UdpTransport.group(["A", "B", "C"])
    agents = line_of_agents(transports)
    try:
        for k in range(10):
            for a in agents.values():
                a.control_phase(k, float(k))
            time.sleep(0.03)
        for name, a in agents.items():
            assert a.known_nodes() == {"A", "B", "C"}, name
            assert len(a.links_view) == 2, name
    finally:
        for t in transports.values():
            t.close()


# whole-system behaviour
def test_no_loops_and_none_hit_the_hop_limit():
    # Normal messages never revisit a drone.
    sim = Simulation(SMART, load=300, seed=2, rate_scale=0.6)
    res = sim.run(80, ATTACK_EVENTS)
    assert res.drops.get("ttl", 0) == 0
    assert res.delivery_rate() == pytest.approx(100.0)
    for a in sim.agents.values():
        for d in a.delivered:
            repeats = len(d["path"]) - len(set(d["path"]))
            assert repeats == 0 or (d["degraded"] and repeats == 1)


def test_sensitive_traffic_never_crosses_a_flagged_link_even_when_news_is_late():
    # H2 hears about the H1-BASE flag one tick late and may hand H1 telemetry; H1 must send it back through H2 rather than over the tapped link.
    for seed in (1, 2, 3):
        sim = Simulation(SMART, load=300, seed=seed, rate_scale=0.6)
        res = sim.run(70, ATTACK_EVENTS)
        assert res.attacks[0]["unprotected_hops_over_attacked_link"] == 0


def test_same_seed_same_results_and_a_different_seed_differs():
    def run(seed):
        r = Simulation(SMART, load=200, seed=seed).run(25, ATTACK_EVENTS)
        return {t: (s["originated"], s["protected"]) for t, s in r.per_tier.items()}
    assert run(3) == run(3)
    assert run(3) != run(4)


def test_the_full_system_protects_far_more_than_the_naive_baseline():
    naive = Simulation(NAIVE, load=300, seed=1).run(70, ATTACK_EVENTS)
    full = Simulation(FULL, load=300, seed=1).run(70, ATTACK_EVENTS)
    assert full.sensitive_rate() > 85
    assert full.sensitive_rate() - naive.sensitive_rate() > 60


def test_commands_are_protected_first_when_key_is_scarce():
    r = Simulation(SMART, load=300, seed=1, rate_scale=0.6).run(120, ())
    assert r.rate(COMMAND) > r.rate(TELEMETRY)


def test_a_starved_hub_flies_toward_the_gateway_and_only_hubs_fly():
    sim = Simulation(FULL, load=300, seed=1, rate_scale=0.5)
    res = sim.run(130, ATTACK_EVENTS)
    assert len(res.moves) >= 2
    base = sim.topo["positions"]["BASE"]
    moved = {m[0] for m in res.moves}
    assert moved <= {"H1", "H2"}
    for hub in moved:
        home = sim.topo["positions"][hub]
        assert math.dist(sim.flight.position(hub), base) < math.dist(home, base)
    assert all(d == 0 for n, d in sim.flight.distance_flown.items() if n not in ("H1", "H2"))


def test_repositioning_raises_protection_when_key_is_scarce():
    kw = dict(load=300, seed=1, rate_scale=0.6)
    without = Simulation(SMART, **kw).run(250, ATTACK_EVENTS)
    with_ = Simulation(FULL, **kw).run(250, ATTACK_EVENTS)
    assert with_.sensitive_rate() - without.sensitive_rate() > 10


def test_repositioning_stays_idle_when_there_is_plenty_of_key():
    res = Simulation(FULL, load=100, seed=1).run(120, ())
    assert res.moves == []
