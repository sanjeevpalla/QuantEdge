"""Rulebook fixtures for the reference-candle strategies: S07 RCR, S08 GCR, S14 RCBO, S15 GCBO."""

from app.strategies.types import BREAKOUT_AT_CPR, SESSION_NOT_ALLOWED, Direction, Status
from tests.strategy_helpers import (
    PREV,
    D,
    bars,
    ctx,
    flat,
    k_at,
    only_trigger,
    other_for_short,
    other_index,
    run,
    session,
    triggers,
)

# ---- S07 RCR (big red candle 1: range 80 vs median 40) --------------------------------------------------------

RED_C1 = (20000, 20010, 19930, 19940)
BEAR_PIN = (19990, 20008, 19985, 19987)  # bearish pin, high 2 points under the reference high
SHORT_OTHER = other_for_short()


def rcr_day(pin_at: int, pin=BEAR_PIN, path=19960):
    return bars([RED_C1, *flat(path, pin_at - 2), pin])


def test_rcr_retest_signal_in_midday(strategies):
    ev = only_trigger(run(strategies, "S07", rcr_day(k_at(11, 0)), ctx(other=SHORT_OTHER)))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.SHORT
    assert ev.stop_basis == "REFERENCE_HIGH" and ev.details["reference"] == "TODAY"


def test_rcr_blocked_in_late_afternoon(strategies):
    ev = only_trigger(run(strategies, "S07", rcr_day(k_at(14, 30)), ctx(other=SHORT_OTHER)))
    assert ev.status == Status.REJECTED and SESSION_NOT_ALLOWED in ev.reason_codes


def test_rcr_close_above_high_cancels(strategies):
    rows = [RED_C1, *flat(19960, 2), (19990, 20020, 19985, 20015), *flat(19990, 3), BEAR_PIN]
    evs = run(strategies, "S07", bars(rows), ctx(other=SHORT_OTHER))
    assert not triggers(evs) and "SETUP_INVALIDATED_CLOSE_ABOVE" in evs[3].reason_codes


def test_rcr_reference_must_be_big_or_average_red(strategies):
    small = (20000, 20005, 19975, 19980)  # range 30 < median 40
    green = (19940, 20010, 19930, 20000)
    for c1 in (small, green):
        assert not triggers(run(strategies, "S07", bars([c1, *flat(19960, 3), BEAR_PIN]), ctx(other=SHORT_OTHER)))


def test_rcr_tolerance_below_the_high(strategies):
    near = (19975, 19994, 19970, 19972)  # high 0.08% below 20010
    roomy = ctx(cpr_bottom=19800, cpr_top=19840, cpr_pivot=19820, pdl=19700, other=SHORT_OTHER)
    assert only_trigger(run(strategies, "S07", rcr_day(6, near), roomy)).status == Status.CONFIRMED
    far = (19960, 19980, 19956, 19958)  # high 0.15% below
    assert not triggers(run(strategies, "S07", rcr_day(6, far), ctx(other=SHORT_OTHER)))


def test_rcr_no_minimum_pullback(strategies):
    assert only_trigger(run(strategies, "S07", rcr_day(2), ctx(other=SHORT_OTHER))).candle_number == 2


def test_rcr_cpr_confluence_flag_and_stop_above_cpr(strategies):
    c = ctx(cpr_class="WIDE", cpr_bottom=19995, cpr_top=20030, cpr_pivot=20012, other=SHORT_OTHER)
    ev = only_trigger(run(strategies, "S07", rcr_day(6), c))
    assert "CPR_CONFLUENCE" in ev.flags and ev.stop_basis == "CPR_TOP" and ev.status == Status.CONFIRMED


def test_rcr_previous_day_reference(strategies):
    prev = session(PREV, [RED_C1, *flat(19960, 10)])
    today_c1 = (19960, 19965, 19955, 19962)  # small: today's candle 1 does not qualify
    ev = only_trigger(run(strategies, "S07", bars([today_c1, *flat(19960, 3), BEAR_PIN]),
                          ctx(prior_sessions=(prev,), other=SHORT_OTHER)))
    assert ev.details["reference"] == "PREVIOUS_DAY"


def test_rcr_swing_low_too_close_is_passed_over(strategies):
    """An intraday swing is a level target, not a major level: closer than 1.5R it is skipped for 2R."""
    path = [(19995, 19998, 19990, 19992), (19992, 19995, 19985, 19988), (19988, 19990, 19980, 19984),
            (19984, 19986, 19952, 19970), (19970, 19985, 19975, 19980), (19980, 19988, 19980, 19985),
            (19985, 19992, 19985, 19990)]
    ev = only_trigger(run(strategies, "S07", bars([RED_C1, *path, BEAR_PIN]), ctx(other=SHORT_OTHER)))
    assert ev.status == Status.CONFIRMED and ev.targets[0].name.endswith("R")


