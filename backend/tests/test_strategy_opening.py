"""Rulebook fixtures for the opening strategies: S01 OD, S02 ODR, S03 PPT, S04 Evening Star, S05 Morning Star,
S09 Gap Up Rejection."""

from app.strategies.types import (
    CROSS_INDEX_NOT_CONFIRMED,
    GAP_ALREADY_FILLED,
    INSUFFICIENT_ROOM,
    SETUP_EXPIRED,
    STOP_TOO_WIDE,
    Direction,
    Status,
)
from tests.strategy_helpers import (
    DEFAULT_DAILY,
    D,
    bars,
    ctx,
    flat,
    only_trigger,
    other_for_short,
    other_index,
    pivots,
    run,
    triggers,
)

# ---- S01 OD ---------------------------------------------------------------------------------------------------


def test_od_long_with_room(strategies):
    ev = only_trigger(run(strategies, "S01", bars([(19990, 20045, 19985, 20040)]), ctx()))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.LONG
    assert ev.stop_basis == "PDH_CONFLUENCE" and ev.stop == D("19993.99")
    assert ev.targets[0].name == "2R" and ev.targets[0].price == D("20132.02")
    assert "PREFERRED_SHAPE" in ev.flags  # strong bullish candle


def test_od_r1_just_above_no_longer_blocks(strategies):
    """Rulebook 0.18 FIXED_R: R1 just above no longer rejects; the target is 2R and the stop trails later."""
    c = ctx(pivots=pivots(daily={**DEFAULT_DAILY, "r1": 20080}))
    ev = only_trigger(run(strategies, "S01", bars([(19990, 20045, 19985, 20040)]), c))
    assert ev.status == Status.CONFIRMED and ev.targets[0].name == "2R"
    assert "ODR_WATCH" not in ev.flags


def test_od_gap_up_with_r1_close_is_confirmed_without_handover(strategies):
    c = ctx(pivots=pivots(daily={**DEFAULT_DAILY, "r1": 20080}))
    ev = only_trigger(run(strategies, "S01", bars([(20010, 20045, 20005, 20040)]), c))
    assert INSUFFICIENT_ROOM not in ev.reason_codes and "ODR_WATCH" not in ev.flags


def test_od_short_below_pdl(strategies):
    ev = only_trigger(run(strategies, "S01", bars([(19810, 19815, 19750, 19755)]), ctx(other=other_for_short())))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.SHORT and ev.stop_basis == "PDL_CONFLUENCE"


def test_od_close_exactly_at_pdh_or_below_is_no_setup(strategies):
    assert not triggers(run(strategies, "S01", bars([(19990, 20010, 19985, 20000)]), ctx()))
    assert not triggers(run(strategies, "S01", bars([(19950, 19999, 19945, 19990)]), ctx()))


def test_od_long_upper_wick_still_signals_without_shape_flag(strategies):
    ev = only_trigger(run(strategies, "S01", bars([(19995, 20080, 19990, 20010)]), ctx()))
    assert ev.status == Status.CONFIRMED and "PREFERRED_SHAPE" not in ev.flags


def test_od_falls_back_to_candle1_low_then_rejects_when_too_wide(strategies):
    ok = only_trigger(run(strategies, "S01", bars([(20180, 20200, 20100, 20190)]), ctx()))
    assert ok.status == Status.CONFIRMED and ok.stop_basis == "CANDLE1_LOW"
    wide = only_trigger(run(strategies, "S01", bars([(20180, 20200, 20050, 20190)]), ctx()))
    assert wide.status == Status.REJECTED and STOP_TOO_WIDE in wide.reason_codes


def test_od_only_candle_one(strategies):
    evs = run(strategies, "S01", bars([(19950, 19960, 19945, 19955), (19955, 20060, 19950, 20050)]), ctx())
    assert not triggers(evs)


# ---- S02 ODR --------------------------------------------------------------------------------------------------

