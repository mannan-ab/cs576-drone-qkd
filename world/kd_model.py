# Key rate k(d): log-linear interpolation through published drone-QKD measurements.

from __future__ import annotations
import math

# Published anchor points: (distance_m, secret_key_rate_bps). See module docstring.
DATA_POINTS = [
    (100.0, 79_480.0),   # Zhou et al. 2026 (hovering, CV-QKD)       [preprint]
    (200.0, 8_480.0),    # Tian et al. 2024 (decoy-state BB84)       [peer-reviewed]
    (1200.0, 2_760.0),   # Zhou et al. 2026 (hovering, 1.2 km)       [preprint]
]

# Moving endpoint penalty: ~70.94 kbps (1 m/s) vs ~79.48 kbps (hover) at 100 m -> ~0.89.
MOTION_FACTOR = 0.89

_SORTED = sorted(DATA_POINTS)  # ascending by distance


def _log_interp(distance_m: float) -> float:
    # Interpolate the key rate at `distance_m` by straight-line interpolation of ln(rate) between the two bracketing anchor points.
    pts = _SORTED
    if distance_m <= pts[0][0]:
        (d0, r0), (d1, r1) = pts[0], pts[1]          # extrapolate below first point
    elif distance_m >= pts[-1][0]:
        (d0, r0), (d1, r1) = pts[-2], pts[-1]         # extrapolate above last point
    else:
        for (d0, r0), (d1, r1) in zip(pts, pts[1:]):  # find bracketing segment
            if d0 <= distance_m <= d1:
                break
    ln0, ln1 = math.log(r0), math.log(r1)
    frac = (distance_m - d0) / (d1 - d0)
    return math.exp(ln0 + frac * (ln1 - ln0))


def key_rate(distance_m: float, moving: bool = False, scale: float = 1.0) -> float:
    # Secret-key rate in bits/sec for a QKD link of the given length.
    if distance_m <= 0:
        distance_m = 1.0
    rate = _log_interp(distance_m)
    if moving:
        rate *= MOTION_FACTOR
    return rate * scale


def anchor_points():
    # Return the (distance, rate) anchors the curve passes through, for reports/tests.
    return list(_SORTED)


if __name__ == "__main__":
    print("k(d) QKD key-rate model")
    print("log-linear interpolation through published anchors, exponential tails\n")
    print(f"{'distance (m)':>13} {'published (bps)':>17} {'model (bps)':>13} {'err %':>8}")
    for d, published in _SORTED:
        modelled = key_rate(d)
        err = 100.0 * (modelled - published) / published
        print(f"{d:>13.0f} {published:>17,.0f} {modelled:>13,.0f} {err:>7.1f}%")

    print("\nSanity checks (hovering vs moving):")
    for d in (50, 150, 300, 600, 1000, 1500):
        print(f"  k({d:>4} m) = {key_rate(d):>11,.0f} bps   "
              f"moving: {key_rate(d, moving=True):>11,.0f} bps")

    print("\nSensitivity sweep at 300 m (scale 0.5 / 1.0 / 2.0):")
    for s in (0.5, 1.0, 2.0):
        print(f"  scale {s}: {key_rate(300, scale=s):>11,.0f} bps")