# ---- S08 GCR (big green candle 1: range 75) -------------------------------------------------------------------

GREEN_C1 = (20000, 20070, 19995, 20065)
BULL_PIN = (20010, 20012, 19990, 20011)


def gcr_day(pin_at: int, pin=BULL_PIN, path=20030, pre=()):
    return bars([GREEN_C1, *pre, *flat(path, pin_at - 2 - len(pre)), pin])


def test_gcr_retest_signal(strategies):
    ev = only_trigger(run(strategies, "S08", gcr_day(k_at(10, 45)), ctx()))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.LONG
    assert ev.stop_basis == "STRUCTURAL_BELOW" and "NO_FOLLOW_THROUGH" in ev.flags


def test_gcr_blocked_after_midday(strategies):
    ev = only_trigger(run(strategies, "S08", gcr_day(k_at(14, 15)), ctx()))
    assert SESSION_NOT_ALLOWED in ev.reason_codes


def test_gcr_bullish_pin_candle_1_qualifies_small_green_and_red_do_not(strategies):
    pin_c1 = (20000, 20003, 19980, 20002)
    pin = (20000, 20002, 19982, 20001)
    assert only_trigger(run(strategies, "S08", bars([pin_c1, *flat(20010, 3), pin]), ctx())).status == Status.CONFIRMED
    for c1 in [(20000, 20025, 19995, 20020), (20065, 20070, 19995, 20000)]:
        assert not triggers(run(strategies, "S08", bars([c1, *flat(20030, 3), BULL_PIN]), ctx()))


def test_gcr_overshoot_rules(strategies):
    wick = (20000, 20002, 19981, 20001)  # low 0.07% under the reference low
    assert only_trigger(run(strategies, "S08", gcr_day(6, wick), ctx())).status == Status.CONFIRMED
    cancel = gcr_day(8, pre=[(19990, 19992, 19950, 19955)])  # close 0.20% under the low
    assert not triggers(run(strategies, "S08", cancel, ctx()))
    shallow = gcr_day(8, pre=[(19990, 19992, 19982, 19985)])  # close only 0.05% under the low
    assert only_trigger(run(strategies, "S08", shallow, ctx())).status == Status.CONFIRMED


def test_gcr_stop_falls_back_to_confirmation_low_without_structure(strategies):
    c = ctx(cpr_bottom=19500, cpr_top=19540, cpr_pivot=19520, pdh=20500)
    ev = only_trigger(run(strategies, "S08", gcr_day(6), c))
    assert ev.stop_basis == "CONFIRMATION_LOW"


def test_gcr_base_without_pin_is_no_signal(strategies):
    rows = [GREEN_C1, *flat(20030, 3), *flat(19998, 6)]
    assert not triggers(run(strategies, "S08", bars(rows), ctx()))


def test_gcr_previous_day_reference(strategies):
    prev = session(PREV, [GREEN_C1, *flat(20030, 10)])
    ev = only_trigger(run(strategies, "S08", bars([(20030, 20033, 20027, 20031), *flat(20030, 3), BULL_PIN]),
                          ctx(prior_sessions=(prev,))))
    assert ev.details["reference"] == "PREVIOUS_DAY"


# ---- S14 RCBO -------------------------------------------------------------------------------------------------

BREAKOUT = (20000, 20025, 19998, 20020)


def rcbo_day(at: int, brk=BREAKOUT, c1=RED_C1, path=19960):
    return bars([c1, *flat(path, at - 2), brk])


def test_rcbo_breakout_signal(strategies):
    ev = only_trigger(run(strategies, "S14", rcbo_day(k_at(14, 0)), ctx()))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.LONG and ev.stop_basis == "BREAKOUT_CANDLE_LOW"


def test_rcbo_breakout_at_cpr_blocked(strategies):
    inside = ctx(cpr_bottom=20000, cpr_top=20050, cpr_pivot=20025)
    assert BREAKOUT_AT_CPR in only_trigger(run(strategies, "S14", rcbo_day(8), inside)).reason_codes
    just_below = ctx(cpr_bottom=20030, cpr_top=20080, cpr_pivot=20055)  # close 0.05% under the CPR
    assert BREAKOUT_AT_CPR in only_trigger(run(strategies, "S14", rcbo_day(8), just_below)).reason_codes
    clear = ctx(cpr_bottom=20050, cpr_top=20100, cpr_pivot=20075)  # 0.15% under: not "at" the CPR
    assert BREAKOUT_AT_CPR not in only_trigger(run(strategies, "S14", rcbo_day(8), clear)).reason_codes


