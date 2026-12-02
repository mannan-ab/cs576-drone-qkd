# Report figures from the CSVs in results/, plus the demo GIF.

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
FIG = RES / "figures"

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK2 = "#52514e"
MUTED = "#8a8984"
GRID = "#e6e5e1"
CRITICAL = "#d03b3b"
POLICY_COLOR = {"shortest": "#2a78d6", "random multipath": "#eb6834",
                "key-aware": "#1baf7a", "full system": "#eda100"}
POLICY_ORDER = list(POLICY_COLOR)
SEQ = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"]

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
    "text.color": INK, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "axes.spines.top": False, "axes.spines.right": False, "axes.titleweight": "bold",
    "axes.titlesize": 12, "axes.titlelocation": "left", "font.size": 10,
    "legend.frameon": False, "lines.linewidth": 2.0, "lines.markersize": 6,
})


# helpers
def read(name):
    p = RES / f"{name}.csv"
    if not p.exists():
        return None
    with open(p) as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        for k, v in r.items():
            try:
                r[k] = float(v) if v not in ("", None) else None
            except ValueError:
                pass
    return rows


def save(fig, name, note=None):
    FIG.mkdir(parents=True, exist_ok=True)
    if note:
        fig.text(0.01, -0.01, note, fontsize=8, color=MUTED, ha="left", va="top")
    path = FIG / f"{name}.png"
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"  wrote {path.relative_to(ROOT)}")
    return path


def end_label(ax, x, y, text, color):
    ax.annotate(text, (x, y), xytext=(6, 0), textcoords="offset points", va="center",
                fontsize=9, color=INK2, fontweight="bold",
                bbox=dict(boxstyle="square,pad=0.1", fc=SURFACE, ec="none"))
    ax.plot([x], [y], "o", color=color, ms=6, mec=SURFACE, mew=1.5, zorder=5)


def spread_labels(values, min_gap):
    # Nudge end-label y positions apart so they never overlap (keeps order).
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = list(values)
    for a, b in zip(order, order[1:]):
        if out[b] - out[a] < min_gap:
            out[b] = out[a] + min_gap
    return out


def policy_lines(ax, rows, xkey, ykey, policies=POLICY_ORDER, ci=True, legend_loc="best"):
    # One line per system, 95% CI band, legend (lines often coincide, so a legend is clearer than end labels).
    markers = {"shortest": "o", "random multipath": "s", "key-aware": "D", "full system": "^"}
    widths = {"shortest": 2.0, "random multipath": 2.0, "key-aware": 3.2, "full system": 1.6}
    for p in policies:
        rs = sorted((r for r in rows if r.get("policy") == p), key=lambda r: r[xkey])
        if not rs:
            continue
        xs = [r[xkey] for r in rs]
        ys = [r[ykey] for r in rs]
        c = POLICY_COLOR[p]
        ax.plot(xs, ys, color=c, marker=markers[p], ms=5.5, mec=SURFACE, mew=1, zorder=3,
                lw=widths[p], label=p)
        if ci and rs[0].get(ykey + "_ci95") is not None:
            lo = [y - (r.get(ykey + "_ci95") or 0) for y, r in zip(ys, rs)]
            hi = [y + (r.get(ykey + "_ci95") or 0) for y, r in zip(ys, rs)]
            ax.fill_between(xs, lo, hi, color=c, alpha=0.15, lw=0)
    ax.legend(loc=legend_loc)


# figures from the multi-seed CSVs
SHORT = {"1 naive (shortest, QKD for all)": "1  naive: shortest path, QKD for every message",
         "2 shortest + priorities only": "2  + priority tiers only",
         "3 naive + key refresh": "3  + key refresh (session keys)",
         "4 + priority scheduling": "4  + refresh + priority scheduling",
         "4r random multipath + refresh + priority": "4r  random multipath instead of shortest",
         "5 + key-aware routing": "5  + key-aware routing",
         "6 + repositioning (full system)": "6  + repositioning  (full system)"}


