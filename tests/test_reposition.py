import math
import pytest
from agent.reposition import RepositionController, RepositionConfig

HOME = (0.0, 0.0, 60.0)
P1 = (300.0, 0.0, 0.0)        # partner on the +x side
P2 = (-300.0, 0.0, 0.0)       # partner on the -x side


def link(f, sus=False, down=False):
    return {"fullness": f, "suspect": sus, "down": down}


def scene(f1=0.05, f2=0.9, **kw):
    # A hub at HOME with a starving partner (P1) and a healthy one (P2).
    links = {"P1": link(f1), "P2": link(f2)}
    nbr = {"P1": P1, "P2": P2}
    others = {"P1": P1, "P2": P2}
    return links, nbr, others


def ctl(**cfg):
    return RepositionController(HOME, RepositionConfig(**cfg))


def decide(c, now, pos=HOME, battery=90.0, scn=None):
    links, nbr, others = scn or scene()
    return c.decide(now, pos, battery, links, nbr, others)


def test_a_disabled_controller_never_moves():
    c = RepositionController(HOME, enabled=False)
    assert all(decide(c, t) is None for t in range(0, 200, 10))


def test_healthy_links_cause_no_move():
    c = ctl()
    scn = scene(f1=0.9, f2=0.9)
    assert all(decide(c, t, scn=scn) is None for t in range(0, 300, 10))


def test_it_waits_for_a_sustained_shortage():
    c = ctl(trigger_s=30)
    assert decide(c, 0) is None
    assert decide(c, 29) is None
    assert decide(c, 30) is not None


def test_a_brief_dip_is_forgotten():
    c = ctl(trigger_s=30)
    decide(c, 0)                                          # low...
    decide(c, 20, scn=scene(f1=0.8))                      # ...recovers
    assert decide(c, 40) is None                          # the clock restarted at t=40
    assert decide(c, 70) is not None


def test_it_moves_one_step_toward_the_starving_partner():
    c = ctl(trigger_s=0)
    d = decide(c, 0)
    assert d.target[0] > HOME[0]                          # toward P1 (+x), away from P2
    assert math.dist(d.target, HOME) == pytest.approx(50.0)
    assert d.target[2] == HOME[2]                         # same altitude
    assert d.gain_bps > 0 and "P1" in d.reason


def test_it_never_chases_a_link_whose_key_is_being_discarded():
    c = ctl(trigger_s=0)
    for flagged in (link(0.05, sus=True), link(0.05, down=True)):
        links = {"P1": flagged, "P2": link(0.9)}
        assert c.decide(0, HOME, 90, links, {"P1": P1, "P2": P2}, {}) is None


def test_cooldown_blocks_a_second_move():
    c = ctl(trigger_s=0, cooldown_s=60)
    first = decide(c, 0)
    pos = first.target
    assert decide(c, 30, pos=pos) is None
    assert decide(c, 61, pos=pos) is not None


def test_the_leash_keeps_the_hub_near_home():
    c = ctl(trigger_s=0, leash_m=200)
    at_leash = (200.0, 0.0, 60.0)                         # as far toward P1 as allowed
    d = decide(c, 0, pos=at_leash)
    assert d is None or math.dist(d.target, HOME) <= 200 + 1e-6


def test_it_keeps_its_distance_from_other_drones():
    c = ctl(trigger_s=0, min_sep_m=20)
    links, nbr, others = scene()
    blocker = (50.0, 0.0, 60.0)                           # sitting on the best spot
    others = {**others, "X": blocker}
    d = c.decide(0, HOME, 90, links, nbr, others)
    assert d is None or math.dist(d.target, blocker) >= 20


def test_it_will_not_move_on_a_low_battery():
    c = ctl(trigger_s=0, min_battery_pct=30)
    assert decide(c, 0, battery=25.0) is None
    assert decide(c, 1, battery=90.0) is not None


def test_it_will_not_break_a_link_by_flying_out_of_range():
    c = ctl(trigger_s=0, max_range_m=310)                 # P2 is 300 m away: any step away breaks it
    links, nbr, _ = scene()
    d = c.decide(0, HOME, 90, links, nbr, {})
    assert d is None or math.dist(d.target, P2) <= 310 + 1e-6


def test_a_move_that_cannot_pay_for_itself_is_rejected():
    assert decide(ctl(trigger_s=0, stay_s=0.5), 0) is None            # no time to recoup the loss
    assert decide(ctl(trigger_s=0, min_gain=0.9), 0) is None           # gain too small to bother


def test_moves_are_logged():
    c = ctl(trigger_s=0)
    d = decide(c, 7)
    assert c.moves == [(7, d.target, d.reason)]


# returning home
def test_it_returns_home_only_after_a_sustained_recovery():
    c = ctl(recover_s=60, recover_fullness=0.6)
    away = (100.0, 0.0, 60.0)
    healthy = scene(f1=0.9, f2=0.9)
    assert decide(c, 0, pos=away, scn=healthy) is None                  # not healthy for long enough
    assert decide(c, 59, pos=away, scn=healthy) is None
    d = decide(c, 60, pos=away, scn=healthy)
    assert d is not None and "home" in d.reason
    assert math.dist(d.target, HOME) < math.dist(away, HOME)
    assert math.dist(d.target, away) == pytest.approx(50.0)


def test_it_does_not_return_home_if_a_link_dips_again():
    c = ctl(recover_s=60, trigger_s=1000)
    away = (100.0, 0.0, 60.0)
    decide(c, 0, pos=away, scn=scene(0.9, 0.9))
    decide(c, 40, pos=away, scn=scene(0.5, 0.9))                        # not healthy any more
    assert decide(c, 70, pos=away, scn=scene(0.9, 0.9)) is None


def test_it_stays_put_once_home():
    c = ctl(recover_s=0)
    assert decide(c, 100, pos=HOME, scn=scene(0.9, 0.9)) is None


def test_the_last_step_home_does_not_overshoot():
    c = ctl(recover_s=0)
    near = (20.0, 0.0, 60.0)
    d = decide(c, 10, pos=near, scn=scene(0.9, 0.9))
    assert d.target == pytest.approx(HOME)


def test_return_home_can_be_switched_off():
    c = ctl(recover_s=0, return_home=False)
    assert decide(c, 10, pos=(100.0, 0.0, 60.0), scn=scene(0.9, 0.9)) is None
