# Unit tests for world/qkd_link.py   Run: python -m pytest tests/test_qkd_link.py -v
import pytest
from world.qkd_link import (
    QKDLink, binary_entropy, secret_fraction, base_qber, true_qber,
    QBER_THRESHOLD, MAX_BASE_QBER,
)

D = 300.0  # a typical link length used in most tests


def test_binary_entropy_known_values():
    assert binary_entropy(0.0) == 0.0
    assert binary_entropy(1.0) == 0.0
    assert binary_entropy(0.5) == pytest.approx(1.0)
    assert binary_entropy(0.2) == pytest.approx(binary_entropy(0.8))


def test_secret_fraction_shape():
    assert secret_fraction(0.0) == pytest.approx(1.0)
    assert secret_fraction(0.02) > secret_fraction(0.05) > secret_fraction(0.09)
    assert secret_fraction(QBER_THRESHOLD) < 0.001
    assert secret_fraction(0.20) == 0.0


def test_base_qber_grows_with_distance_and_motion():
    assert base_qber(100) < base_qber(500) < base_qber(1000)
    assert base_qber(300, moving=True) > base_qber(300)


def test_base_qber_stays_in_observed_flight_range_at_200m():
    assert 0.0222 <= base_qber(200) <= 0.0687      # Tian et al. 2024: 2.22%-6.87%


def test_base_qber_is_capped_below_threshold():
    assert base_qber(10_000, moving=True) == MAX_BASE_QBER
    assert MAX_BASE_QBER < QBER_THRESHOLD


def test_true_qber_without_eavesdropper_equals_base():
    q = base_qber(D)
    assert true_qber(q, 0.0) == q


def test_true_qber_with_full_intercept_resend():
    q = base_qber(D)
    expected = q + 0.25 * (1 - 2 * q)
    assert true_qber(q, 1.0) == pytest.approx(expected)
    assert true_qber(q, 1.0) > 0.25 * 0.9


def test_true_qber_increases_with_tapped_fraction_and_is_capped():
    qs = [true_qber(base_qber(D), f / 10) for f in range(11)]
    assert qs == sorted(qs)
    assert all(q <= 0.5 for q in qs)


def test_no_eavesdropper_keeps_all_key_and_never_alarms():
    for dist in (100, D, 1000, 1400):
        link = QKDLink(seed=3)
        for _ in range(1000):
            r = link.process_round(1000, dist)
            assert r.alarm is False
            assert r.kept_bits == pytest.approx(1000)
        assert link.false_alarms == 0 and link.suspect is False


def test_estimate_is_noisy_but_centred_on_truth():
    link = QKDLink(seed=5)
    ests = [link.process_round(1, D).qber_est for _ in range(2000)]
    mean = sum(ests) / len(ests)
    assert mean == pytest.approx(base_qber(D), abs=0.002)
    assert len(set(round(e, 6) for e in ests)) > 100


def test_strong_eavesdropper_is_detected_and_key_discarded():
    link = QKDLink(seed=1)
    link.set_eavesdropper(0.8)
    r = link.process_round(1000, D)
    assert r.alarm and r.flagged_now and r.suspect
    assert r.kept_bits == 0.0 and r.discarded
    assert link.detections == 1


def test_partial_eavesdropper_below_threshold_is_not_alarmed_but_shrinks_key():
    link = QKDLink(seed=1)
    link.set_eavesdropper(0.2)
    results = [link.process_round(1000, D) for _ in range(50)]
    assert not any(r.alarm for r in results)
    assert all(0.0 < r.scale < 0.6 for r in results)
    assert all(r.kept_bits < 600 for r in results)
    assert link.missed_rounds == 50


def test_recovery_needs_consecutive_clean_rounds():
    link = QKDLink(seed=2, clean_rounds_to_trust=5)
    link.set_eavesdropper(0.9)
    for _ in range(3):
        link.process_round(1000, D)
    assert link.suspect
    link.clear_eavesdropper()
    for i in range(4):
        r = link.process_round(1000, D)
        assert r.suspect and r.kept_bits == 0.0 and not r.cleared_now
    r = link.process_round(1000, D)
    assert r.cleared_now and not r.suspect
    assert r.kept_bits == pytest.approx(1000)


def test_a_new_alarm_resets_the_recovery_streak():
    link = QKDLink(seed=2, clean_rounds_to_trust=5)
    link.set_eavesdropper(0.9)
    link.process_round(1000, D)
    link.clear_eavesdropper()
    for _ in range(3):
        link.process_round(1000, D)
    link.set_eavesdropper(0.9)
    link.process_round(1000, D)
    link.clear_eavesdropper()
    for _ in range(4):
        assert link.process_round(1000, D).suspect
    assert not link.process_round(1000, D).suspect


def test_flagged_now_fires_only_on_the_transition():
    link = QKDLink(seed=4)
    link.set_eavesdropper(0.9)
    flags = [link.process_round(1000, D).flagged_now for _ in range(5)]
    assert flags == [True, False, False, False, False]


def test_tiny_sample_causes_false_alarms():
    link = QKDLink(seed=6, sample_bits=20)
    for _ in range(2000):
        link.process_round(1000, 1000.0)
        link.suspect = False
    assert link.false_alarms > 0
    assert link.detections == 0


def test_counters_add_up():
    link = QKDLink(seed=8)
    link.process_round(1000, D)
    link.set_eavesdropper(0.9)
    link.process_round(1000, D)
    link.process_round(1000, D)
    s = link.stats()
    assert s["rounds"] == 3 and s["alarms"] == 2 and s["detections"] == 2
    assert s["kept_bits"] + s["discarded_bits"] == pytest.approx(3000)


def test_same_seed_gives_identical_runs():
    def run(seed):
        link = QKDLink(seed=seed)
        link.set_eavesdropper(0.25)
        return [link.process_round(1000, D).qber_est for _ in range(20)]
    assert run(11) == run(11)
    assert run(11) != run(12)


def test_invalid_settings_raise():
    with pytest.raises(ValueError):
        QKDLink(threshold=0.0)
    with pytest.raises(ValueError):
        QKDLink(threshold=0.6)
    with pytest.raises(ValueError):
        QKDLink(sample_bits=0)
    with pytest.raises(ValueError):
        QKDLink(clean_rounds_to_trust=0)
    link = QKDLink()
    with pytest.raises(ValueError):
        link.set_eavesdropper(1.5)
    with pytest.raises(ValueError):
        link.process_round(-1, D)
