# Photon-level BB84 Monte Carlo to validate the QBER and alarm model.

from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from world.qkd_link import (QBER_THRESHOLD, base_qber, binary_entropy, secret_fraction,
                            true_qber)


def simulate(n_photons: int, eve_fraction: float, q0: float, eta: float = 1.0,
             seed: int = 0) -> dict:
    # Photon-level BB84 with an intercept-resend eavesdropper. Returns QBER and rates.
    rng = np.random.default_rng(seed)
    a_bit = rng.integers(0, 2, n_photons)
    a_basis = rng.integers(0, 2, n_photons)

    # Eve intercepts a fraction of the photons, measures in a random basis, resends.
    tapped = rng.random(n_photons) < eve_fraction
    e_basis = rng.integers(0, 2, n_photons)
    e_bit = np.where(e_basis == a_basis, a_bit, rng.integers(0, 2, n_photons))
    sent_bit = np.where(tapped, e_bit, a_bit)          # the photon that reaches Bob
    sent_basis = np.where(tapped, e_basis, a_basis)

    arrived = rng.random(n_photons) < eta              # channel loss
    b_basis = rng.integers(0, 2, n_photons)
    b_bit = np.where(b_basis == sent_basis, sent_bit, rng.integers(0, 2, n_photons))
    flip = rng.random(n_photons) < q0                   # channel noise / misalignment
    b_bit = np.where(flip, 1 - b_bit, b_bit)

    sifted = arrived & (a_basis == b_basis)
    n_sift = int(sifted.sum())
    errors = int((a_bit[sifted] != b_bit[sifted]).sum())
    q = errors / n_sift if n_sift else float("nan")
    se = math.sqrt(q * (1 - q) / n_sift) if n_sift else float("nan")
    return {"photons": n_photons, "sifted": n_sift, "sift_ratio": n_sift / n_photons,
            "qber": q, "qber_ci95": 1.96 * se}


def estimator_alarm_rate(q_true: float, sample_bits: int = 2000, trials: int = 20000,
                         seed: int = 0) -> float:
    # Exact binomial sampling of the 2,000-bit QBER estimate, vs the model's normal approx.
    rng = np.random.default_rng(seed)
    est = rng.binomial(sample_bits, q_true, trials) / sample_bits
    return float((est > QBER_THRESHOLD).mean())


def main():
    out = Path(__file__).resolve().parent.parent / "results"
    out.mkdir(exist_ok=True)
    d = 300.0
    q0 = base_qber(d)
    rows = []
    print(f"BB84 photon-level check, link at {d:.0f} m (channel error q0 = {q0:.2%}),"
          f" 2,000,000 photons per row\n")
    print(f"{'Eve taps':>9} {'Monte Carlo QBER':>18} {'model QBER':>11} {'diff':>7}"
          f" {'MC 1-2h(Q)':>11} {'model 1-2h':>11} {'alarm MC':>9} {'alarm model':>12}")
    from world.qkd_link import QKDLink
    for f in (0.0, 0.1, 0.2, 0.3, 0.4, 0.6, 0.8, 1.0):
        mc = simulate(2_000_000, f, q0, eta=1.0, seed=int(f * 100) + 1)
        model_q = true_qber(q0, f)
        mc_sf, model_sf = secret_fraction(mc["qber"]), secret_fraction(model_q)
        alarm_mc = estimator_alarm_rate(mc["qber"], seed=int(f * 100) + 7)
        link = QKDLink(seed=11)
        link.set_eavesdropper(f)
        al = 0
        for _ in range(4000):
            al += link.process_round(1.0, d).alarm
            link.suspect = False
            link._clean_streak = 0
        alarm_model = al / 4000
        rows.append({"eve_fraction": f, "mc_qber": round(mc["qber"], 5),
                     "mc_qber_ci95": round(mc["qber_ci95"], 5),
                     "model_qber": round(model_q, 5),
                     "abs_diff": round(abs(mc["qber"] - model_q), 5),
                     "mc_sift_ratio": round(mc["sift_ratio"], 4),
                     "mc_secret_fraction": round(mc_sf, 4),
                     "model_secret_fraction": round(model_sf, 4),
                     "alarm_rate_exact_binomial": round(alarm_mc, 4),
                     "alarm_rate_model": round(alarm_model, 4)})
        print(f"{f:>9.0%} {mc['qber']:>11.3%} ±{mc['qber_ci95']:.3%} {model_q:>10.3%}"
              f" {abs(mc['qber'] - model_q):>7.3%} {mc_sf:>11.3f} {model_sf:>11.3f}"
              f" {alarm_mc:>9.1%} {alarm_model:>12.1%}")

    zero = next(x for x in np.arange(0.05, 0.2, 1e-5) if 1 - 2 * binary_entropy(x) <= 0)
    print(f"\nSifting keeps {rows[0]['mc_sift_ratio']:.1%} of photons (expected 50%).")
    print(f"1 - 2h(Q) reaches zero at Q = {zero:.2%}  (the model's alarm threshold is "
          f"{QBER_THRESHOLD:.0%}).")
    with open(out / "bb84_validation.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"Written to {out / 'bb84_validation.csv'}")
    return rows


if __name__ == "__main__":
    main()
