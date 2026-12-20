"""Rulebook fixtures for S06 Virgin CPR, S10 Gap Down Rejection, S13 CPRBO, S11 M and S12 W."""

from datetime import timedelta

from app.strategies.types import (
    BREAKOUT_CANDLE_TOO_WEAK,
    CPR_WIDTH_NOT_ALLOWED,
    INSUFFICIENT_ROOM,
    NOT_FIRST_APPROACH,
    SESSION_NOT_ALLOWED,
    STOP_TOO_WIDE,
    Direction,
    Status,
)
from tests.strategy_helpers import (
    DAY,
    DEFAULT_DAILY,
    PREV,
    D,
    bars,
    ctx,
    flat,
    k_at,
    only_trigger,
    other_for_short,
    other_index,
    pivots,
    run,
    session,
    triggers,
    zone,
)

SHORT_OTHER = other_for_short()

# ---- S06 Virgin CPR -------------------------------------------------------------------------------------------

VZ = zone("virgin_cpr_2026-12-10", 20100, 20140, 20120, age=3)
RALLY = [(20000, 20020, 19995, 20015), (20015, 20040, 20010, 20035), (20035, 20060, 20030, 20055),
         (20055, 20080, 20050, 20075)]
BEAR_PIN_AT_ZONE = (20090, 20130, 20085, 20088)


def test_virgin_cpr_bearish_pin_from_below(strategies):
    evs = run(strategies, "S06", bars([*RALLY, BEAR_PIN_AT_ZONE]), ctx(virgin_cprs=(VZ,), other=SHORT_OTHER))
    ev = only_trigger(evs)
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.SHORT and "A_CONFIRMATION" in ev.flags
    assert ev.details["zone_age_days"] == 3 and ev.targets[0].name == "2R"  # FIXED_R


def test_virgin_cpr_blocked_after_midday(strategies):
    rows = [*RALLY, *flat(20060, k_at(14, 0) - 5), BEAR_PIN_AT_ZONE]
    ev = only_trigger(run(strategies, "S06", bars(rows), ctx(virgin_cprs=(VZ,), other=SHORT_OTHER)))
    assert SESSION_NOT_ALLOWED in ev.reason_codes


def test_virgin_cpr_confirmation_tolerance(strategies):
    c = ctx(virgin_cprs=(VZ,), pdh=19900, other=SHORT_OTHER)
    near = (20046, 20084, 20040, 20044)  # high 0.08% under the zone
    assert only_trigger(run(strategies, "S06", bars([*RALLY[:3], near]), c)).status == Status.CONFIRMED
    far = (20034, 20070, 20028, 20032)  # 0.15% under
    assert not triggers(run(strategies, "S06", bars([*RALLY[:3], far]), c))


def test_virgin_cpr_failed_break_when_opening_inside(strategies):
    rows = [(20120, 20125, 20110, 20118), *[(20118, 20124, 20112, 20120)] * 4, (20105, 20110, 20080, 20085)]
    ev = only_trigger(run(strategies, "S06", bars(rows), ctx(virgin_cprs=(VZ,), other=SHORT_OTHER)))
    assert ev.candle_number == 6 and ev.direction == Direction.SHORT and "B_FAILED_BREAK" in ev.flags


def test_virgin_cpr_consumed_by_close_through(strategies):
    rows = [*RALLY, (20075, 20160, 20070, 20150), (20150, 20155, 20120, 20125), BEAR_PIN_AT_ZONE]
    assert not triggers(run(strategies, "S06", bars(rows), ctx(virgin_cprs=(VZ,), other=SHORT_OTHER)))


def test_virgin_cpr_two_zones_records_the_one_used(strategies):
    older = zone("virgin_cpr_2026-12-08", 20100, 20140, 20120, session=DAY - timedelta(days=7), age=5)
    newer = zone("virgin_cpr_2026-12-11", 20300, 20340, 20320, age=2)
    ev = only_trigger(run(strategies, "S06", bars([*RALLY, BEAR_PIN_AT_ZONE]),
                          ctx(virgin_cprs=(newer, older), other=SHORT_OTHER)))
    assert ev.details["zone_age_days"] == 5


def test_virgin_cpr_bullish_pin_from_above_with_pivot_stop(strategies):
    vz = zone("virgin_cpr_2026-12-10", 19700, 19740, 19720, age=2)
    c = ctx(virgin_cprs=(vz,), cpr_bottom=20200, cpr_top=20240, cpr_pivot=20220, pdh=20300, pdl=19650,
            pivots=pivots(daily={"pp": 20220, "r1": 20600, "s1": 19300}))
    rows = [(19900, 19905, 19850, 19855), (19855, 19860, 19800, 19805), (19800, 19802, 19600, 19801)]
    ev = only_trigger(run(strategies, "S06", bars(rows), c))
    assert ev.direction == Direction.LONG and ev.stop_basis == "VIRGIN_CPR_PIVOT" and ev.status == Status.CONFIRMED