def fig_ablation(name="ablation", title=None, note=None):
    rows = read(f"{name}_summary")
    if not rows:
        return print(f"  skip {name}: run experiments.runner --exp {name}")
    fig, ax = plt.subplots(figsize=(8.6, 4.2))
    labels = [SHORT.get(r["config"], r["config"]) for r in rows][::-1]
    vals = [r["sensitive_pct"] for r in rows][::-1]
    errs = [r.get("sensitive_pct_ci95") or 0 for r in rows][::-1]
    colors = ["#eda100" if "full system" in lb else ("#1baf7a" if "key-aware" in lb
              else "#2a78d6") for lb in labels]
    ax.barh(range(len(vals)), vals, xerr=errs, color=colors, height=0.62,
            error_kw=dict(ecolor=INK2, lw=1, capsize=3), zorder=3)
    for i, (v, e) in enumerate(zip(vals, errs)):
        ax.text(v + e + 1.2, i, f"{v:.1f}%", va="center", fontsize=9, color=INK)
    ax.set_yticks(range(len(vals)), labels)
    ax.set_xlim(0, 108)
    ax.set_xlabel("sensitive messages fully QKD-protected (%)  - mean of seeds, 95% CI")
    ax.grid(axis="y", visible=False)
    runs = int(rows[0]["runs"])
    ax.set_title(title or f"Each strategy adds protection (normal key rate, {runs} seeds)")
    save(fig, name, note)


def fig_tiers(name="ablation"):
    rows = read(f"{name}_summary")
    if not rows:
        return
    fig, ax = plt.subplots(figsize=(8.6, 4.2))
    labels = [SHORT.get(r["config"], r["config"]).split("  ", 1)[0] for r in rows]
    x = range(len(rows))
    w = 0.38
    ax.bar([i - w / 2 for i in x], [r["commands_pct"] for r in rows], w * 0.94,
           color="#2a78d6", label="commands", zorder=3)
    ax.bar([i + w / 2 for i in x], [r["telemetry_pct"] for r in rows], w * 0.94,
           color="#eb6834", label="telemetry", zorder=3)
    ax.set_xticks(list(x), labels)
    ax.set_xlabel("configuration (see ablation figure)")
    ax.set_ylabel("protected (%)")
    ax.set_ylim(0, 105)
    ax.grid(axis="x", visible=False)
    ax.legend(loc="upper left", ncol=2)
    ax.set_title("Protection per priority tier")
    save(fig, f"{name}_tiers")


def fig_sweep(name, xkey, xlabel, title, ykey="sensitive_pct", ylabel=None, logx=False,
              policies=POLICY_ORDER, fname=None, note=None):
    rows = read(f"{name}_summary")
    if not rows:
        return print(f"  skip {name}: run experiments.runner --exp {name}")
    fig, ax = plt.subplots(figsize=(7.6, 4.2))
    if logx:
        ax.set_xscale("log")
    ax.set_ylim(0, 103 if ykey.endswith("pct") else None)
    policy_lines(ax, rows, xkey, ykey, policies)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel or "sensitive messages protected (%)")
    xs = sorted({r[xkey] for r in rows})
    ax.set_xticks(xs, [f"{v:g}" for v in xs])
    ax.minorticks_off()
    ax.set_title(title)
    save(fig, fname or name, note)


