"""
Run every experiment across seeds in parallel; results are identical for any worker count.

Usage (from the project root):
    python -m experiments.runner --list
    python -m experiments.runner --exp ablation
    python -m experiments.runner --all
    python -m experiments.runner --all --quick
    python -m experiments.runner --scenario scenarios/eavesdropper.yaml
    python -m experiments.runner --exp ablation --workers 1
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import multiprocessing as mp
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"

# the configurations being compared
# name: (routing, key refresh, priority scheduling, repositioning)
CONFIGS = {
    "1 naive (shortest, QKD for all)":   ("shortest", False, False, False),
    "2 shortest + priorities only":      ("shortest", False, True, False),
    "3 naive + key refresh":             ("shortest", True, False, False),
    "4 + priority scheduling":           ("shortest", True, True, False),
    "4r random multipath + refresh + priority": ("random_multipath", True, True, False),
    "5 + key-aware routing":             ("key_aware", True, True, False),
    "6 + repositioning (full system)":   ("key_aware", True, True, True),
}
ABLATION = list(CONFIGS)
POLICIES = {   # the four "systems" used in the sweeps
    "shortest": "4 + priority scheduling",
    "random multipath": "4r random multipath + refresh + priority",
    "key-aware": "5 + key-aware routing",
    "full system": "6 + repositioning (full system)",
}

ATTACK = [[40, "eavesdrop", "BASE", "H1", 0.8], [60, "clear", "BASE", "H1"]]
T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26,
       10: 2.23, 11: 2.20, 12: 2.18, 14: 2.14, 19: 2.09, 29: 2.05}


# one job
def run_job(job: dict) -> dict:
    # Run one simulation described by `job` and return a flat row. Runs in a worker.
    import agent.routing as routing
    import world.kd_model as kd
    from agent.agent import AgentConfig, Simulation
    from experiments import topologies as T

    routing.ALPHA = job.get("alpha", 4.0)                 # per-job routing weight
    kd._SORTED = sorted(job["anchors"]) if job.get("anchors") else sorted(kd.DATA_POINTS)

    r, refresh, prio, repo = CONFIGS[job["config"]]
    cfg = AgentConfig(routing=r, use_refresh=refresh, use_priority=prio, reposition=repo,
                      hop_limit=job.get("hop_limit", 12))
    topo = job.get("topology", "demo")
    if topo == "demo":
        t = T.demo()
    elif topo == "mesh":
        t = T.mesh()
    elif topo.startswith("random"):
        t = T.generate(int(topo.split(":")[1]), seed=int(topo.split(":")[2]))
    else:
        raise ValueError(topo)
    load = job["load"] if job.get("load") is not None else 75.0 * len(t["field"])

    start = time.perf_counter()
    sim = Simulation(cfg, topology=t, load=load, seed=job["seed"],
                     rate_scale=job.get("rate_scale", 1.0), record_trace=False)
    res = sim.run(job["duration"], [tuple(e) for e in job.get("events", [])])
    wall = time.perf_counter() - start

    row = {k: v for k, v in job.items() if k not in ("events", "anchors")}
    row["load"] = load
    row["drones"] = len(t["hubs"]) + len(t["field"])
    row.update(res.row())
    row["wall_s"] = round(wall, 3)
    row["sim_s_per_wall_s"] = round(job["duration"] / wall, 2) if wall > 0 else None
    return row


def run_jobs(jobs, workers: int, label: str = "") -> list:
    t0 = time.perf_counter()
    if workers <= 1:
        rows = []
        for i, j in enumerate(jobs, 1):
            rows.append(run_job(j))
            _progress(label, i, len(jobs), t0)
    else:
        rows = []
        with mp.get_context("spawn").Pool(workers) as pool:
            for i, row in enumerate(pool.imap(run_job, jobs), 1):
                rows.append(row)
                _progress(label, i, len(jobs), t0)
    print(f"\r  {label}: {len(jobs)} runs in {time.perf_counter() - t0:.1f} s"
          f" with {max(1, workers)} worker(s)            ")
    return rows


def _progress(label, i, n, t0):
    sys.stdout.write(f"\r  {label}: {i}/{n} runs ({time.perf_counter() - t0:.0f} s)")
    sys.stdout.flush()


# statistics
def summarise(rows, group_by, metrics):
    groups = {}
    for r in rows:
        groups.setdefault(tuple(r[g] for g in group_by), []).append(r)
    out = []
    for key, rs in groups.items():
        s = dict(zip(group_by, key))
        s["runs"] = len(rs)
        for m in metrics:
            vals = [r[m] for r in rs if r.get(m) is not None]
            nones = sum(1 for r in rs if r.get(m) is None)
            if vals:
                mean = statistics.fmean(vals)
                sd = statistics.stdev(vals) if len(vals) > 1 else 0.0
                df = len(vals) - 1
                t = T95.get(df, 1.96 if df > 29 else T95[min(T95, key=lambda k: abs(k - df))])
                s[m] = round(mean, 3)
                s[m + "_sd"] = round(sd, 3)
                s[m + "_ci95"] = round(t * sd / math.sqrt(len(vals)), 3) if df else 0.0
            else:
                s[m] = None
            if nones:
                s[m + "_none"] = nones
        out.append(s)
    return out


def write_csv(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


# the experiments
def jobs_for(name: str, seeds: int, quick: bool) -> list:
    S = range(1, seeds + 1)
    d = (lambda full, short: short if quick else full)
    if name == "ablation":        # normal key rate, eavesdropper attack
        return [dict(exp=name, config=c, seed=s, duration=d(90, 60), load=300,
                     events=ATTACK) for c in ABLATION for s in S]
    if name == "scarcity":        # scarce key, long mission: where repositioning matters
        return [dict(exp=name, config=c, seed=s, duration=d(400, 200), load=300,
                     rate_scale=0.6, events=ATTACK) for c in ABLATION for s in S]
    if name == "sensitivity":     # how conclusions hold as key gets scarcer / richer
        return [dict(exp=name, config=POLICIES[p], policy=p, seed=s, duration=d(200, 90),
                     load=300, rate_scale=x, events=ATTACK)
                for x in (0.4, 0.6, 0.8, 1.0, 1.5, 2.0) for p in POLICIES for s in S]
    if name == "load":            # demand sweep
        return [dict(exp=name, config=POLICIES[p], policy=p, seed=s, duration=d(90, 60),
                     load=L, events=ATTACK)
                for L in (100, 200, 300, 400, 500) for p in POLICIES for s in S]
    if name == "alpha":           # the routing weight trade-off under scarcity
        return [dict(exp=name, config=POLICIES[p], policy=p, alpha=a, seed=s,
                     duration=d(400, 200), load=300, rate_scale=0.6, events=ATTACK)
                for a in (0.0, 0.5, 1.0, 2.0, 4.0, 8.0) for p in ("key-aware", "full system")
                for s in S]
    if name == "anchor":          # does repositioning's gain depend on the 100 m anchor?
        without = [(200.0, 8480.0), (1200.0, 2760.0)]
        return [dict(exp=name, config=c, curve=cv, anchors=(None if cv == "as built"
                                                            else without),
                     seed=s, duration=d(400, 200), load=300, rate_scale=0.6, events=ATTACK)
                for cv in ("as built", "without 100 m anchor")
                for c in (POLICIES["key-aware"], POLICIES["full system"]) for s in S]
    if name == "failure":         # hub H2 lost at t=40 on the mesh layout
        return [dict(exp=name, config=POLICIES[p], policy=p, seed=s, duration=d(120, 90),
                     load=L, topology="mesh", events=[[40, "kill", "H2"]])
                for L in (150, 300) for p in ("shortest", "random multipath", "key-aware")
                for s in S]
    if name == "scaling":         # bigger random networks
        sizes = (10, 20, 30) if quick else (10, 20, 30, 50)
        return [dict(exp=name, config=POLICIES[p], policy=p, seed=s, size=n,
                     topology=f"random:{n}:{s}", duration=d(60, 40), load=None,
                     hop_limit=40, events=[])
                for n in sizes for p in ("shortest", "random multipath", "key-aware")
                for s in range(1, min(seeds, 6) + 1)]
    raise ValueError(name)


SUMMARY_GROUPS = {
    "ablation": ["config"], "scarcity": ["config"],
    "sensitivity": ["rate_scale", "policy"], "load": ["load", "policy"],
    "alpha": ["alpha", "policy"], "anchor": ["curve", "config"],
    "failure": ["load", "policy"], "scaling": ["size", "policy"],
}
METRICS = ["sensitive_pct", "commands_pct", "telemetry_pct", "delivery_pct",
           "refused_requests", "mean_sensitive_hops", "moves", "flown_m",
           "reposition_battery_pct", "flagged_key_hops", "detection_s", "reroute_s",
           "unprotected_hops_over_attacked_link", "recovery_s", "holds_above_90pct_s",
           "hop_limit_drops", "wall_s", "sim_s_per_wall_s"]
EXPERIMENTS = list(SUMMARY_GROUPS)


def run_experiment(name, seeds, quick, workers):
    jobs = jobs_for(name, seeds, quick)
    rows = run_jobs(jobs, workers, name)
    write_csv(RESULTS / f"{name}.csv", rows)
    summary = summarise(rows, SUMMARY_GROUPS[name], METRICS)
    write_csv(RESULTS / f"{name}_summary.csv", summary)
    return rows, summary


def run_speedup(workers: int, seeds: int, quick: bool):
    # Same batch of simulations with 1 worker and with N workers: the parallel speed-up.
    jobs = jobs_for("ablation", seeds, quick=True)
    out = []
    for w in sorted({1, max(1, workers)}):
        t0 = time.perf_counter()
        rows = run_jobs(jobs, w, f"speedup x{w}")
        out.append({"workers": w, "runs": len(jobs),
                    "wall_s": round(time.perf_counter() - t0, 2),
                    "checksum": round(sum(r["sensitive_pct"] for r in rows), 6)})
    base = out[0]["wall_s"]
    for o in out:
        o["speedup"] = round(base / o["wall_s"], 2)
    write_csv(RESULTS / "speedup.csv", out)
    same = len({o["checksum"] for o in out}) == 1
    print(f"  speed-up: {out[-1]['speedup']}x on {out[-1]['workers']} workers; "
          f"results identical across worker counts: {same}")
    return out


def run_scenario_file(path: str, workers: int):
    import yaml
    sc = yaml.safe_load(open(path))
    jobs = [dict(exp=sc["name"], config=c, seed=s, duration=sc["duration"],
                 load=sc.get("load"), rate_scale=sc.get("rate_scale", 1.0),
                 topology=sc.get("topology", "demo"), hop_limit=sc.get("hop_limit", 12),
                 events=sc.get("events", []))
            for c in sc["configs"] for s in sc.get("seeds", [1])]
    for c in sc["configs"]:
        if c not in CONFIGS:
            raise SystemExit(f"unknown config {c!r}; known: {list(CONFIGS)}")
    rows = run_jobs(jobs, workers, sc["name"])
    write_csv(RESULTS / f"scenario_{sc['name']}.csv", rows)
    summary = summarise(rows, ["config"], METRICS)
    write_csv(RESULTS / f"scenario_{sc['name']}_summary.csv", summary)
    print_summary(summary, ["config"])


def print_summary(summary, group_by):
    print(f"  {' / '.join(group_by):<44} {'sensitive':>16} {'commands':>9} {'telemetry':>10}"
          f" {'refused':>8}")
    for s in summary:
        name = " / ".join(str(s[g]) for g in group_by)
        print(f"  {name:<44} {s['sensitive_pct']:>7.1f} ± {s['sensitive_pct_ci95']:<6.1f}"
              f" {s['commands_pct']:>8.1f} {s['telemetry_pct']:>10.1f}"
              f" {s['refused_requests']:>8.0f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exp", action="append", choices=EXPERIMENTS + ["speedup"])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--scenario")
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--quick", action="store_true", help="fewer seeds, shorter runs")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    a = ap.parse_args()
    if a.quick and a.seeds == 10:
        a.seeds = 3
    if a.list:
        for e in EXPERIMENTS + ["speedup"]:
            print(e)
        return
    if a.scenario:
        run_scenario_file(a.scenario, a.workers)
        return
    names = EXPERIMENTS + ["speedup"] if a.all else (a.exp or ["ablation"])
    meta = {"seeds": a.seeds, "quick": a.quick, "workers": a.workers,
            "cpu_count": os.cpu_count(), "python": sys.version.split()[0],
            "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    print(f"Running {names} with {a.seeds} seeds on {a.workers} worker(s)")
    for name in names:
        if name == "speedup":
            run_speedup(a.workers, a.seeds, a.quick)
            continue
        _, summary = run_experiment(name, a.seeds, a.quick, a.workers)
        print_summary(summary, SUMMARY_GROUPS[name])
    meta["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    # run_info.json keeps, per experiment, the settings of the run that produced its CSVs
    info_path = RESULTS / "run_info.json"
    try:
        info = json.loads(info_path.read_text())
        info = info if isinstance(info.get("experiments"), dict) else {"experiments": {}}
    except (OSError, ValueError):
        info = {"experiments": {}}
    for name in names:
        info["experiments"][name] = meta
    info["last_run"] = meta
    with open(info_path, "w") as f:
        json.dump(info, f, indent=2)


if __name__ == "__main__":
    main()
