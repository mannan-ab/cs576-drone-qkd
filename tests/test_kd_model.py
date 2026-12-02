# Unit tests for world/kd_model.py
#
# Run:  python -m tests.test_kd_model
# or: python -m pytest tests/
from world.kd_model import key_rate, anchor_points, MOTION_FACTOR


def test_reproduces_published_points():
    # The curve must pass (almost exactly) through each published anchor.
    for d, published in anchor_points():
        modelled = key_rate(d)
        rel_err = abs(modelled - published) / published
        assert rel_err < 0.01, f"k({d}) off by {rel_err:.1%}"


def test_decreases_over_measured_range():
    # Key rate should fall from 100 m out to 1200 m (the measured span).
    assert key_rate(100) > key_rate(300) > key_rate(600) > key_rate(1200)


def test_motion_penalty_applied():
    # Moving endpoints produce less key than hovering ones.
    assert key_rate(300, moving=True) == key_rate(300) * MOTION_FACTOR
    assert key_rate(300, moving=True) < key_rate(300)


def test_scale_is_linear():
    # Sensitivity-sweep scale multiplies the rate linearly.
    base = key_rate(300)
    assert abs(key_rate(300, scale=2.0) - 2 * base) < 1e-6
    assert abs(key_rate(300, scale=0.5) - 0.5 * base) < 1e-6


def test_nonpositive_distance_is_safe():
    # Zero or negative distance must not crash or return nonsense.
    assert key_rate(0) > 0
    assert key_rate(-10) > 0


if __name__ == "__main__":
    test_reproduces_published_points()
    test_decreases_over_measured_range()
    test_motion_penalty_applied()
    test_scale_is_linear()
    test_nonpositive_distance_is_safe()
    print("All kd_model tests passed.")
