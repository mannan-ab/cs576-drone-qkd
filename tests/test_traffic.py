import pytest
from collections import Counter
from traffic.generator import (TrafficGenerator, COMMAND,
                               DEFAULT_WEIGHTS, TIER_SIZE_BITS)


def collect(gen, seconds):
    return [m for t in range(seconds) for m in gen.step(float(t), 1.0)]


def test_arrival_count_matches_load():
    for load in (5.0, 50.0, 400.0):          # small, medium, and large (normal approx.) lambda
        msgs = collect(TrafficGenerator(["A", "B"], "G", load, seed=1), 200)
        assert len(msgs) / 200 == pytest.approx(load, rel=0.08)


def test_tier_mix_follows_weights():
    msgs = collect(TrafficGenerator(["A", "B"], "G", 200, seed=2), 100)
    counts = Counter(m.tier for m in msgs)
    for tier, share in DEFAULT_WEIGHTS.items():
        assert counts[tier] / len(msgs) == pytest.approx(share, abs=0.02)


def test_custom_weights():
    gen = TrafficGenerator(["A"], "G", 100, seed=3, weights={COMMAND: 1.0})
    assert {m.tier for m in collect(gen, 20)} == {COMMAND}


def test_commands_flow_from_gateway_and_the_rest_toward_it():
    for m in collect(TrafficGenerator(["A", "B", "C"], "G", 100, seed=4), 30):
        if m.tier == COMMAND:
            assert m.source == "G" and m.dest in ("A", "B", "C")
        else:
            assert m.dest == "G" and m.source in ("A", "B", "C")


def test_gateway_is_never_a_field_node():
    gen = TrafficGenerator(["A", "G", "B"], "G", 50, seed=5)
    assert gen.nodes == ["A", "B"]


def test_ids_are_unique_and_sizes_match_tier():
    msgs = collect(TrafficGenerator(["A"], "G", 100, seed=6), 20)
    assert len({m.msg_id for m in msgs}) == len(msgs)
    assert all(m.size_bits == TIER_SIZE_BITS[m.tier] for m in msgs)


def test_same_seed_same_traffic():
    a = [(m.tier, m.source, m.dest) for m in collect(TrafficGenerator(["A", "B"], "G", 50, seed=9), 10)]
    b = [(m.tier, m.source, m.dest) for m in collect(TrafficGenerator(["A", "B"], "G", 50, seed=9), 10)]
    c = [(m.tier, m.source, m.dest) for m in collect(TrafficGenerator(["A", "B"], "G", 50, seed=10), 10)]
    assert a == b and a != c


def test_zero_load_makes_nothing():
    assert collect(TrafficGenerator(["A"], "G", 0, seed=1), 10) == []


def test_invalid_input_raises():
    with pytest.raises(ValueError):
        TrafficGenerator(["G"], "G", 10)
    with pytest.raises(ValueError):
        TrafficGenerator(["A"], "G", -1)