ODR_CTX = dict(pdh=19800, pdl=19600, cpr_bottom=19680, cpr_top=19720, cpr_pivot=19700,
               pivots=pivots(daily={"pp": 19700, "r1": 20500, "s1": 19300}, weekly={"pp": 20100}),
               other=other_for_short())
ODR_C1 = (20040, 20085, 20030, 20080)
ODR_TRIGGER = (20050, 20055, 20015, 20020)


def test_odr_signal_on_close_below_candle1_low(strategies):
    evs = run(strategies, "S02", bars([ODR_C1, *flat(20060, 3), ODR_TRIGGER]), ctx(**ODR_CTX))
    ev = only_trigger(evs)
    assert ev.status == Status.CONFIRMED and ev.candle_number == 5 and ev.direction == Direction.SHORT
    assert ev.stop == D("20106.01") and ev.stop_basis == "RESISTANCE_CLUSTER"
    assert evs[1].status == Status.CANDIDATE


def test_odr_resistance_too_far_or_gap_too_small(strategies):
    far = dict(ODR_CTX, pivots=pivots(daily={"pp": 19700, "r1": 20500}, weekly={"pp": 20140}))
    assert not triggers(run(strategies, "S02", bars([ODR_C1, *flat(20060, 3), ODR_TRIGGER]), ctx(**far)))
    small_gap = (19815, 19860, 19810, 19855)  # open 0.08% above PDH
    c = ctx(**dict(ODR_CTX, pivots=pivots(daily={"pp": 19700}, weekly={"pp": 19870})))
    assert not triggers(run(strategies, "S02", bars([small_gap, *flat(19830, 3), (19830, 19832, 19800, 19805)]), c))


def test_odr_trigger_window_ends_at_candle_18(strategies):
    on18 = run(strategies, "S02", bars([ODR_C1, *flat(20060, 16), ODR_TRIGGER]), ctx(**ODR_CTX))
    assert only_trigger(on18).candle_number == 18
    on19 = run(strategies, "S02", bars([ODR_C1, *flat(20060, 17), ODR_TRIGGER]), ctx(**ODR_CTX))
    assert not triggers(on19) and SETUP_EXPIRED in on19[-1].reason_codes


def test_odr_cancelled_by_close_above_resistance_but_not_by_wick(strategies):
    cancelled = [ODR_C1, (20080, 20110, 20075, 20105), *flat(20060, 2), ODR_TRIGGER]
    assert not triggers(run(strategies, "S02", bars(cancelled), ctx(**ODR_CTX)))
    wick = [ODR_C1, (20080, 20120, 20075, 20090), *flat(20060, 2), ODR_TRIGGER]
    assert only_trigger(run(strategies, "S02", bars(wick), ctx(**ODR_CTX))).status == Status.CONFIRMED


def test_odr_no_mirror_and_stop_too_wide(strategies):
    gap_down = (19580, 19585, 19520, 19525)
    assert not triggers(run(strategies, "S02", bars([gap_down, *flat(19540, 4)]), ctx(**ODR_CTX)))
    wide = run(strategies, "S02", bars([ODR_C1, *flat(20060, 3), (20030, 20035, 19955, 19960)]), ctx(**ODR_CTX))
    assert STOP_TOO_WIDE in only_trigger(wide).reason_codes


# ---- S03 PPT --------------------------------------------------------------------------------------------------

PPT_LONG = (19890, 19960, 19885, 19950)


def test_ppt_long_opening_inside_cpr(strategies):
    ev = only_trigger(run(strategies, "S03", bars([PPT_LONG]), ctx(pdh=20150)))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.LONG
    assert ev.stop_basis == "CPR_BOTTOM" and ev.targets[0].name == "2R"


def test_ppt_other_index_must_be_beyond_its_cpr_and_clear(strategies):
    inside = other_index(price=44050, open_=44000)
    assert CROSS_INDEX_NOT_CONFIRMED in only_trigger(run(strategies, "S03", bars([PPT_LONG]),
                                                         ctx(pdh=20150, other=inside))).reason_codes
    at_res = other_index(extra_pivots={"r1": 44520})
    ev = only_trigger(run(strategies, "S03", bars([PPT_LONG]), ctx(pdh=20150, other=at_res)))
    assert ev.status == Status.REJECTED and "OTHER_INDEX_AT_DAILY_R1" in ev.reason_codes