def fig_alpha():
    rows = read("alpha_summary")
    if not rows:
        return print("  skip alpha")
    if not any(r.get("policy") for r in rows):          # older CSV: key-aware only
        for r in rows:
            r["policy"] = "key-aware"
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.9), sharey=True)
    pols = [p for p in ("key-aware", "full system") if any(r["policy"] == p for r in rows)]
    for ax, key, title in zip(axes, ("sensitive_pct", "commands_pct", "telemetry_pct"),
                              ("All sensitive", "Commands", "Telemetry")):
        ax.set_xscale("symlog", linthresh=0.5)
        ax.set_ylim(0, 103)
        policy_lines(ax, rows, "alpha", key, pols, legend_loc="lower left")
        xs = sorted({r["alpha"] for r in rows})
        ax.set_xticks(xs, [f"{v:g}" for v in xs])
        ax.minorticks_off()
        ax.set_xlabel("ALPHA (weight on emptying pools)")
        ax.set_title(title)
        ax.axvline(4.0, color=GRID, lw=6, zorder=0)
    axes[0].set_ylabel("protected (%)")
    fig.tight_layout()
    save(fig, "alpha", "Scarce key (0.6x), 400 s, 300 msg/s, 10 seeds. Wide grey line: the "
         "default ALPHA = 4. High ALPHA balances pools, which pushes both gateway pools down "
         "to the command reserve: commands gain, telemetry starves.")


def fig_anchor():
    rows = read("anchor_summary")
    if not rows:
        return print("  skip anchor")
    fig, ax = plt.subplots(figsize=(7.4, 3.6))
    curves = ["as built", "without 100 m anchor"]
    cfgs = [("5 + key-aware routing", "key-aware", "#1baf7a"),
            ("6 + repositioning (full system)", "full system", "#eda100")]
    w = 0.36
    for j, (cfg, lab, c) in enumerate(cfgs):
        vals, errs = [], []
        for cv in curves:
            r = next((r for r in rows if r["curve"] == cv and r["config"] == cfg), None)
            vals.append(r["sensitive_pct"] if r else 0)
            errs.append((r.get("sensitive_pct_ci95") or 0) if r else 0)
        xs = [i + (j - 0.5) * w for i in range(len(curves))]
        ax.bar(xs, vals, w * 0.94, yerr=errs, color=c, label=lab, zorder=3,
               error_kw=dict(ecolor=INK2, lw=1, capsize=3))
        for x, v, e in zip(xs, vals, errs):
            ax.text(x, v + e + 1.5, f"{v:.1f}", ha="center", fontsize=9)
    ax.set_xticks(range(len(curves)), ["k(d) as built (100 m anchor)",
                                       "k(d) without the 100 m anchor"])
    ax.set_ylabel("sensitive protected (%)")
    ax.set_ylim(0, max(100, ax.get_ylim()[1]))
    ax.grid(axis="x", visible=False)
    ax.legend(loc="upper right")
    ax.set_title("Does repositioning's gain depend on the 100 m data point?")
    save(fig, "anchor", "Scarce key (0.6x), 400 s. The 100 m anchor is from a preprint.")


def fig_scaling():
    rows = read("scaling_summary")
    if not rows:
        return print("  skip scaling")
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 3.9))
    pols = ["shortest", "random multipath", "key-aware"]
    for ax, key, lab in ((a1, "sensitive_pct", "sensitive protected (%)"),
                         (a2, "mean_sensitive_hops", "mean hops per sensitive message")):
        if key.endswith("pct"):
            ax.set_ylim(0, 103)
        policy_lines(ax, rows, "size", key, pols)
        ax.set_xlabel("drones in the network")
        ax.set_ylabel(lab)
        xs = sorted({r["size"] for r in rows})
        ax.set_xticks(xs, [f"{v:g}" for v in xs])
    a1.set_title("Protection as the network grows")
    a2.set_title("Path length (latency proxy)")
    fig.tight_layout()
    save(fig, "scaling", f"Random layouts, 75 msg/s per field drone, {int(rows[0]['runs'])} layouts per size, hop limit 40.")


