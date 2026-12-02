from agent.scheduler import Scheduler, QKD, STANDARD
from traffic.generator import COMMAND, TELEMETRY, ROUTINE
from world.key_pool import KeyPool, BLOCK_BITS


class FakeHW:
    # Just enough hardware for the scheduler: one pool, shared by every peer.
    def __init__(self, capacity=10_000, reserve=0.2, level=None):
        self.pool = KeyPool(capacity, reserve)
        self.pool.fill(capacity if level is None else level)

    def consume(self, peer, bits, is_command):
        return self.pool.consume(bits, is_command)

    def fullness(self, peer):
        return self.pool.fullness()


def test_a_command_takes_one_fresh_block_per_hop():
    hw, s = FakeHW(), Scheduler()
    before = hw.pool.level
    for i in range(3):
        assert s.protect(COMMAND, "H1", hw, now=0.0) == QKD
    assert hw.pool.level == before - 3 * BLOCK_BITS


def test_commands_may_use_the_reserve_but_telemetry_may_not():
    hw = FakeHW(level=2_100)                    # reserve is 2,000, so only 100 bits are usable
    s = Scheduler()
    assert s.protect(TELEMETRY, "H1", hw, 0.0) == STANDARD
    assert s.protect(COMMAND, "H1", hw, 0.0) == QKD


def test_without_priority_nobody_may_use_the_reserve():
    hw = FakeHW(level=2_100)
    assert Scheduler(use_priority=False).protect(COMMAND, "H1", hw, 0.0) == STANDARD


def test_routine_never_touches_the_pool_when_priority_is_on():
    hw, s = FakeHW(), Scheduler()
    before = hw.pool.level
    assert all(s.protect(ROUTINE, "H1", hw, t) == STANDARD for t in range(5))
    assert hw.pool.level == before


def test_routine_does_consume_key_when_priority_is_off():
    hw, s = FakeHW(), Scheduler(use_priority=False, use_refresh=False)
    s.protect(ROUTINE, "H1", hw, 0.0)
    assert hw.pool.level == 10_000 - BLOCK_BITS


# key refresh
def test_refresh_one_session_key_covers_many_messages():
    hw, s = FakeHW(), Scheduler(refresh_s=1.0)
    for i in range(50):
        assert s.protect(TELEMETRY, "H1", hw, now=0.5 + i * 0.001) == QKD
    assert hw.pool.level == 10_000 - BLOCK_BITS             # ONE block for 50 messages


def test_refresh_draws_a_new_key_after_expiry():
    hw, s = FakeHW(), Scheduler(refresh_s=1.0)
    s.protect(TELEMETRY, "H1", hw, 0.0)
    s.protect(TELEMETRY, "H1", hw, 0.9)                     # still valid
    s.protect(TELEMETRY, "H1", hw, 1.1)                     # expired -> refresh
    assert hw.pool.level == 10_000 - 2 * BLOCK_BITS


def test_without_refresh_every_message_draws_its_own_block():
    hw, s = FakeHW(), Scheduler(use_refresh=False)
    for i in range(10):
        s.protect(TELEMETRY, "H1", hw, 0.0)
    assert hw.pool.level == 10_000 - 10 * BLOCK_BITS


def test_sessions_are_per_peer_and_per_tier():
    hw, s = FakeHW(), Scheduler(use_priority=False)         # priority off => routine uses sessions
    s.protect(TELEMETRY, "H1", hw, 0.0)
    s.protect(TELEMETRY, "H2", hw, 0.0)                     # different peer -> own key
    s.protect(ROUTINE, "H1", hw, 0.0)                       # different tier -> own key
    assert hw.pool.level == 10_000 - 3 * BLOCK_BITS


# graceful degradation
def test_telemetry_stretches_its_refresh_interval_when_the_pool_runs_low():
    hw = FakeHW(level=4_000)                                # 40% full: below stretch_below
    s = Scheduler(refresh_s=1.0, stretched_refresh_s=5.0)
    s.protect(TELEMETRY, "H1", hw, 0.0)
    level = hw.pool.level
    assert s.protect(TELEMETRY, "H1", hw, 4.0) == QKD       # a healthy pool would have refreshed
    assert hw.pool.level == level
    s.protect(TELEMETRY, "H1", hw, 5.1)
    assert hw.pool.level == level - BLOCK_BITS


def test_telemetry_draws_no_new_key_once_the_pool_is_down_in_the_reserve():
    hw = FakeHW(level=1_500)                                # 15% full: inside the reserve
    s = Scheduler()
    assert s.protect(TELEMETRY, "H1", hw, 0.0) == STANDARD
    assert hw.pool.level == 1_500
    assert s.stats[TELEMETRY]["skipped"] == 1
    assert s.stats[TELEMETRY]["refused"] == 0               # a deliberate skip, not a failure


def test_a_session_key_already_paid_for_keeps_working_after_the_pool_drains():
    hw, s = FakeHW(), Scheduler(refresh_s=5.0)
    assert s.protect(TELEMETRY, "H1", hw, 0.0) == QKD
    hw.pool.level = 500                                     # pool collapses
    assert s.protect(TELEMETRY, "H1", hw, 2.0) == QKD       # same session key
    assert s.protect(TELEMETRY, "H1", hw, 6.0) == STANDARD  # expired and nothing to refresh with


def test_a_refused_request_is_counted_and_falls_back_to_standard():
    hw = FakeHW(capacity=1_000, level=400)                  # 40% full but only 200 usable
    s = Scheduler()
    assert s.protect(TELEMETRY, "H1", hw, 0.0) == STANDARD
    assert s.stats[TELEMETRY]["refused"] == 1


def test_stats_track_key_spent_per_tier():
    hw, s = FakeHW(), Scheduler()
    s.protect(COMMAND, "H1", hw, 0.0)
    s.protect(COMMAND, "H1", hw, 0.0)
    s.protect(TELEMETRY, "H1", hw, 0.0)
    assert s.stats[COMMAND]["key_bits"] == 2 * BLOCK_BITS
    assert s.stats[TELEMETRY]["key_bits"] == BLOCK_BITS
    assert s.stats[COMMAND][QKD] == 2
