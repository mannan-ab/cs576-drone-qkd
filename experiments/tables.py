# tables.py -- every results table in the report, generated from results/*_summary.csv so the
# numbers in docs/ can always be regenerated and checked.
#
# python -m experiments.tables              # writes docs/RESULTS_TABLES.md and prints it

from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"


def _rows(name):
    p = RES / f"{name}.csv"
    return list(csv.DictReader(open(p))) if p.exists() else None


def _f(v, nd=1):
    if v in (None, ""):
        return "–"
    try:
        return f"{float(v):,.{nd}f}"
    except ValueError:
        return str(v)


def _ci(r, k, nd=1):
    if r.get(k) in (None, ""):
        n = r.get(k + "_none")
        return f"never ({n}/{r['runs']} runs)" if n else "–"
    s = _f(r[k], nd)
    ci = r.get(k + "_ci95")
    s = f"{s} ± {_f(ci, nd)}" if ci not in (None, "", "0.0") else s
    n = r.get(k + "_none")
    return s + (f" (never in {n})" if n else "")


def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def ablation(name):
    rows = _rows(f"{name}_summary")
    if not rows:
        return f"_{name}: not run_"
    return table(
        ["configuration", "sensitive protected %", "commands %", "telemetry %",
         "refused key requests", "unprotected hops over tapped link", "hub moves",
         "mean hops"],
        [[r["config"], _ci(r, "sensitive_pct"), _f(r["commands_pct"]), _f(r["telemetry_pct"]),
          _f(r["refused_requests"], 0), _f(r["unprotected_hops_over_attacked_link"], 1),
          _f(r["moves"], 1), _f(r["mean_sensitive_hops"], 2)] for r in rows])


def sweep(name, key, label, extra=("commands_pct", "telemetry_pct")):
    rows = _rows(f"{name}_summary")
    if not rows:
        return f"_{name}: not run_"
    hdr = [label, "system", "sensitive protected %"] + [e.replace("_pct", " %").replace(
        "_", " ") for e in extra]
    return table(hdr, [[_f(r[key], 2 if "." in r[key] else 0), r.get("policy") or r.get(
        "config"), _ci(r, "sensitive_pct")] + [_f(r[e], 2 if "hops" in e else 1)
                                               for e in extra] for r in rows])


def attack_table():
    rows = _rows("ablation_summary")
    if not rows:
        return ""
    return table(
        ["configuration", "detection (s)", "reroute (s)", "sensitive hops sent without QKD "
         "over the tapped link", "hops that used key from a flagged link"],
        [[r["config"], _ci(r, "detection_s"), _ci(r, "reroute_s"),
          _f(r["unprotected_hops_over_attacked_link"], 1), _f(r["flagged_key_hops"], 0)]
         for r in rows])


def failure_table():
    rows = _rows("failure_summary")
    if not rows:
        return ""
    return table(["load (msg/s)", "system", "sensitive protected %",
                  "stayed above 90% after the loss (s)", "delivery %"],
                 [[_f(r["load"], 0), r["policy"], _ci(r, "sensitive_pct"),
                   _ci(r, "holds_above_90pct_s"), _f(r["delivery_pct"])] for r in rows])


def validation_tables():
    out = []
    bb = _rows("bb84_validation")
    if bb:
        out.append(table(["Eve intercepts", "Monte Carlo QBER", "model QBER", "|diff|",
                          "alarm rate (exact binomial)", "alarm rate (model)"],
                         [[f"{float(r['eve_fraction']):.0%}", f"{float(r['mc_qber']):.3%}",
                           f"{float(r['model_qber']):.3%}", f"{float(r['abs_diff']):.3%}",
                           f"{float(r['alarm_rate_exact_binomial']):.1%}",
                           f"{float(r['alarm_rate_model']):.1%}"] for r in bb]))
    sq = _rows("sequence_validation")
    if sq:
        out.append(table(["test", "distance (m)", "1 − fidelity", "expected QBER",
                          "SeQUeNCe QBER", "throughput (bps)"],
                         [[r["test"], _f(r["distance_m"], 0), _f(r["depolarising_prob"], 3),
                           _f(r["expected_qber"], 3), _f(r["qber"], 4),
                           _f(r["throughput_bps"], 0)] for r in sq]))
    return "\n\n".join(out)


def speedup_table():
    rows = _rows("speedup")
    if not rows:
        return ""
    return table(["workers", "simulations", "wall time (s)", "speed-up", "result checksum"],
                 [[r["workers"], r["runs"], r["wall_s"], r["speedup"], r["checksum"]]
                  for r in rows])


def _runs_line(info):
    exps = info.get("experiments") or {}
    if not exps:
        return ""
    by = {}
    for name, m in exps.items():
        key = (m.get("seeds"), m.get("workers"), m.get("python"), m.get("started"),
               m.get("finished"))
        by.setdefault(key, []).append(name)
    return " ".join(f"{', '.join(v)}: {k[0]} seeds, {k[1]} workers, Python {k[2]}, "
                    f"{k[3]} – {k[4]}." for k, v in by.items())


def main():
    info = json.loads((RES / "run_info.json").read_text()) if (RES / "run_info.json").exists() \
        else {}
    parts = [
        "# Results tables (generated)",
        "Generated by `python -m experiments.tables` from `results/*_summary.csv`. "
        + _runs_line(info) +
        " ± is the 95% confidence interval of the mean over seeds (t-distribution).",
        "## 1. Ablation, normal key rate (90 s, 300 msg/s, attack on BASE-H1 at 40–60 s)",
        ablation("ablation"),
        "## 2. Eavesdropper response (same runs)", attack_table(),
        "## 3. Ablation under scarce key (0.6× rate, 400 s)", ablation("scarcity"),
        "## 4. Sensitivity to the key rate (200 s, 300 msg/s)",
        sweep("sensitivity", "rate_scale", "rate ×"),
        "## 5. Load sweep (90 s)", sweep("load", "load", "msg/s"),
        "## 6. Routing weight ALPHA (key-aware, scarce key, 400 s)",
        sweep("alpha", "alpha", "ALPHA", extra=("commands_pct", "telemetry_pct",
                                                 "mean_sensitive_hops", "moves")),
        "## 7. Dependence on the 100 m data point (scarce key, 400 s)",
        sweep("anchor", "curve", "k(d) curve", extra=("moves", "reposition_battery_pct")),
        "## 8. Drone failure (mesh layout, hub H2 lost at 40 s, 120 s)", failure_table(),
        "## 9. Scaling (random layouts, 75 msg/s per field drone, 60 s, hop limit 40)",
        sweep("scaling", "size", "drones", extra=("commands_pct", "telemetry_pct",
                                                    "mean_sensitive_hops", "delivery_pct")),
        "## 10. Parallel speed-up", speedup_table(),
        "## 11. QKD model validation", validation_tables(),
    ]
    text = "\n\n".join(parts) + "\n"
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "RESULTS_TABLES.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