def fig_failure():
    rows = read("failure_summary")
    if not rows:
        return print("  skip failure")
    fig, ax = plt.subplots(figsize=(7.4, 3.6))
    loads = sorted({r["load"] for r in rows})
    pols = ["shortest", "random multipath", "key-aware"]
    w = 0.26
    for j, p in enumerate(pols):
        vals = [next((r["sensitive_pct"] for r in rows if r["policy"] == p and
                      r["load"] == L), 0) for L in loads]
        errs = [next(((r.get("sensitive_pct_ci95") or 0) for r in rows if r["policy"] == p
                      and r["load"] == L), 0) for L in loads]
        xs = [i + (j - 1) * w for i in range(len(loads))]
        ax.bar(xs, vals, w * 0.92, yerr=errs, color=POLICY_COLOR[p], label=p, zorder=3,
               error_kw=dict(ecolor=INK2, lw=1, capsize=3))
        for x, v in zip(xs, vals):
            ax.text(x, v + 2, f"{v:.0f}", ha="center", fontsize=8.5)
    ax.set_xticks(range(len(loads)), [f"{L:g} msg/s" for L in loads])
    ax.set_ylabel("sensitive protected (%)")
    ax.set_ylim(0, 112)
    ax.grid(axis="x", visible=False)
    ax.legend(loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.02))
    ax.set_title("Hub H2 lost at t = 40 s (mesh layout)", pad=22)
    save(fig, "failure")


def fig_speedup():
    rows = read("speedup")
    if not rows:
        return print("  skip speedup")
    fig, ax = plt.subplots(figsize=(5.2, 3.2))
    xs = [f"{int(r['workers'])} worker{'s' if r['workers'] > 1 else ''}" for r in rows]
    ys = [r["wall_s"] for r in rows]
    ax.bar(xs, ys, color="#2a78d6", width=0.5, zorder=3)
    for i, r in enumerate(rows):
        ax.text(i, r["wall_s"] * 1.02, f"{r['wall_s']:.0f} s  ({r['speedup']:g}x)",
                ha="center", fontsize=9)
    ax.set_ylabel("wall-clock time (s)")
    ax.grid(axis="x", visible=False)
    ax.set_title(f"Parallel runner: {int(rows[0]['runs'])} simulations")
    save(fig, "speedup", "Identical results for every worker count (same checksum).")


def fig_kd():
    from world.kd_model import DATA_POINTS, MOTION_FACTOR, key_rate
    ds = [60 * (1.03 ** i) for i in range(int(math.log(1500 / 60) / math.log(1.03)) + 1)]
    fig, ax = plt.subplots(figsize=(7, 3.8))
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.plot(ds, [key_rate(d) for d in ds], color="#2a78d6", label="hovering")
    ax.plot(ds, [key_rate(d, moving=True) for d in ds], color="#eb6834", ls="--",
            label=f"moving (x{MOTION_FACTOR})")
    src = {100: "Zhou 2026 (preprint)", 200: "Tian, PRL 2024", 1200: "Zhou 2026 (preprint)"}
    for d, k in sorted(DATA_POINTS):
        ax.plot([d], [k], "o", color=INK, ms=7, zorder=5)
        ax.annotate(f"{k:,.0f} bps @ {d:.0f} m\n{src.get(int(d), '')}", (d, k),
                    xytext=(8, 6), textcoords="offset points", fontsize=8, color=INK2)
    ax.set_xlabel("link distance (m)")
    ax.set_ylabel("secure key rate k(d) (bits/s)")
    ax.legend(loc="lower left")
    ax.set_title("Key-rate model: log-linear through measured drone-QKD points")
    save(fig, "kd_model", "Data rate for comparison: Mbps. Key rate: kbps.")


