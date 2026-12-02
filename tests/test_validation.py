# The photon-level BB84 Monte Carlo agrees with the shortcut formulas in world/qkd_link.py.

import pytest

from validation.bb84_montecarlo import estimator_alarm_rate, simulate
from world.qkd_link import QBER_THRESHOLD, base_qber, secret_fraction, true_qber


@pytest.mark.parametrize("f", [0.0, 0.3, 0.6, 1.0])
def test_intercept_resend_qber_matches_formula(f):
    q0 = base_qber(300.0)
    mc = simulate(400_000, f, q0, seed=3)
    assert abs(mc["qber"] - true_qber(q0, f)) < max(3 * mc["qber_ci95"], 0.003)


def test_sifting_keeps_half_and_loss_scales_it():
    assert simulate(200_000, 0.0, 0.02, seed=1)["sift_ratio"] == pytest.approx(0.5, abs=0.01)
    assert simulate(200_000, 0.0, 0.02, eta=0.1, seed=1)["sift_ratio"] == \
        pytest.approx(0.05, abs=0.005)


def test_secret_fraction_vanishes_near_threshold():
    assert secret_fraction(QBER_THRESHOLD - 0.005) > 0
    assert secret_fraction(QBER_THRESHOLD + 0.005) == 0


def test_alarm_rate_low_when_clean_high_when_attacked():
    assert estimator_alarm_rate(base_qber(300.0), trials=4000) < 0.01
    assert estimator_alarm_rate(true_qber(base_qber(300.0), 0.8), trials=4000) > 0.99