def test_ppt_needs_close_beyond_and_an_engulf(strategies):
    for c1 in [(19890, 19930, 19885, 19922), (19890, 19915, 19885, 19910), (19925, 19960, 19922, 19950)]:
        assert not triggers(run(strategies, "S03", bars([c1]), ctx(pdh=20150)))


def test_ppt_short_mirror(strategies):
    ev = only_trigger(run(strategies, "S03", bars([(19910, 19915, 19840, 19850)]),
                          ctx(pdl=19650, other=other_for_short())))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.SHORT and ev.stop_basis == "CPR_TOP"


def test_ppt_overlap_with_od_targets_2r(strategies):
    ev = only_trigger(run(strategies, "S03", bars([PPT_LONG]), ctx(pdh=19940)))
    assert ev.status == Status.CONFIRMED and "OVERLAP_S01" in ev.flags and ev.targets[0].name == "2R"


def test_ppt_wide_cpr_stop_too_wide(strategies):
    c = ctx(cpr_bottom=19800, cpr_top=19940, cpr_pivot=19870, pdh=20300)
    ev = only_trigger(run(strategies, "S03", bars([(19850, 19990, 19845, 19980)]), c))
    assert STOP_TOO_WIDE in ev.reason_codes


# ---- S04 Evening Star -----------------------------------------------------------------------------------------

ES_CTX = dict(cpr_bottom=19700, cpr_top=19740, cpr_pivot=19720, pdl=19600, other=other_for_short(),
              pivots=pivots(daily={**DEFAULT_DAILY, "pp": 19720}))


def test_evening_star_trigger_on_candle_1(strategies):
    ev = only_trigger(run(strategies, "S04", bars([(20060, 20070, 19990, 19995)]), ctx(**ES_CTX)))
    assert ev.status == Status.CONFIRMED and ev.candle_number == 1 and ev.stop_basis == "ENTRY_CANDLE_HIGH"


def test_evening_star_later_trigger_and_doji_start(strategies):
    later = [(20080, 20090, 20040, 20045), *flat(20040, 1), (20030, 20035, 19980, 19985)]
    assert only_trigger(run(strategies, "S04", bars(later), ctx(**ES_CTX))).candle_number == 3
    doji = [(20060, 20080, 20040, 20061), (20055, 20060, 20020, 20025), (20020, 20025, 19975, 19980)]
    assert only_trigger(run(strategies, "S04", bars(doji), ctx(**ES_CTX))).candle_number == 3


def test_evening_star_bullish_start_or_small_gap_is_no_setup(strategies):
    assert not triggers(run(strategies, "S04", bars([(20060, 20090, 20055, 20085), (20080, 20082, 19980, 19985)]),
                            ctx(**ES_CTX)))
    assert not triggers(run(strategies, "S04", bars([(20020, 20025, 19990, 19995)]), ctx(**ES_CTX)))


def test_evening_star_wick_does_not_cancel_but_close_does(strategies):
    c1 = (20080, 20090, 20040, 20045)
    wick = [c1, (20045, 20100, 20040, 20050), *flat(20040, 1), (20030, 20035, 19980, 19985)]
    assert only_trigger(run(strategies, "S04", bars(wick), ctx(**ES_CTX))).status == Status.CONFIRMED
    close = [c1, (20045, 20100, 20040, 20095), *flat(20040, 2), (20030, 20035, 19980, 19985)]
    evs = run(strategies, "S04", bars(close), ctx(**ES_CTX))
    assert not triggers(evs) and "SETUP_INVALIDATED_NEW_HIGH" in evs[1].reason_codes


