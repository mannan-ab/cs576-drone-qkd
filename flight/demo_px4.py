"""
Full key-aware scenario with drones flown on PX4 SIH through MAVSDK.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from agent.agent import AgentConfig, Results, Simulation, demo_topology
from flight.px4_flight import PX4Flight
from flight.trajectory import TrajectoryLogger
from traffic.generator import ROUTINE

RESULTS = Path(__file__).resolve().parent.parent / "results"


def scenario_events(attack_at: float, attack_end: float):
    if attack_at < 0:
        return []
    return [(attack_at, "eavesdrop", "H1", "BASE", 0.8), (attack_end, "clear", "H1", "BASE")]


def run_paced(sim: Simulation, duration_s: int, events, speedup: float, status_every: int,
              print_fn=print):
    # Simulation.run, but each 1-s tick takes 1/speedup s of wall-clock time.
    events = sorted(events, key=lambda e: e[0])
    ei = 0
    period = sim.dt / speedup if speedup > 0 else 0.0
    nxt = time.monotonic()
    for k in range(sim.warmup_ticks + int(duration_s)):
        t = float(k - sim.warmup_ticks)
        while ei < len(events) and events[ei][0] <= t:
            sim.apply_event(events[ei], t)
            print_fn(f"t={t:5.0f}s  >>> {sim.log[-1][1]}")
            ei += 1
        before = {n: len(ag.moves) for n, ag in sim.agents.items()}
        sim.tick(k, t)
        for n, ag in sim.agents.items():
            for m in ag.moves[before[n]:]:
                print_fn(f"t={t:5.0f}s  >>> {n} decides to reposition: {m}")
        if t >= 0 and status_every and int(t) % status_every == 0:
            print_fn(status_line(sim, t))
        if period:
            nxt += period
            delay = nxt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
    return Results(sim)


def sim_series(sim: Simulation) -> dict:
    # second -> [sensitive sent, sensitive protected] so far (cheap version of Results).
    delivered = {}
    for ag in sim.agents.values():
        for d in ag.delivered[-3000:]:
            delivered[d["msg_id"]] = d
    out = {}
    for i, (tier, created) in list(sim.records.items())[-6000:]:
        if tier == ROUTINE:
            continue
        d = delivered.get(i)
        row = out.setdefault(int(created), [0, 0])
        row[0] += 1
        row[1] += 1 if d is not None and d["hops"] > 0 and d["qkd_hops"] == d["hops"] else 0
    return out


def status_line(sim: Simulation, t: float) -> str:
    snap = sim.lm.snapshot()
    parts = [f"t={t:5.0f}s"]
    for h in sim.topo["hubs"]:
        if h in sim.alive:
            x, y, z = sim.flight.position(h)
            parts.append(f"{h}=({x:6.1f},{y:6.1f},{z:4.1f}) bat {sim.flight.battery_of(h):5.1f}%")
    recent = [v for sec, v in sim_series(sim).items() if t - 10 < sec <= t]
    sent = sum(v[0] for v in recent)
    if sent:
        parts.append(f"protected(10 s) {sum(v[1] for v in recent) / sent:4.0%}")
    for lk in (("BASE", "H1"), ("BASE", "H2")):
        s = snap.get(lk)
        if s:
            flag = " SUSPECT" if s["suspect"] else ""
            parts.append(f"{lk[0]}-{lk[1]} {s['fullness']:4.0%} q={s['qber']:.1%}{flag}")
    return "  ".join(parts)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--px4", default="H1", help="comma-separated drones flown by PX4, in "
                    "PX4-instance order (default H1 = instance 0); 'all' = all 6 drones "
                    "(start them with ./flight/launch_sih.sh all)")
    ap.add_argument("--fake", action="store_true", help="use the built-in stand-in, no PX4")
    ap.add_argument("--duration", type=int, default=150)
    ap.add_argument("--speedup", type=float, default=1.0,
                    help="match PX4_SIM_SPEED_FACTOR (1 = real time)")
    ap.add_argument("--rate-scale", type=float, default=0.5)
    ap.add_argument("--load", type=float, default=300.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--attack-at", type=float, default=90.0, help="-1 = no attack")
    ap.add_argument("--attack-end", type=float, default=120.0)
    ap.add_argument("--battery", choices=["model", "px4"], default="model")
    ap.add_argument("--status-every", type=int, default=5)
    ap.add_argument("--compare-kinematic", action="store_true",
                    help="afterwards, run the same scenario on the kinematic model")
    ap.add_argument("--out", default=str(RESULTS))
    a = ap.parse_args(argv)

    topo = demo_topology()
    px4_nodes = ([n for n in topo["positions"] if n != topo["gateway"]] if a.px4 == "all"
                 else [n.strip() for n in a.px4.split(",") if n.strip()])
    factory = None
    if a.fake:
        from flight.fake_px4 import fake_factory
        factory = fake_factory(time_scale=a.speedup)
    hover = {h: 100.0 / (40 * 60) for h in topo["hubs"]}
    px4 = PX4Flight(topo["positions"], px4_nodes, fixed=[topo["gateway"]],
                    hover_drain=hover, system_factory=factory, battery_source=a.battery)
    print(f"{'FAKE (no PX4)' if a.fake else 'PX4 SIH'}: {', '.join(px4_nodes)} flown by the "
          f"autopilot; other drones kinematic.")
    try:
        px4.start()
        flight = TrajectoryLogger(px4)
        sim = Simulation(AgentConfig(), topo, load=a.load, seed=a.seed, rate_scale=a.rate_scale,
                         flight=flight)
        flight.rows.clear()                       # align the log with scenario time
        flight.t = -float(sim.warmup_ticks) - sim.dt
        flight._record()
        events = scenario_events(a.attack_at, a.attack_end)
        print(f"Running {a.duration} s (x{a.speedup} speed), events: {events}\n")
        res = run_paced(sim, a.duration, events, a.speedup, a.status_every)
    finally:
        px4.close()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    flight.save(out / "px4_trajectory.csv")
    row = res.row()
    errors = px4.errors()
    summary = {"mode": "fake" if a.fake else "px4_sih", "px4_nodes": px4_nodes,
               "args": vars(a), "result": row, "moves": res.moves, "errors": errors,
               "px4_battery_pct": {n: v.px4_battery_pct for n, v in px4.vehicles.items()}}
    if a.compare_kinematic:
        ref = Simulation(AgentConfig(), demo_topology(), load=a.load, seed=a.seed,
                         rate_scale=a.rate_scale).run(a.duration, events)
        summary["kinematic_reference"] = {"result": ref.row(), "moves": ref.moves}
    with open(out / "px4_demo.json", "w") as fh:
        json.dump(summary, fh, indent=2, default=str)

    print("\nResult:")
    for k in ("sensitive_pct", "commands_pct", "telemetry_pct", "delivery_pct", "moves",
              "flown_m", "detection_s", "reroute_s", "unprotected_hops_over_attacked_link",
              "flagged_key_hops"):
        ref = summary.get("kinematic_reference", {}).get("result", {})
        extra = f"   (kinematic model: {ref.get(k)})" if ref else ""
        print(f"  {k:<36} {row.get(k)}{extra}")
    print(f"  moves: {res.moves}")
    if errors:
        print(f"  MAVSDK errors: {errors}")
    print(f"\nWrote {out / 'px4_trajectory.csv'} and {out / 'px4_demo.json'}")
    return summary


if __name__ == "__main__":
    main()
