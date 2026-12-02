# Tests for flight/: geodesy, the PX4/MAVSDK adapter (against the offline stand-in),
# trajectory logging/replay, and the Simulation(flight=...) injection point.
# PX4 itself is not needed; these run anywhere.

import math
import sys
import types

import pytest

from agent.agent import AgentConfig, KinematicFlight, Simulation, demo_topology
from flight.fake_px4 import PX4_DEFAULT_HOME, fake_factory
from flight.geo import enu_to_geodetic, geodetic_to_enu, haversine_m
from flight.px4_flight import PX4Flight, import_mavsdk_system, wait_until
from flight.trajectory import ReplayFlight, TrajectoryLogger, load_trajectory

LAT0, LON0 = PX4_DEFAULT_HOME[:2]


# geo
@pytest.mark.parametrize("e,n", [(0, 0), (100, 0), (0, 100), (-350, 720), (1200, -800)])
def test_enu_geodetic_round_trip(e, n):
    lat, lon = enu_to_geodetic(e, n, LAT0, LON0)
    e2, n2 = geodetic_to_enu(lat, lon, LAT0, LON0)
    assert e2 == pytest.approx(e, abs=1e-6) and n2 == pytest.approx(n, abs=1e-6)


@pytest.mark.parametrize("lat0", [0.0, 47.4, -33.9, 64.1])
def test_flat_earth_distance_matches_haversine(lat0):
    # 1 km away; haversine uses a sphere, the conversion uses the WGS-84 ellipsoid, which
    # differ by up to ~0.5% -- this checks the conversion is not grossly wrong (units, axes)
    lat, lon = enu_to_geodetic(600.0, 800.0, lat0, 10.0)
    assert haversine_m(lat0, 10.0, lat, lon) == pytest.approx(1000.0, rel=0.006)


def test_north_is_latitude_east_is_longitude():
    lat, lon = enu_to_geodetic(0, 111.0, LAT0, LON0)
    assert lat > LAT0 and lon == pytest.approx(LON0)
    lat, lon = enu_to_geodetic(111.0, 0, LAT0, LON0)
    assert lon > LON0 and lat == pytest.approx(LAT0)


# PX4Flight against the offline stand-in
@pytest.fixture
def px4():
    topo = demo_topology()
    f = PX4Flight(topo["positions"], ["H1", "H2"], fixed=["BASE"],
                  system_factory=fake_factory(time_scale=40.0))
    f.start(log=lambda *a: None)
    yield f
    f.close()


def test_start_takes_off_to_start_altitude_over_start_point(px4):
    for n, start in (("H1", (150, 250, 60)), ("H2", (450, 250, 60))):
        x, y, z = px4.position(n)
        assert math.dist((x, y), start[:2]) < 1.0
        assert z == pytest.approx(60, abs=6.5)


def test_goto_is_flown_and_reported_in_simulation_frame(px4):
    px4.goto("H1", (185.0, 215.0, 60.0))
    assert wait_until(lambda: math.dist(px4.position("H1"), (185, 215, 60)) < 1.5, 20)
    assert math.dist(px4.position("H2")[:2], (450, 250)) < 1.0      # other PX4 drone stays


def test_kinematic_drones_still_move_and_base_is_fixed(px4):
    px4.goto("D1", (10.0, 500.0, 50.0))
    px4.goto("BASE", (0.0, 0.0, 0.0))
    for _ in range(3):
        px4.step(1.0)
    assert px4.position("D1") == (10.0, 500.0, 50.0)
    assert px4.position("BASE") == (300.0, 0.0, 0.0)


def test_motion_counts_toward_distance_and_battery(px4):
    b0 = px4.battery_of("H1")
    px4.goto("H1", (150.0, 300.0, 60.0))
    for _ in range(40):
        px4.step(1.0)
        if px4.distance_flown["H1"] > 45:
            break
        wait_until(lambda: False, 0.03)
    assert px4.distance_flown["H1"] > 30
    assert px4.move_seconds["H1"] > 0
    assert px4.battery_of("H1") < b0


def test_remove_drops_drone_and_lands_it(px4):
    px4.remove("H2")
    assert "H2" not in px4.positions()
    drone = px4.vehicles["H2"].system.drone
    assert wait_until(lambda: drone.target is not None and drone.target[2] == 0.0, 5)


