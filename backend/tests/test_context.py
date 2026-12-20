from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest

from app.context.bars import Bar, DailyBar, candle_number, floor_to_bar, to_daily, to_monthly, to_weekly
from app.context.builder import ContextParams, build_context
from app.context.cross_index import Level, cross_index_block, direction_state
from app.context.gaps import fill_time, opening_gap
from app.context.levels import CPR, classify_width, cpr, percentile, pivots
from app.context.swings import fractal_swings
from app.context.virgin import find_virgin_cprs, first_consumption, is_virgin
from app.core.clock import IST


def ist(d: date, hh: int, mm: int) -> datetime:
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=IST).astimezone(UTC)


def bar(d: date, n: int, o, h, low, c) -> Bar:
    """Candle n (1 = 09:15) of session d."""
    return Bar(ist(d, 9, 15) + timedelta(minutes=5 * (n - 1)), D(str(o)), D(str(h)), D(str(low)), D(str(c)))


def day(d, h, low, c, o=None):
    return DailyBar(d, D(str(o if o is not None else c)), D(str(h)), D(str(low)), D(str(c)))


# ---- pivots and CPR (rulebook 2.2, 2.3)

def test_floor_pivots():
    p = pivots(day(date(2026, 12, 18), 110, 90, 105))
    assert (p.pp, p.r1, p.s1, p.r2, p.s2, p.r3, p.s3) == (
        D("101.67"), D("113.33"), D("93.33"), D("121.67"), D("81.67"), D("133.33"), D("73.33"))


def test_cpr_top_bottom_when_bc_above_tc():
    normal = cpr(day(date(2026, 12, 18), 110, 90, 105))
    assert (normal.bc, normal.tc, normal.top, normal.bottom) == (D("100.00"), D("103.33"), D("103.33"), D("100.00"))
    inverted = cpr(day(date(2026, 12, 18), 110, 90, 95))
    assert inverted.bc > inverted.tc
    assert (inverted.top, inverted.bottom) == (inverted.bc, inverted.tc)
    assert inverted.width_pct == D("3.3898")  # (100 - 96.6667) / 98.3333, unrounded inputs


def test_percentile_matches_numpy_linear():
    vals = [D(i) for i in range(1, 11)]
    assert percentile(vals, 30) == D("3.7")
    assert percentile(vals, 70) == D("7.3")
    assert percentile([D(5)], 90) == D(5)


def test_width_classification():
    hist = [D(i) for i in range(1, 61)]  # 60 sessions
    assert classify_width(D("10"), hist, 60, 30, 70, 90).label == "NARROW"
    assert classify_width(D("30"), hist, 60, 30, 70, 90).label == "AVERAGE"
    wide = classify_width(D("55"), hist, 60, 30, 70, 90)
    assert wide.label == "WIDE" and wide.very_wide
    assert classify_width(D("30"), hist[:59], 60, 30, 70, 90).label == "INSUFFICIENT_HISTORY"


# ---- bars

def test_session_aggregation_and_numbering():
    d = date(2026, 12, 18)
    bars = [bar(d, 1, 100, 102, 99, 101), bar(d, 2, 101, 105, 100, 104), bar(d, 75, 104, 104, 98, 99),
            Bar(ist(d, 15, 30), D(1), D(999), D(1), D(1))]  # outside session: ignored
    (daily,) = to_daily(bars)
    assert (daily.open, daily.high, daily.low, daily.close) == (D(100), D(105), D(98), D(99))
    assert candle_number(ist(d, 9, 15)) == 1 and candle_number(ist(d, 15, 25)) == 75
    assert floor_to_bar(ist(d, 9, 22) + timedelta(seconds=30)) == ist(d, 9, 20)


def test_weekly_and_monthly_grouping():
    days = [day(date(2026, 11, 27), 10, 5, 7), day(date(2026, 11, 30), 12, 6, 8), day(date(2026, 12, 1), 15, 4, 9)]
    weeks = to_weekly(days)
    assert [w.trading_date for w in weeks] == [date(2026, 11, 23), date(2026, 11, 30)]
    assert (weeks[1].high, weeks[1].low, weeks[1].close) == (D(15), D(4), D(9))
    months = to_monthly(days)
    assert [(m.trading_date, m.high) for m in months] == [(date(2026, 11, 1), D(12)), (date(2026, 12, 1), D(15))]


# ---- virgin CPR (rulebook 2.4)

ZONE = CPR(pivot=D(100), bc=D(99), tc=D(101), top=D(101), bottom=D(99), width_pct=D(2))


def test_virgin_rules():
    d = date(2026, 12, 15)
    clean = [bar(d, 1, 105, 106, 104, 105), bar(d, 2, 105, 107, 103, 106)]
    assert is_virgin(clean, ZONE, 2) == (True, 0)
    two_wicks = clean + [bar(d, 3, 104, 105, 100.5, 104), bar(d, 4, 104, 105, 100, 103)]
    assert is_virgin(two_wicks, ZONE, 2) == (True, 2)
    three = two_wicks + [bar(d, 5, 103, 104, 100.8, 103)]
    assert is_virgin(three, ZONE, 2) == (False, 3)
    body_in = clean + [bar(d, 3, 102, 103, 100, 100.5)]
    assert is_virgin(body_in, ZONE, 2)[0] is False


