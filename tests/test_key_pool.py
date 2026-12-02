# Unit tests for world/key_pool.py
#
# Run:  python -m pytest tests/test_key_pool.py -v
import pytest
from world.key_pool import KeyPool, BLOCK_BITS


def test_starts_empty():
    p = KeyPool(capacity_bits=1000)
    assert p.level == 0.0
    assert p.fullness() == 0.0


def test_fill_adds_key_and_caps_at_capacity():
    p = KeyPool(capacity_bits=1000)
    p.fill(300)
    assert p.level == 300
    p.fill(900)                      # would be 1200, but capacity is 1000
    assert p.level == 1000
    assert p.fullness() == 1.0


def test_consume_deducts_when_enough():
    p = KeyPool(capacity_bits=1000, reserve_fraction=0.0)
    p.fill(500)
    assert p.consume(200, is_command=False) is True
    assert p.level == 300


def test_consume_fails_when_not_enough():
    p = KeyPool(capacity_bits=1000, reserve_fraction=0.0)
    p.fill(100)
    assert p.consume(200, is_command=False) is False
    assert p.level == 100            # nothing taken on failure


def test_reserve_blocks_noncommands_but_allows_commands():
    # 1000 capacity, 20% reserve = bottom 200 bits are command-only
    p = KeyPool(capacity_bits=1000, reserve_fraction=0.20)
    p.fill(200)                      # exactly at the reserve line
    # telemetry (non-command) sees 0 usable (200 - 200 reserve)
    assert p.available(is_command=False) == 0
    assert p.consume(50, is_command=False) is False
    # a command can still use it
    assert p.consume(50, is_command=True) is True
    assert p.level == 150


def test_depletion_event_counted():
    p = KeyPool(capacity_bits=1000, reserve_fraction=0.0)
    p.fill(256)
    assert p.depletion_events == 0
    p.consume(256, is_command=True)  # empties the pool
    assert p.level == 0.0
    assert p.depletion_events == 1


def test_fullness_tracks_level():
    p = KeyPool(capacity_bits=1000)
    p.fill(250)
    assert p.fullness() == 0.25


def test_invalid_construction_raises():
    with pytest.raises(ValueError):
        KeyPool(capacity_bits=0)
    with pytest.raises(ValueError):
        KeyPool(capacity_bits=100, reserve_fraction=1.0)


def test_negative_amounts_raise():
    p = KeyPool(capacity_bits=1000)
    with pytest.raises(ValueError):
        p.fill(-10)
    with pytest.raises(ValueError):
        p.consume(-10, is_command=True)


def test_one_block_is_256_bits():
    assert BLOCK_BITS == 256


def test_shortfall_counted_when_request_refused():
    p = KeyPool(capacity_bits=1000, reserve_fraction=0.0)
    p.fill(100)
    assert p.shortfalls == 0
    assert p.consume(256, is_command=True) is False      # not enough key
    assert p.consume(256, is_command=True) is False
    assert p.shortfalls == 2
    assert p.level == 100                                # nothing was taken
    assert p.depletion_events == 0                       # never hit exactly zero


def test_successful_consume_is_not_a_shortfall():
    p = KeyPool(capacity_bits=1000, reserve_fraction=0.0)
    p.fill(500)
    assert p.consume(256, is_command=True) is True
    assert p.shortfalls == 0