def fig_validation():
    rows = read("bb84_validation")
    seq = read("sequence_validation")
    if not rows:
        return print("  skip validation: run python -m validation.bb84_montecarlo")
    n = 2 if seq else 1
    fig, axes = plt.subplots(1, n, figsize=(5.2 * n, 3.9))
    axes = axes if n > 1 else [axes]
    a = axes[0]
    xs = [r["eve_fraction"] * 100 for r in rows]
    a.plot(xs, [r["model_qber"] * 100 for r in rows], color="#2a78d6",
           label="model: q0 + 0.25 f (1 - 2 q0)")
    a.plot(xs, [r["mc_qber"] * 100 for r in rows], "o", color="#eb6834", mec=SURFACE,
           label="photon-level BB84 Monte Carlo")
    a.axhline(11, color=CRITICAL, lw=1.2, ls="--")
    a.text(1, 11.6, "alarm threshold 11%", color=CRITICAL, fontsize=8.5)
    a.set_xlabel("photons intercepted by Eve (%)")
    a.set_ylabel("QBER (%)")
    a.legend(loc="upper left", fontsize=8.5)
    a.set_title("Eavesdropper signature")
    if seq:
        b = axes[1]
        noise = [r for r in seq if r.get("test") == "noise" and r.get("qber") is not None]
        xs = [r["depolarising_prob"] * 100 for r in noise]
        b.plot(xs, [r["expected_qber"] * 100 for r in noise], color="#2a78d6",
               label="expected (1 - fidelity) / 2")
        b.plot(xs, [r["qber"] * 100 for r in noise], "o", color="#eb6834", mec=SURFACE,
               label="SeQUeNCe BB84")
        b.set_xlabel("channel depolarising probability (%)")
        b.set_ylabel("QBER (%)")
        b.legend(loc="upper left", fontsize=8.5)
        b.set_title("Channel noise appears as QBER")
    fig.tight_layout()
    save(fig, "validation")


# figures from single-seed timeline runs
def _timeline(config_name, topo="demo", load=300, duration=90, rate_scale=1.0, events=(),
              seed=1):
    from agent.agent import AgentConfig, Simulation
    from experiments import topologies as T
    from experiments.runner import CONFIGS
    r, refresh, prio, repo = CONFIGS[config_name]
    cfg = AgentConfig(routing=r, use_refresh=refresh, use_priority=prio, reposition=repo)
    sim = Simulation(cfg, topology=getattr(T, topo)(), load=load, seed=seed,
                     rate_scale=rate_scale)
    return sim, sim.run(duration, [tuple(e) for e in events])


def _series_pct(res, window=5):
    secs = sorted(res.series)
    xs, ys = [], []
    for s in secs:
        rows = [res.series[k] for k in range(s - window + 1, s + 1) if k in res.series]
        sent = sum(r[0] for r in rows)
        if sent:
            xs.append(s)
            ys.append(100.0 * sum(r[1] for r in rows) / sent)
    return xs, ys


def fig_attack():
    from experiments.runner import ATTACK, POLICIES
    runs = {p: _timeline(POLICIES[p], events=ATTACK) for p in
            ("shortest", "random multipath", "key-aware")}
    fig, axes = plt.subplots(2, 1, figsize=(8.6, 6.6), sharex=True,
                             gridspec_kw=dict(height_ratios=[1.25, 1]))
    a = axes[0]
    a.axvspan(40, 60, color=CRITICAL, alpha=0.08, lw=0)
    a.text(41, 4, "eavesdropper on BASE-H1 (80%)", color=CRITICAL, fontsize=8.5)
    for p, (sim, res) in runs.items():
        xs, ys = _series_pct(res)
        a.plot(xs, ys, color=POLICY_COLOR[p], label=p,
               lw=3.2 if p == "key-aware" else 2.0, zorder=3 if p == "key-aware" else 2,
               ls=(0, (4, 2)) if p == "random multipath" else "-")
    a.set_ylim(0, 105)
    a.set_xlim(0, 90)
    a.legend(loc="lower left", bbox_to_anchor=(0.0, 0.08))
    a.set_ylabel("sensitive protected (%)\n(5-s rolling)")
    a.set_title("Attack: detection, quarantine and rerouting")
    b = axes[1]
    for p in ("shortest", "key-aware"):
        sim, _ = runs[p]
        t = [tr["t"] for tr in sim.trace]
        for lk, dash in (("BASE-H1", "-"), ("BASE-H2", ":")):
            f = [tr["links"][lk][0] * 100 for tr in sim.trace]
            b.plot(t, f, color=POLICY_COLOR[p], ls=dash, lw=2, label=f"{p}: {lk}")
    b.axvspan(40, 60, color=CRITICAL, alpha=0.08, lw=0)
    b.set_ylabel("gateway key pool fullness (%)")
    b.set_xlabel("time (s)")
    b.set_ylim(0, 105)
    b.legend(loc="lower left", ncol=2, fontsize=8.5)
    fig.tight_layout()
    parts = []
    for p, (_, res) in runs.items():
        at = res.attacks[0]
        parts.append(f"{p}: {at.get('unprotected_hops_over_attacked_link')}")
    save(fig, "attack_timeline", "Seed 1, 300 msg/s. Sensitive hops sent without QKD over the "
         "tapped link - " + ", ".join(parts) + ".  Key-aware's dip at ~60 s: all traffic "
         "moved to H2 and drained BASE-H2.")