def test_virgin_cpr_none_eligible(strategies):
    assert not triggers(run(strategies, "S06", bars([*RALLY, BEAR_PIN_AT_ZONE]), ctx(other=SHORT_OTHER)))


# ---- S10 Gap Down Rejection -----------------------------------------------------------------------------------

D2, D1 = PREV - timedelta(days=3), PREV  # two prior sessions (Fri, Mon)
BEFORE_GAP = session(D2, [(20050, 20060, 20000, 20020), *flat(20030, 5)])  # low 20000 = gap border
GAP_DAY = session(D1, [(19950, 19960, 19940, 19945), *flat(19930, 5)])  # opens 0.25% under 20000
FILL = [(19960, 19980, 19955, 19975), (19975, 20001, 19970, 19998)]
MARUBOZU = (19995, 20040, 19993, 20038)


def gdr_ctx(**kw):
    return ctx(prior_sessions=(BEFORE_GAP, GAP_DAY), pdh=19960, pdl=19900, **kw)


def test_gap_down_rejection_breakout_on_day_two(strategies):
    ev = only_trigger(run(strategies, "S10", bars([*FILL, MARUBOZU]), gdr_ctx()))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.LONG and ev.trigger_level == D(20000)


def test_gap_down_rejection_weak_breakout_uses_it_up(strategies):
    weak = (19998, 20030, 19990, 20005)
    evs = run(strategies, "S10", bars([*FILL, weak, *flat(19995, 2), MARUBOZU]), gdr_ctx())
    assert not triggers(evs) and BREAKOUT_CANDLE_TOO_WEAK in evs[2].reason_codes


def test_gap_down_rejection_window_and_minimum_gap(strategies):
    old = (session(PREV - timedelta(days=7), [(20050, 20060, 20000, 20020)]),
           session(PREV - timedelta(days=6), [(19950, 19960, 19940, 19945)]),
           session(PREV - timedelta(days=5), flat(19930, 3)), session(PREV - timedelta(days=4), flat(19930, 3)),
           session(PREV, flat(19930, 3)))
    assert not triggers(run(strategies, "S10", bars([*FILL, MARUBOZU]), ctx(prior_sessions=old)))
    tiny = session(D1, [(19985, 19990, 19975, 19980), *flat(19980, 3)])  # 0.075% gap
    assert not triggers(run(strategies, "S10", bars([*FILL, MARUBOZU]), ctx(prior_sessions=(BEFORE_GAP, tiny))))


def test_gap_down_rejection_same_day_and_session_cutoff(strategies):
    prior = (session(D1, [(20050, 20060, 20000, 20020), *flat(20030, 5)]),)
    same_day = [(19950, 19960, 19940, 19945), *flat(19960, k_at(11, 30) - 3), (19975, 20001, 19970, 19998), MARUBOZU]
    ev = only_trigger(run(strategies, "S10", bars(same_day), ctx(prior_sessions=prior)))
    assert ev.status == Status.CONFIRMED and ev.candle_number == k_at(11, 30)
    late = [(19950, 19960, 19940, 19945), *flat(19960, k_at(15, 5) - 3), (19975, 20001, 19970, 19998), MARUBOZU]
    late_ev = only_trigger(run(strategies, "S10", bars(late), ctx(prior_sessions=prior)))
    assert SESSION_NOT_ALLOWED in late_ev.reason_codes


def test_gap_down_rejection_base_flag_and_stop_too_wide(strategies):
    base = [*FILL, (19998, 20004, 19994, 19999), (19999, 20003, 19995, 19998), MARUBOZU]
    assert "BASE_PRESENT" in only_trigger(run(strategies, "S10", bars(base), gdr_ctx())).flags
    tall = (19870, 20012, 19868, 20010)
    assert STOP_TOO_WIDE in only_trigger(run(strategies, "S10", bars([FILL[0], tall]), gdr_ctx())).reason_codes


def test_gap_down_rejection_previous_day_cpr_too_close(strategies):
    from app.strategies.context import Zone
    c = gdr_ctx(previous_day_cpr=Zone("previous_day_cpr", D(20140), D(20100), D(20120)))
    ev = only_trigger(run(strategies, "S10", bars([*FILL, MARUBOZU]), c))
    # Rulebook 0.18 FIXED_R: a close level no longer blocks the trade; the target is always 2R.
    assert INSUFFICIENT_ROOM not in ev.reason_codes and ev.targets[0].name == "2R"


# ---- S13 CPRBO (CPR 19880-19920) ------------------------------------------------------------------------------

