# Unit tests for world/link_manager.py   Run: python -m pytest tests/test_link_manager.py -v
import pytest
from world.kd_model import key_rate
from world.key_pool import BLOCK_BITS
from world.link_manager import LinkManager, link_key

# A and B are exactly 300 m apart (180-240-300 triangle), both hovering.
POS = {"A": (0.0, 0.0, 0.0), "B": (180.0, 240.0, 0.0)}


def make(**kw):
    return LinkManager(links=[("A", "B")], seed=1, **kw)


def test_distance_is_computed_in_3d():
    lm = make()
    lm.update(POS)
    assert lm.link_state("A", "B").distance_m == pytest.approx(300.0)


def test_pool_fills_at_kd_rate():
    lm = make()
    lm.update(POS, dt=1.0)
    assert lm.pool("A", "B").level == pytest.approx(key_rate(300.0) * 1.0)
    lm.update(POS, dt=2.0)
    assert lm.pool("A", "B").level == pytest.approx(key_rate(300.0) * 3.0)


def test_closer_drones_fill_faster():
    near, far = make(), make()
    near.update({"A": (0, 0, 0), "B": (150, 0, 0)})
    far.update({"A": (0, 0, 0), "B": (500, 0, 0)})
    assert near.pool("A", "B").level > far.pool("A", "B").level


def test_rate_scale_for_sensitivity_sweep():
    half, full = make(rate_scale=0.5), make()
    half.update(POS)
    full.update(POS)
    assert half.pool("A", "B").level == pytest.approx(0.5 * full.pool("A", "B").level)


def test_capacity_reserve_and_prefill_are_passed_to_pools():
    lm = make(capacity_bits=50_000, reserve_fraction=0.3, prefill_fraction=0.4)
    p = lm.pool("A", "B")
    assert p.capacity == 50_000
    assert p.reserve == pytest.approx(15_000)
    assert p.level == pytest.approx(20_000)


def test_fast_node_is_moving_and_gets_the_motion_penalty():
    lm = make()
    lm.update({"A": (0, 0, 0), "B": (300, 0, 0)})
    lm.update({"A": (0, 0, 0), "B": (310, 0, 0)})
    st = lm.link_state("A", "B")
    assert st.moving is True
    assert st.key_rate_bps == pytest.approx(key_rate(310.0, moving=True))
    assert st.key_rate_bps < key_rate(310.0)


def test_hover_jitter_is_not_moving():
    lm = make()
    lm.update({"A": (0, 0, 0), "B": (300, 0, 0)})
    lm.update({"A": (0, 0, 0), "B": (300.1, 0, 0)})
    assert lm.link_state("A", "B").moving is False


def test_first_tick_is_never_moving():
    lm = make()
    lm.update(POS)
    assert lm.link_state("A", "B").moving is False


def test_eavesdropper_flags_link_stops_key_and_marks_unusable():
    lm = make()
    for _ in range(3):
        lm.update(POS)
    level = lm.pool("A", "B").level
    lm.set_eavesdropper("A", "B", 0.8)
    events = lm.update(POS)
    assert events == [("flagged", ("A", "B"))]
    assert lm.pool("A", "B").level == level
    snap = lm.snapshot()[("A", "B")]
    assert snap["suspect"] is True and snap["usable"] is False
    assert lm.link_state("A", "B").fill_bits == 0.0


def test_link_recovers_after_attack_ends():
    lm = make()
    lm.update(POS)
    lm.set_eavesdropper("A", "B", 0.8)
    lm.update(POS)
    lm.clear_eavesdropper("A", "B")
    level = lm.pool("A", "B").level
    for _ in range(4):
        assert lm.update(POS) == []
        assert lm.pool("A", "B").level == level
    assert lm.update(POS) == [("cleared", ("A", "B"))]
    assert lm.pool("A", "B").level > level
    assert lm.snapshot()[("A", "B")]["usable"] is True


def test_attack_on_one_link_does_not_flag_another():
    lm = LinkManager(links=[("A", "B"), ("B", "C")], seed=1)
    pos = {"A": (0, 0, 0), "B": (180, 240, 0), "C": (360, 480, 0)}
    lm.set_eavesdropper("A", "B", 0.9)
    lm.update(pos)
    snap = lm.snapshot()
    assert snap[("A", "B")]["suspect"] is True
    assert snap[("B", "C")]["suspect"] is False
    assert snap[("B", "C")]["usable"] is True


def test_missing_node_takes_its_links_down():
    lm = make()
    lm.update({"A": POS["A"]})
    st = lm.link_state("A", "B")
    assert st.down and st.down_reason == "node_missing"
    assert lm.pool("A", "B").level == 0.0
    assert lm.snapshot()[("A", "B")]["usable"] is False


def test_out_of_range_link_is_down():
    lm = make(max_range_m=1500.0)
    lm.update({"A": (0, 0, 0), "B": (2000, 0, 0)})
    st = lm.link_state("A", "B")
    assert st.down and st.down_reason == "out_of_range"
    assert lm.pool("A", "B").level == 0.0


def test_link_comes_back_when_node_returns():
    lm = make()
    lm.update({"A": POS["A"]})
    lm.update(POS)
    assert lm.link_state("A", "B").down is False
    assert lm.pool("A", "B").level > 0


def test_link_order_does_not_matter():
    lm = LinkManager(links=[("B", "A")])
    assert lm.pool("A", "B") is lm.pool("B", "A")
    assert link_key("B", "A") == ("A", "B")
    assert lm.links == [("A", "B")]


def test_duplicate_links_collapse():
    lm = LinkManager(links=[("A", "B"), ("B", "A")])
    assert len(lm.links) == 1


def test_neighbors():
    lm = LinkManager(links=[("A", "B"), ("B", "C")])
    assert lm.neighbors("B") == {"A", "C"}
    assert lm.neighbors("A") == {"B"}


def test_snapshot_fields_and_has_min_key():
    lm = make()
    snap = lm.snapshot()[("A", "B")]
    for field in ("distance", "key_rate", "fill_rate", "level", "fullness", "qber",
                  "suspect", "down", "usable", "has_min_key", "moving"):
        assert field in snap
    assert snap["has_min_key"] is False
    for _ in range(3):
        lm.update(POS)
    assert lm.snapshot()[("A", "B")]["has_min_key"] is True
    assert lm.pool("A", "B").level >= BLOCK_BITS


def test_shortfalls_are_summed_across_links():
    lm = LinkManager(links=[("A", "B"), ("B", "C")])
    lm.pool("A", "B").consume(256, is_command=True)
    lm.pool("B", "C").consume(256, is_command=True)
    lm.pool("B", "C").consume(256, is_command=True)
    assert lm.total_shortfalls() == 3


def test_same_seed_same_run():
    def run(seed):
        lm = LinkManager(links=[("A", "B")], seed=seed)
        lm.set_eavesdropper("A", "B", 0.25)
        out = []
        for _ in range(10):
            lm.update(POS)
            out.append(lm.link_state("A", "B").qber_est)
        return out
    assert run(5) == run(5)
    assert run(5) != run(6)


def test_invalid_input_raises():
    with pytest.raises(ValueError):
        LinkManager(links=[("A", "A")])
    with pytest.raises(ValueError):
        LinkManager(links=[("A", "B")], prefill_fraction=1.5)
    lm = make()
    with pytest.raises(ValueError):
        lm.update(POS, dt=0)
    with pytest.raises(KeyError):
        lm.set_eavesdropper("A", "Z", 0.5)
    with pytest.raises(KeyError):
        lm.pool("A", "Z")