def test_rejects_bad_configuration():
    pos = demo_topology()["positions"]
    with pytest.raises(ValueError):
        PX4Flight(pos, ["H9"], system_factory=fake_factory())
    with pytest.raises(ValueError):
        PX4Flight(pos, ["BASE"], fixed=["BASE"], system_factory=fake_factory())
    with pytest.raises(ValueError):
        PX4Flight(pos, ["H1"], battery_source="solar", system_factory=fake_factory())


def test_native_mavsdk_v4_is_refused_with_advice(monkeypatch):
    fake = types.ModuleType("mavsdk")
    fake.System = type("System", (), {})                 # v4 native: no connect()
    monkeypatch.setitem(sys.modules, "mavsdk", fake)
    monkeypatch.setitem(sys.modules, "mavsdk_grpc", None)
    with pytest.raises(ImportError, match="mavsdk-grpc"):
        import_mavsdk_system()


def test_full_agents_run_on_px4_flight():
    topo = demo_topology()
    f = PX4Flight(topo["positions"], ["H1"], fixed=["BASE"],
                  system_factory=fake_factory(time_scale=50.0))
    f.start(log=lambda *a: None)
    try:
        sim = Simulation(AgentConfig(), topo, load=150, seed=1, flight=f)
        res = sim.run(20)
    finally:
        f.close()
    assert res.row()["delivery_pct"] == 100.0
    assert res.per_tier[1]["originated"] > 0


# trajectory logging and replay
def test_logger_records_and_replay_reproduces(tmp_path):
    topo = demo_topology()
    kin = KinematicFlight(topo["positions"], fixed=["BASE"])
    log = TrajectoryLogger(kin)
    kin.goto("H1", (200.0, 250.0, 60.0))
    for _ in range(12):
        log.step(1.0)
    path = log.save(tmp_path / "traj.csv")
    tracks = load_trajectory(path)
    assert set(tracks) == set(topo["positions"])
    rep = ReplayFlight(path)
    assert rep.position("H1") == pytest.approx((150.0, 250.0, 60.0))
    for _ in range(5):
        rep.step(1.0)
    assert rep.position("H1") == pytest.approx((175.0, 250.0, 60.0))
    rep.step(0.5)
    assert rep.position("H1") == pytest.approx((177.5, 250.0, 60.0))    # interpolated
    for _ in range(20):
        rep.step(1.0)
    assert rep.position("H1") == pytest.approx((200.0, 250.0, 60.0))    # holds at the end
    assert rep.distance_flown["H1"] == pytest.approx(50.0)
    rep.goto("H1", (0, 0, 0))                                          # ignored
    assert rep.position("H1") == pytest.approx((200.0, 250.0, 60.0))


def test_simulation_accepts_replay_and_factory(tmp_path):
    topo = demo_topology()
    base = Simulation(AgentConfig(), topo, load=150, seed=2)
    log = TrajectoryLogger(base.flight, t0=-base.warmup_ticks - 1)
    base.flight = log
    for a in base.agents.values():
        a.hw.flight = log
    r1 = base.run(30)
    path = log.save(tmp_path / "t.csv")
    rep = Simulation(AgentConfig(reposition=False), demo_topology(), load=150, seed=2,
                     flight=ReplayFlight(path))
    r2 = rep.run(30)
    assert r2.row()["delivery_pct"] == 100.0
    made = []

    def factory(positions, fixed, hover):
        made.append((sorted(positions), fixed))
        return KinematicFlight(positions, fixed=fixed, hover_drain=hover)
    Simulation(AgentConfig(), demo_topology(), flight=factory).run(3)
    assert made and made[0][1] == ["BASE"]
    assert r1.row()["delivery_pct"] == 100.0


# per-drone PX4 homes (so QGroundControl shows the real layout)
def test_homes_reproduce_the_layout_on_the_map():
    from flight.homes import homes
    topo = demo_topology()
    h = {n: (lat, lon) for n, lat, lon, _ in homes(["H1", "H2", "D1", "D4"])}
    for a, b in (("H1", "H2"), ("H1", "D1"), ("D1", "D4")):
        want = math.dist(topo["positions"][a][:2], topo["positions"][b][:2])
        assert haversine_m(*h[a], *h[b]) == pytest.approx(want, rel=0.006)


def test_all_six_drones_take_off_together_on_px4_flight():
    topo = demo_topology()
    drones = [n for n in topo["positions"] if n != "BASE"]
    f = PX4Flight(topo["positions"], drones, fixed=["BASE"],
                  system_factory=fake_factory(time_scale=50.0))
    f.start(log=lambda *a: None)
    try:
        for n in drones:
            assert math.dist(f.position(n)[:2], topo["positions"][n][:2]) < 1.0
    finally:
        f.close()