INTO_CPR = [(19960, 19965, 19940, 19945), (19945, 19948, 19915, 19918), (19918, 19920, 19905, 19910),
            (19910, 19915, 19898, 19900), (19900, 19905, 19890, 19895)]
BREAKDOWN = (19890, 19892, 19860, 19865)


def test_cprbo_breakdown_with_consolidation(strategies):
    ev = only_trigger(run(strategies, "S13", bars([*INTO_CPR, BREAKDOWN]), ctx(other=SHORT_OTHER)))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.SHORT
    assert "CONSOLIDATION" in ev.flags and ev.stop_basis == "CPR_TOP" and ev.targets[0].name == "2R"  # FIXED_R


def test_cprbo_without_consolidation(strategies):
    rows = [INTO_CPR[0], (19945, 19948, 19860, 19870)]
    ev = only_trigger(run(strategies, "S13", bars(rows), ctx(other=SHORT_OTHER)))
    assert ev.status == Status.CONFIRMED and "CONSOLIDATION" not in ev.flags


def test_cprbo_width_filter(strategies):
    for c in (ctx(cpr_class="NARROW", other=SHORT_OTHER), ctx(cpr_class="WIDE", cpr_very_wide=True, other=SHORT_OTHER)):
        ev = only_trigger(run(strategies, "S13", bars([*INTO_CPR, BREAKDOWN]), c))
        assert ev.status == Status.REJECTED and CPR_WIDTH_NOT_ALLOWED in ev.reason_codes


def test_cprbo_first_approach_only(strategies):
    rows = [*INTO_CPR[:3], (19910, 19950, 19908, 19945), (19945, 19948, 19910, 19912), BREAKDOWN]
    evs = run(strategies, "S13", bars(rows), ctx(other=SHORT_OTHER))
    assert not triggers(evs) and NOT_FIRST_APPROACH in evs[-1].reason_codes


def test_cprbo_open_inside_then_breakout_up(strategies):
    rows = [(19900, 19910, 19895, 19905), *[(19905, 19912, 19898, 19902)] * 4, (19905, 19950, 19903, 19945)]
    ev = only_trigger(run(strategies, "S13", bars(rows), ctx()))
    assert ev.direction == Direction.LONG and ev.candle_number == 6


def test_cprbo_close_beyond_too_small_keeps_approach_going(strategies):
    rows = [*INTO_CPR, (19890, 19892, 19876, 19878), BREAKDOWN]  # 0.01% under the CPR first
    assert only_trigger(run(strategies, "S13", bars(rows), ctx(other=SHORT_OTHER))).candle_number == 7


def test_cprbo_after_last_entry_time(strategies):
    rows = [*flat(19960, k_at(15, 5) - 2), (19960, 19962, 19915, 19918), BREAKDOWN]
    assert SESSION_NOT_ALLOWED in only_trigger(run(strategies, "S13", bars(rows),
                                                   ctx(other=SHORT_OTHER))).reason_codes


def test_cprbo_other_index_inside_its_cpr_blocks(strategies):
    inside = other_index(price=44050, open_=44000)
    ev = only_trigger(run(strategies, "S13", bars([*INTO_CPR, BREAKDOWN]), ctx(other=inside)))
    assert "OTHER_INDEX_INSIDE_CPR" in ev.reason_codes


def test_cprbo_dual_index_flag(strategies):
    other_rows = [(44200, 44205, 44160, 44170), (44170, 44175, 44090, 44095), (44095, 44100, 44060, 44070),
                  (44070, 44080, 44050, 44060), (44060, 44070, 44040, 44050), (44050, 44055, 43960, 43965)]
    from app.strategies.context import OtherIndex
    base = other_index()
    other = OtherIndex(base.context, tuple(bars(other_rows)))
    ev = only_trigger(run(strategies, "S13", bars([*INTO_CPR, BREAKDOWN]), ctx(other=other)))
    assert "DUAL_INDEX_CPRBO" in ev.flags


def test_cprbo_wide_cpr_uses_central_pivot_stop_and_pivots_do_not_block(strategies):
    c = ctx(cpr_bottom=19800, cpr_top=19940, cpr_pivot=19870, other=SHORT_OTHER)
    rows = [(19980, 19985, 19950, 19955), (19955, 19958, 19900, 19905), (19905, 19908, 19785, 19790)]
    assert only_trigger(run(strategies, "S13", bars(rows), c)).stop_basis == "CPR_PIVOT"
    s1_near = ctx(pivots=pivots(daily={**DEFAULT_DAILY, "s1": 19845}), other=SHORT_OTHER)
    ev = only_trigger(run(strategies, "S13", bars([*INTO_CPR, BREAKDOWN]), s1_near))
    assert ev.status == Status.CONFIRMED and ev.targets[0].name == "2R"


# ---- S11 M / S12 W --------------------------------------------------------------------------------------------