def fig_reposition():
    from experiments.runner import ATTACK, POLICIES
    runs = {p: _timeline(POLICIES[p], duration=400, rate_scale=0.6, events=ATTACK)
            for p in ("key-aware", "full system")}
    fig, axes = plt.subplots(2, 1, figsize=(8.6, 6), sharex=True)
    a = axes[0]
    for p, (sim, res) in runs.items():
        xs, ys = _series_pct(res, window=20)
        a.plot(xs, ys, color=POLICY_COLOR[p], label=p)
    a.set_ylim(0, 105)
    a.legend(loc="upper right", ncol=2)
    a.set_ylabel("sensitive protected (%)\n(20-s rolling)")
    a.set_title("Repositioning under scarce key (0.6x measured rate)")
    b = axes[1]
    sim, res = runs["full system"]
    base = sim.topo["positions"]["BASE"]
    for h, dash in (("H1", "-"), ("H2", "--")):
        t = [tr["t"] for tr in sim.trace if h in tr["hubs"]]
        d = [math.dist(tr["hubs"][h][0], base) for tr in sim.trace if h in tr["hubs"]]
        b.plot(t, d, color=POLICY_COLOR["full system"], ls=dash)
        b.annotate(h, (t[-1], d[-1]), xytext=(6, 0), textcoords="offset points",
                   va="center", fontsize=9, color=INK2, fontweight="bold")
    for m in res.moves:
        b.axvline(m[1], color=GRID, lw=1, zorder=0)
    b.set_ylabel("hub distance to BASE (m)\nfull system")
    b.set_xlabel("time (s)  (thin lines: reposition decisions)")
    fig.tight_layout()
    save(fig, "reposition_timeline", "Seed 1. Attack on BASE-H1 at 40-60 s as in all runs.")


def fig_failure_timeline():
    from experiments.runner import POLICIES
    runs = {p: _timeline(POLICIES[p], topo="mesh", duration=120, events=[(40, "kill", "H2")])
            for p in ("shortest", "random multipath", "key-aware")}
    fig, ax = plt.subplots(figsize=(8.6, 3.8))
    ax.axvline(40, color=CRITICAL, lw=1.2, ls="--")
    ax.text(41, 4, "hub H2 lost", color=CRITICAL, fontsize=8.5)
    for p, (_, res) in runs.items():
        xs, ys = _series_pct(res)
        ax.plot(xs, ys, color=POLICY_COLOR[p], label=p, lw=3.2 if p == "key-aware" else 2.0,
                ls=(0, (4, 2)) if p == "random multipath" else "-", zorder=4 if p ==
                "random multipath" else 3)
    ax.legend(loc="lower left")
    ax.set_xlim(0, 120)
    ax.set_ylim(0, 105)
    ax.set_xlabel("time (s)")
    ax.set_ylabel("sensitive protected (%)\n(5-s rolling)")
    ax.set_title("Drone failure: losing a hub halves the gateway's key supply")
    save(fig, "failure_timeline", "Mesh layout, 300 msg/s, seed 1.")