def test_evening_star_expires_after_candle_12(strategies):
    rows = [(20080, 20090, 20040, 20045), *flat(20040, 11), (20030, 20035, 19980, 19985)]
    assert not triggers(run(strategies, "S04", bars(rows), ctx(**ES_CTX)))


# ---- S05 Morning Star -----------------------------------------------------------------------------------------


def test_morning_star_trigger_on_candle_1(strategies):
    ev = only_trigger(run(strategies, "S05", bars([(19740, 19810, 19730, 19805)]), ctx()))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.LONG and ev.stop_basis == "PDL"


def test_morning_star_falls_back_to_entry_candle_stop(strategies):
    rows = [(19760, 19790, 19750, 19785), *flat(19785, 2), (19880, 19965, 19880, 19960)]
    ev = only_trigger(run(strategies, "S05", bars(rows), ctx(pdh=20300)))
    assert ev.candle_number == 4 and ev.stop_basis == "ENTRY_CANDLE_LOW" and ev.status == Status.CONFIRMED


def test_morning_star_invalidation_and_expiry(strategies):
    c1 = (19740, 19760, 19730, 19755)
    assert only_trigger(run(strategies, "S05", bars([c1, (19755, 19760, 19700, 19750), (19790, 19810, 19785, 19805)]),
                            ctx())).status == Status.CONFIRMED  # wick below candle 1 does not cancel
    closed = run(strategies, "S05", bars([c1, (19755, 19760, 19700, 19720), *flat(19740, 2),
                                          (19790, 19810, 19785, 19805)]), ctx())
    assert not triggers(closed) and "SETUP_INVALIDATED_NEW_LOW" in closed[1].reason_codes
    late = run(strategies, "S05", bars([c1, *flat(19750, 11), (19790, 19810, 19785, 19805)]), ctx())
    assert not triggers(late)


# ---- S09 Gap Up Rejection -------------------------------------------------------------------------------------

GUR_PIVOTS = pivots(daily={"pp": 19900, "r1": 20140, "r2": 20190, "s1": 19400})
GUR_C1 = (20160, 20170, 20120, 20125)


def test_gap_up_rejection_signal(strategies):
    ev = only_trigger(run(strategies, "S09", bars([GUR_C1]), ctx(pivots=GUR_PIVOTS, other=other_for_short())))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.SHORT
    assert ev.stop == D("20196.04") and ev.targets[0].name == "2R"  # FIXED_R


def test_gap_up_rejection_no_setup_cases(strategies):
    c = ctx(pivots=GUR_PIVOTS, other=other_for_short())
    assert not triggers(run(strategies, "S09", bars([(20040, 20050, 20010, 20015)]), c))  # gap 0.2%: not big
    assert not triggers(run(strategies, "S09", bars([(20130, 20170, 20125, 20160)]), c))  # bullish
    far = ctx(pivots=pivots(daily={"pp": 19900, "r1": 20140, "r2": 20232}), other=other_for_short())
    assert not triggers(run(strategies, "S09", bars([GUR_C1]), far))  # resistance 0.36% above the high
    filled = run(strategies, "S09", bars([(20160, 20170, 19980, 19990)]), c)
    assert not triggers(filled) and GAP_ALREADY_FILLED in filled[0].reason_codes


def test_gap_up_rejection_stop_too_wide_and_no_room(strategies):
    wide = ctx(pivots=pivots(daily={"pp": 19900, "r1": 20140, "r2": 20280}), other=other_for_short())
    wide_ev = only_trigger(run(strategies, "S09", bars([(20160, 20260, 20120, 20125)]), wide))
    assert STOP_TOO_WIDE in wide_ev.reason_codes
    tight = ctx(pdh=20040, pivots=GUR_PIVOTS, other=other_for_short())
    ev = only_trigger(run(strategies, "S09", bars([(20160, 20170, 20120, 20125)]), tight))
    assert INSUFFICIENT_ROOM not in ev.reason_codes and ev.targets[0].name == "2R"  # rulebook 0.18 FIXED_R