M_UP = [(20000, 20030, 19995, 20025), (20025, 20060, 20020, 20055), (20055, 20100, 20050, 20090),
        (20090, 20092, 20060, 20065), (20065, 20068, 20030, 20035), (20035, 20040, 20015, 20020),
        (20020, 20050, 20018, 20048), (20048, 20075, 20045, 20072)]
M_PIN = (20078, 20099, 20074, 20076)
M_CTX = dict(pdh=19800, pdl=19600, other=SHORT_OTHER)


def mirror(rows, pivot=40000):
    """W rows from M rows: reflect prices around `pivot` / 2."""
    return [(pivot - o, pivot - lo, pivot - h, pivot - c) for o, h, lo, c in rows]


def test_m_pattern_signal(strategies):
    ev = only_trigger(run(strategies, "S11", bars([*M_UP, M_PIN]), ctx(**M_CTX)))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.SHORT and ev.candle_number == 9
    assert ev.stop_basis == "HOD_OR_TRIGGER_HIGH" and ev.trigger_level == D(20100)


def test_m_pattern_needs_both_legs(strategies):
    shallow = [*M_UP[:3], (20090, 20092, 20070, 20075), (20075, 20080, 20062, 20070), *flat(20070, 3), M_PIN]
    assert not triggers(run(strategies, "S11", bars(shallow), ctx(**M_CTX)))
    low_leg1 = [(20000, 20030, 19995, 20025), (20025, 20060, 20020, 20055), (20055, 20058, 20000, 20005),
                *flat(20010, 5), (20040, 20059, 20036, 20038)]
    assert not triggers(run(strategies, "S11", bars(low_leg1), ctx(**M_CTX)))


def test_m_pattern_reset_by_close_above_and_wick_overshoot_allowed(strategies):
    reset = [*M_UP, (20072, 20150, 20070, 20145), M_PIN]
    assert not triggers(run(strategies, "S11", bars(reset), ctx(**M_CTX)))
    wick = (20090, 20114, 20086, 20088)
    assert only_trigger(run(strategies, "S11", bars([*M_UP, wick]), ctx(**M_CTX))).status == Status.CONFIRMED


def test_m_pattern_spacing_session_and_stop(strategies):
    early = [*M_UP[:6], M_PIN]  # retest 4 candles after the high
    assert not triggers(run(strategies, "S11", bars(early), ctx(**M_CTX)))
    late = [*M_UP, *flat(20070, k_at(15, 10) - 9), M_PIN]
    assert SESSION_NOT_ALLOWED in only_trigger(run(strategies, "S11", bars(late), ctx(**M_CTX))).reason_codes
    big = (20098, 20100, 19955, 19958)
    assert STOP_TOO_WIDE in only_trigger(run(strategies, "S11", bars([*M_UP, big]), ctx(**M_CTX))).reason_codes


def test_m_pattern_room(strategies):
    ev = only_trigger(run(strategies, "S11", bars([*M_UP, M_PIN]), ctx(pdh=20040, pdl=19600, other=SHORT_OTHER)))
    assert INSUFFICIENT_ROOM not in ev.reason_codes and ev.targets[0].name == "2R"  # rulebook 0.18 FIXED_R


W_CTX = dict(pdh=20400, pdl=20200, cpr_bottom=20500, cpr_top=20540, cpr_pivot=20520,
             pivots=pivots(daily={"pp": 20520, "r1": 21000, "s1": 19000}))


def test_w_pattern_signal_and_leg2_may_exceed_the_high(strategies):
    ev = only_trigger(run(strategies, "S12", bars(mirror([*M_UP, M_PIN])), ctx(**W_CTX)))
    assert ev.status == Status.CONFIRMED and ev.direction == Direction.LONG and ev.stop_basis == "LOD_OR_TRIGGER_LOW"
    over = mirror([*M_UP[:5], (20035, 20040, 19990, 19995), (19995, 20050, 19990, 20048), (20048, 20075, 20045, 20072),
                   M_PIN])
    assert only_trigger(run(strategies, "S12", bars(over), ctx(**W_CTX))).direction == Direction.LONG


def test_w_pattern_s1_stop_extension(strategies):
    lod = D(40000) - D(20100)  # 19900
    near = ctx(**dict(W_CTX, pivots=pivots(daily={"pp": 20520, "r1": 21000, "s1": lod - 10})))
    assert only_trigger(run(strategies, "S12", bars(mirror([*M_UP, M_PIN])), near)).stop_basis == "S1_BELOW_LOD"
    far = ctx(**dict(W_CTX, pivots=pivots(daily={"pp": 20520, "r1": 21000, "s1": lod - 60})))
    assert only_trigger(run(strategies, "S12", bars(mirror([*M_UP, M_PIN])), far)).stop_basis == "LOD_OR_TRIGGER_LOW"