def fig_px4_track():
    p = RES / "px4_trajectory.csv"
    if not p.exists():
        return print("  skip px4 track: run python -m flight.demo_px4 (--fake without PX4)")
    from agent.agent import demo_topology
    from flight.trajectory import load_trajectory
    tracks = load_trajectory(p)
    info = json.loads((RES / "px4_demo.json").read_text()) if (RES / "px4_demo.json").exists() \
        else {}
    topo = demo_topology()
    pos = topo["positions"]
    fig, ax = plt.subplots(figsize=(6.6, 5.6))
    for a_, b_ in topo["links"]:
        ax.plot([pos[a_][0], pos[b_][0]], [pos[a_][1], pos[b_][1]], color=GRID, lw=1.5,
                zorder=1)
    px4_nodes = set(info.get("px4_nodes", ["H1"]))
    for n, tr in tracks.items():
        xs = [s[1][0] for s in tr]
        ys = [s[1][1] for s in tr]
        flown = n in px4_nodes
        if max(xs) - min(xs) > 1 or max(ys) - min(ys) > 1:
            ax.plot(xs, ys, color=("#eda100" if flown else "#2a78d6"), lw=2.2, zorder=3)
        ax.plot([xs[-1]], [ys[-1]], "o", ms=9 if n != "BASE" else 11,
                color=INK if n == "BASE" else ("#eda100" if flown else "#2a78d6"),
                mec=SURFACE, mew=1.5, zorder=4)
        ax.annotate(n + ("  (PX4)" if flown else ""), (xs[-1], ys[-1]), xytext=(8, 6),
                    textcoords="offset points", fontsize=9, color=INK2, fontweight="bold")
        if n in topo["hubs"]:
            ax.plot([pos[n][0]], [pos[n][1]], "o", ms=8, mfc="none", mec=MUTED, zorder=2)
    ax.set_aspect("equal")
    ax.set_xlabel("east (m)")
    ax.set_ylabel("north (m)")
    mode = info.get("mode", "?")
    ax.set_title("Hub tracks: H1 flown by the autopilot")
    save(fig, "px4_track", f"Source: results/px4_trajectory.csv (mode: {mode}). Hollow "
         "circles: start positions.")