def test_consumption_inside_or_through():
    d = date(2026, 12, 16)
    above = [bar(d, 1, 105, 106, 104, 105)]
    assert first_consumption(above, D(99), D(101), D(105)) is None
    inside = above + [bar(d, 2, 105, 105, 100, 100.5)]
    assert first_consumption(inside, D(99), D(101), D(105)) == inside[1]
    through = above + [bar(d, 2, 105, 105, 97, 98)]  # closes below the zone from above
    assert first_consumption(through, D(99), D(101), D(105)) == through[1]
    wick_only = above + [bar(d, 2, 105, 105, 100, 104)]  # wick in, close above: not consumed
    assert first_consumption(wick_only, D(99), D(101), D(105)) is None


def test_virgin_age_and_eligibility():
    s = [date(2026, 12, 1) + timedelta(days=i) for i in range(10)]
    sessions = [(s[0], [bar(s[0], 1, 105, 106, 104, 105)], ZONE)] + [
        (d, [bar(d, 1, 106, 107, 105, 106)], ZONE) for d in s[1:8]]
    found = {v.session: v for v in find_virgin_cprs(sessions, s[7], 2, 6)}
    assert found[s[0]].age_days == 7 and not found[s[0]].eligible  # older than 6 sessions
    assert found[s[1]].age_days == 6 and found[s[1]].eligible
    consumed = find_virgin_cprs(sessions, s[8], 2, 6, bars_until_as_of=[bar(s[8], 1, 106, 106, 100, 100.2)])
    assert all(not v.eligible and v.consumed_at for v in consumed)


# ---- gaps (rulebook 2.6)

def test_gap_up_size_and_fill():
    prev = day(date(2026, 12, 17), 1000, 980, 990)
    g = opening_gap(prev, D("1006"), date(2026, 12, 18), D("0.15"), D("0.50"))
    assert g.direction == "UP" and g.size_pts == D(6) and g.size_pct == D("0.6000") and g.is_gap and g.is_big
    small = opening_gap(prev, D("1001"), date(2026, 12, 18), D("0.15"), D("0.50"))
    assert small.size_pct == D("0.1000") and not small.is_gap
    assert opening_gap(prev, D("995"), date(2026, 12, 18), D("0.15"), D("0.50")) is None
    d = date(2026, 12, 18)
    assert fill_time(g, [bar(d, 1, 1006, 1008, 1003, 1004)]) is None
    assert fill_time(g, [bar(d, 1, 1006, 1008, 1003, 1004), bar(d, 2, 1004, 1005, 999, 1001)]) == \
        ist(d, 9, 20).isoformat()


# ---- swings and cross-index

def test_fractal_swings_no_lookahead():
    highs = [1, 2, 5, 2, 1, 3, 9]
    bs = [DailyBar(date(2026, 12, 1), D(0), D(h), D(h - 1), D(0)) for h in highs]
    swings = fractal_swings(bs, 2)
    assert [(s.index, s.kind) for s in swings if s.kind == "HIGH"] == [(2, "HIGH")]
    assert all(s.index < len(bs) - 2 for s in swings)  # last n bars never confirmed


@pytest.mark.parametrize(("price", "expected"), [(110, "BULLISH"), (90, "BEARISH"), (100, "NEUTRAL"), (106, "NEUTRAL")])
def test_direction_state(price, expected):
    assert direction_state(D(price), D(107) if price == 106 else D(100), D(102), D(98)) == expected


def test_cross_index_block_reasons():
    levels = [Level("pdh", D("1000.5"))]
    assert cross_index_block("BEARISH", D(990), D(980), D(970), [], "LONG", D("0.10")) == \
        "OTHER_INDEX_OPPOSITE_DIRECTION"
    assert cross_index_block("NEUTRAL", D(975), D(980), D(970), [], "LONG", D("0.10")) == "OTHER_INDEX_INSIDE_CPR"
    assert cross_index_block("BULLISH", D(1000), D(980), D(970), levels, "LONG", D("0.10")) == "OTHER_INDEX_AT_PDH"
    assert cross_index_block("NEUTRAL", D(1000), D(980), D(970), levels, "SHORT", D("0.10")) is None


# ---- builder

def _session(d: date, base: float, up: bool = True) -> list[Bar]:
    out, price = [], base
    for n in range(1, 76):
        nxt = price + (0.5 if up else -0.5)
        out.append(bar(d, n, price, max(price, nxt) + 0.2, min(price, nxt) - 0.2, nxt))
        price = nxt
    return out


def test_build_context_premarket_and_intraday():
    cal = [date(2026, 12, 7) + timedelta(days=i) for i in range(12)]
    days = [d for d in cal if d.weekday() < 5]
    bars = [b for i, d in enumerate(days[:-1]) for b in _session(d, 1000 + 10 * i)]
    today = days[-1]
    ctx = build_context("NIFTY", today, bars, ContextParams())
    assert ctx["previous_day"]["date"] == days[-2].isoformat()
    assert ctx["cpr"]["class"] == "INSUFFICIENT_HISTORY" and "CPR_CLASS_INSUFFICIENT_HISTORY" in ctx["data_quality"]
    assert "weekly" in ctx["pivots"] and ctx["pivots"]["weekly"]["from_week"] == "2026-12-07"
    assert "today" not in ctx and ctx["major_levels"]
    intraday = build_context("NIFTY", today, bars, ContextParams(), today_bars=_session(today, 2000)[:10])
    assert intraday["today"]["candles"] == 10 and intraday["today"]["opened_outside_range"] is True
    assert intraday["gaps"]["today"]["direction"] == "UP"