def test_rcbo_previous_day_reference_unbroken_or_broken(strategies):
    today_c1 = (19960, 19965, 19955, 19962)
    unbroken = session(PREV, [RED_C1, *flat(19960, 10)])
    ev = only_trigger(run(strategies, "S14", rcbo_day(8, c1=today_c1), ctx(prior_sessions=(unbroken,))))
    assert ev.status == Status.CONFIRMED and ev.details["reference"] == "PREVIOUS_DAY"
    broken = session(PREV, [RED_C1, *flat(19960, 5), (19990, 20030, 19985, 20025), *flat(20000, 4)])
    assert not triggers(run(strategies, "S14", rcbo_day(8, c1=today_c1), ctx(prior_sessions=(broken,))))


def test_rcbo_other_index_at_resistance_blocks(strategies):
    blocked = other_index(price=44100, open_=44000, cpr=(44050, 44150))
    ev = only_trigger(run(strategies, "S14", rcbo_day(8), ctx(other=blocked)))
    assert ev.status == Status.REJECTED and "OTHER_INDEX_INSIDE_CPR" in ev.reason_codes


def test_rcbo_weak_breakout_candle_allowed_and_pdh_fallback_stop(strategies):
    doji_brk = (20011, 20016, 20009, 20012)
    assert only_trigger(run(strategies, "S14", rcbo_day(8, doji_brk), ctx())).status == Status.CONFIRMED
    tall = (19880, 20040, 19878, 20035)
    ev = only_trigger(run(strategies, "S14", rcbo_day(8, tall, path=19900), ctx(pdh=19955)))
    assert ev.stop_basis == "PDH" and ev.status == Status.CONFIRMED


def test_rcbo_small_red_candle_is_no_setup(strategies):
    assert not triggers(run(strategies, "S14", rcbo_day(8, c1=(20000, 20005, 19975, 19980)), ctx()))


# ---- S15 GCBO -------------------------------------------------------------------------------------------------

BREAKDOWN = (19990, 19992, 19965, 19970)


def gcbo_day(at: int, brk=BREAKDOWN, c1=GREEN_C1, path=20030):
    return bars([c1, *flat(path, at - 2), brk])


def test_gcbo_breakdown_signal(strategies):
    ev = only_trigger(run(strategies, "S15", gcbo_day(k_at(14, 30)), ctx(other=SHORT_OTHER)))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.SHORT
    assert ev.stop_basis == "BREAKDOWN_CANDLE_HIGH" and ev.targets[0].name == "2R"  # FIXED_R


def test_gcbo_pin_reference_and_cpr_block(strategies):
    pin_c1 = (20000, 20003, 19980, 20002)
    ev = only_trigger(run(strategies, "S15", gcbo_day(8, (19970, 19972, 19950, 19955), c1=pin_c1, path=20000),
                          ctx(other=SHORT_OTHER)))
    assert ev.status == Status.CONFIRMED
    for lo, hi, blocked in [(19950, 19990, True), (19920, 19960, True), (19900, 19940, False)]:
        c = ctx(cpr_bottom=lo, cpr_top=hi, cpr_pivot=(lo + hi) / 2, other=SHORT_OTHER)
        reasons = only_trigger(run(strategies, "S15", gcbo_day(8), c)).reason_codes
        assert (BREAKOUT_AT_CPR in reasons) == blocked


def test_gcbo_previous_day_reference(strategies):
    today_c1 = (20030, 20033, 20027, 20031)
    unbroken = session(PREV, [GREEN_C1, *flat(20030, 10)])
    ev = only_trigger(run(strategies, "S15", gcbo_day(8, c1=today_c1), ctx(prior_sessions=(unbroken,),
                                                                            other=SHORT_OTHER)))
    assert ev.details["reference"] == "PREVIOUS_DAY"
    broken = session(PREV, [GREEN_C1, *flat(20030, 5), (19990, 19992, 19960, 19965), *flat(19990, 4)])
    assert not triggers(run(strategies, "S15", gcbo_day(8, c1=today_c1), ctx(prior_sessions=(broken,),
                                                                             other=SHORT_OTHER)))


def test_gcbo_other_index_at_support_blocks(strategies):
    at_support = other_for_short(pdl=43880)
    ev = only_trigger(run(strategies, "S15", gcbo_day(8), ctx(other=at_support)))
    assert ev.status == Status.REJECTED and "OTHER_INDEX_AT_PDL" in ev.reason_codes


def test_gcbo_close_within_gcr_overshoot_is_not_a_breakdown(strategies):
    assert not triggers(run(strategies, "S15", gcbo_day(8, (19990, 19992, 19982, 19985)), ctx(other=SHORT_OTHER)))
    assert D("19985") > D("19995") - D("19.995")  # within GCR's 0.10% overshoot