# animated demo
def make_gif(duration=400, fps=12, every=3):
    # Network animation of the scarce-key run (same as reposition_timeline): link width and colour = pool fullness, red dashed = flagged link, hubs move, protection plotted live.
    from matplotlib import animation
    from matplotlib.colors import LinearSegmentedColormap
    from experiments.runner import ATTACK, POLICIES
    sim, res = _timeline(POLICIES["full system"], duration=duration, rate_scale=0.6,
                         events=ATTACK)
    cmap = LinearSegmentedColormap.from_list("seq", SEQ)
    topo = sim.topo
    frames = sim.trace[::every]
    xs_s, ys_s = _series_pct(res, window=20)
    fig = plt.figure(figsize=(9.6, 4.6))
    ax = fig.add_axes([0.03, 0.08, 0.5, 0.82])
    ts = fig.add_axes([0.6, 0.18, 0.37, 0.62])
    ts.set_xlim(0, duration)
    ts.set_ylim(0, 105)
    ts.set_xlabel("time (s)")
    ts.set_ylabel("sensitive protected (%), 20-s")
    ts.axvspan(40, 60, color=CRITICAL, alpha=0.08, lw=0)
    line, = ts.plot([], [], color="#eda100")
    ts.set_title("Full system, scarce key (0.6x), seed 1", fontsize=10)
    static = topo["positions"]

    def draw(i):
        tr = frames[i]
        ax.clear()
        ax.set_xlim(-60, 560)
        ax.set_ylim(-60, 560)
        ax.set_aspect("equal")
        ax.axis("off")
        pos = dict(static)
        for h, (p, _) in tr["hubs"].items():
            pos[h] = p
        for lk, (full, rate, suspect, down) in tr["links"].items():
            a_, b_ = lk.split("-")
            if down:
                continue
            if suspect:
                ax.plot([pos[a_][0], pos[b_][0]], [pos[a_][1], pos[b_][1]], color=CRITICAL,
                        lw=2.5, ls=(0, (3, 2)), zorder=1)
                mx, my = (pos[a_][0] + pos[b_][0]) / 2, (pos[a_][1] + pos[b_][1]) / 2
                ax.text(mx, my, " FLAGGED", color=CRITICAL, fontsize=8, fontweight="bold")
            else:
                ax.plot([pos[a_][0], pos[b_][0]], [pos[a_][1], pos[b_][1]],
                        color=cmap(0.15 + 0.85 * full), lw=1.5 + 5 * full, zorder=1,
                        solid_capstyle="round")
        for n, p in pos.items():
            hub = n in topo["hubs"]
            ax.plot([p[0]], [p[1]], "s" if n == "BASE" else "o", ms=12 if hub else 9,
                    color=INK if n == "BASE" else ("#eda100" if hub else "#52514e"),
                    mec=SURFACE, mew=1.5, zorder=3)
            ax.text(p[0] + 16, p[1] - 22 if hub else p[1] + 10, n, fontsize=9,
                    fontweight="bold", color=INK2)
            if hub and math.dist(p[:2], static[n][:2]) > 1:
                ax.plot([static[n][0]], [static[n][1]], "o", ms=12, mfc="none", mec=MUTED)
        ax.text(-50, 545, f"t = {tr['t']:.0f} s", fontsize=11, fontweight="bold")
        ax.text(-50, -55, "link width/colour = key pool fullness", fontsize=8, color=MUTED)
        k = [j for j, x in enumerate(xs_s) if x <= tr["t"]]
        line.set_data([xs_s[j] for j in k], [ys_s[j] for j in k])
        return []

    anim = animation.FuncAnimation(fig, draw, frames=len(frames), interval=1000 / fps)
    FIG.mkdir(parents=True, exist_ok=True)
    out = FIG / "demo.gif"
    anim.save(out, writer=animation.PillowWriter(fps=fps), dpi=80)
    plt.close(fig)
    print(f"  wrote {out.relative_to(ROOT)}")


FIGURES = {
    "kd": fig_kd,
    "ablation": fig_ablation,
    "tiers": fig_tiers,
    "scarcity": lambda: fig_ablation("scarcity", "Under scarce key (0.6x rate, 400 s)",
                                     "Here routing alone cannot help much: there is too little "
                                     "key anywhere; repositioning makes more."),
    "sensitivity": lambda: fig_sweep("sensitivity", "rate_scale",
                                     "key rate relative to the measured values (x)",
                                     "Sensitivity to the key rate", logx=True),
    "load": lambda: fig_sweep("load", "load", "offered load (messages/s)",
                              "Protection vs traffic load"),
    "alpha": fig_alpha,
    "anchor": fig_anchor,
    "failure": fig_failure,
    "scaling": fig_scaling,
    "speedup": fig_speedup,
    "validation": fig_validation,
    "attack": fig_attack,
    "reposition": fig_reposition,
    "failure_timeline": fig_failure_timeline,
    "px4": fig_px4_track,
}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Make the report figures.")
    ap.add_argument("--only", nargs="*", choices=list(FIGURES))
    ap.add_argument("--gif", action="store_true", help="also render results/figures/demo.gif")
    a = ap.parse_args(argv)
    for name in a.only or FIGURES:
        FIGURES[name]()
    if a.gif:
        make_gif()


if __name__ == "__main__":
    main()
