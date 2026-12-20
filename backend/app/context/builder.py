"""Assemble the market context for one underlying and trading day (spec §4.2, §8.3; rulebook §2).

Pre-market part: computed from completed prior sessions only. Intraday part: added when today's final candles are
passed in. All inputs are 5-minute session candles; nothing is fetched here.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.context.bars import Bar, DailyBar, group_by_session, to_monthly, to_weekly
from app.context.cross_index import Level
from app.context.gaps import fill_time, opening_gap
from app.context.levels import classify_width, cpr, pivots
from app.context.swings import fractal_swings
from app.context.virgin import find_virgin_cprs

CONTEXT_VERSION = "1.1.0"  # 1.1.0: first_candle_range_median, previous_day_cpr
VIRGIN_SCAN_SESSIONS = 15  # the book does not consider virgin CPRs at 15+ days


@dataclass(frozen=True)
class ContextParams:
    cpr_class_lookback_days: int = 60
    cpr_narrow_below_percentile: float = 30
    cpr_wide_above_percentile: float = 70
    cpr_very_wide_above_percentile: float = 90
    virgin_max_wick_entries: int = 2
    virgin_max_age_days: int = 6
    gap_min_size_pct: Decimal = Decimal("0.15")
    gap_big_size_pct: Decimal = Decimal("0.50")
    gap_max_days_open: int = 3
    swing_daily_bars: int = 2
    swing_intraday_bars: int = 3
    near_level_tolerance_pct: Decimal = Decimal("0.10")
    daily_swings_reported: int = 6
    first_candle_median_sessions: int = 20


def _s(x: Decimal | None) -> str | None:
    return None if x is None else str(x)


def _daily(d: date, bars: list[Bar]) -> DailyBar:
    return DailyBar(d, bars[0].open, max(b.high for b in bars), min(b.low for b in bars), bars[-1].close)


def _median(xs: list[Decimal]) -> Decimal:
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def _bar(b: Bar) -> dict:
    return {"ts": b.ts.isoformat(), "open": str(b.open), "high": str(b.high), "low": str(b.low), "close": str(b.close)}


def build_context(underlying: str, as_of: date, bars: list[Bar], params: ContextParams,
                  today_bars: list[Bar] | None = None) -> dict:
    """`bars`: 5m candles of sessions before `as_of` (older first). `today_bars`: final 5m candles of `as_of`."""
    sessions = [(d, bs) for d, bs in group_by_session(bars).items() if d < as_of]
    daily = [_daily(d, bs) for d, bs in sessions]
    ctx: dict = {"context_version": CONTEXT_VERSION, "underlying": underlying, "trading_date": as_of.isoformat(),
                 "history_sessions": len(daily), "data_quality": []}
    if not daily:
        ctx["data_quality"].append("NO_PRIOR_SESSION")
        return ctx

    prev = daily[-1]
    ctx["previous_day"] = {"date": prev.trading_date.isoformat(), "open": str(prev.open), "high": str(prev.high),
                           "low": str(prev.low), "close": str(prev.close)}
    prev_first = sessions[-1][1][0]
    ctx["previous_day_first_candle"] = _bar(prev_first)
    ranges = sorted(bs[0].high - bs[0].low for _, bs in sessions[-params.first_candle_median_sessions:])
    ctx["first_candle_range_median"] = str(_median(ranges))
    ctx["first_candle_median_sessions"] = len(ranges)
    if len(daily) >= 2:
        ctx["previous_day_cpr"] = cpr(daily[-2]).as_dict()

    day_cpr = cpr(prev)
    widths = [cpr(daily[j - 1]).width_pct for j in range(1, len(daily))]
    wc = classify_width(day_cpr.width_pct, widths, params.cpr_class_lookback_days, params.cpr_narrow_below_percentile,
                        params.cpr_wide_above_percentile, params.cpr_very_wide_above_percentile)
    ctx["cpr"] = day_cpr.as_dict() | {"class": wc.label, "very_wide": wc.very_wide,
                                      "narrow_below_pct": _s(wc.narrow_below), "wide_above_pct": _s(wc.wide_above),
                                      "very_wide_above_pct": _s(wc.very_wide_above), "history_days": wc.history_days}
    if wc.label == "INSUFFICIENT_HISTORY":
        ctx["data_quality"].append("CPR_CLASS_INSUFFICIENT_HISTORY")
    ctx["pivots"] = {"daily": pivots(prev).as_dict()}

    week_start = as_of.toordinal() - as_of.weekday()
    weeks = [w for w in to_weekly(daily) if w.trading_date.toordinal() < week_start]
    if weeks:
        ctx["pivots"]["weekly"] = pivots(weeks[-1]).as_dict() | {"from_week": weeks[-1].trading_date.isoformat()}
    months = [m for m in to_monthly(daily) if m.trading_date < as_of.replace(day=1)]
    if months:
        ctx["pivots"]["monthly"] = pivots(months[-1]).as_dict() | {"from_month": months[-1].trading_date.isoformat()}

    # Virgin CPRs: each prior session's own CPR comes from the session before it.
    scan = [(sessions[j][0], sessions[j][1], cpr(daily[j - 1])) for j in range(1, len(daily))][-VIRGIN_SCAN_SESSIONS:]
    virgins = find_virgin_cprs(scan, as_of, params.virgin_max_wick_entries, params.virgin_max_age_days,
                               bars_until_as_of=today_bars)
    ctx["virgin_cprs"] = [v.as_dict() for v in virgins]

    ctx["gaps"] = _gaps(sessions, daily, as_of, params, today_bars)
    ctx["daily_swings"] = _daily_swings(daily, params)

    if today_bars:
        ctx["today"] = _today(today_bars, prev, params)
    ctx["major_levels"] = [{"name": lv.name, "price": str(lv.price)} for lv in major_levels(ctx)]
    return ctx


def _gaps(sessions: list[tuple[date, list[Bar]]], daily: list[DailyBar], as_of: date, params: ContextParams,
          today_bars: list[Bar] | None) -> dict:
    out: dict = {"today": None, "open_prior": []}
    n = len(daily)
    for j in range(max(1, n - params.gap_max_days_open), n):
        g = opening_gap(daily[j - 1], daily[j].open, daily[j].trading_date, params.gap_min_size_pct,
                        params.gap_big_size_pct)
        if g is None or not g.is_gap:
            continue
        later = [b for _, bs in sessions[j:] for b in bs] + (today_bars or [])
        filled = fill_time(g, later)
        days_open = n - j
        if filled is None and days_open <= params.gap_max_days_open:
            out["open_prior"].append(g.as_dict() | {"days_open": days_open})
    if today_bars:
        g = opening_gap(daily[-1], today_bars[0].open, as_of, params.gap_min_size_pct, params.gap_big_size_pct)
        if g is not None:
            out["today"] = g.as_dict() | {"filled_at": fill_time(g, today_bars)}
    return out


def _daily_swings(daily: list[DailyBar], params: ContextParams) -> list[dict]:
    swings = fractal_swings(daily, params.swing_daily_bars)
    recent = swings[-params.daily_swings_reported * 2:]
    return [{"date": daily[s.index].trading_date.isoformat(), "kind": s.kind, "price": str(s.price)} for s in recent]


def _today(bars: list[Bar], prev: DailyBar, params: ContextParams) -> dict:
    first = bars[0]
    swings = fractal_swings(bars, params.swing_intraday_bars)
    return {
        "open": str(first.open), "high": str(max(b.high for b in bars)), "low": str(min(b.low for b in bars)),
        "last": str(bars[-1].close), "last_bar": bars[-1].ts.isoformat(), "candles": len(bars),
        "first_candle": _bar(first),
        "opened_outside_range": first.open > prev.high or first.open < prev.low,
        "intraday_swings": [{"ts": bars[s.index].ts.isoformat(), "kind": s.kind, "price": str(s.price)}
                            for s in swings],
    }


def major_levels(ctx: dict) -> list[Level]:
    """Rulebook §2.8 major-level set (manual supply/demand zones are added in a later phase)."""
    out: list[Level] = []
    c = ctx.get("cpr")
    if c:
        out += [Level("cpr_top", Decimal(c["top"])), Level("cpr_bottom", Decimal(c["bottom"])),
                Level("cpr_pivot", Decimal(c["pivot"]))]
    for period, p in ctx.get("pivots", {}).items():
        for k in ("pp", "r1", "r2", "r3", "s1", "s2", "s3"):
            if k in p:
                out.append(Level(f"{period}_{k}", Decimal(p[k])))
    if "previous_day" in ctx:
        out += [Level("pdh", Decimal(ctx["previous_day"]["high"])), Level("pdl", Decimal(ctx["previous_day"]["low"]))]
    for v in ctx.get("virgin_cprs", []):
        if v["eligible"]:
            out += [Level(f"virgin_cpr_{v['session']}_top", Decimal(v["top"])),
                    Level(f"virgin_cpr_{v['session']}_bottom", Decimal(v["bottom"]))]
    for g in ctx.get("gaps", {}).get("open_prior", []):
        out.append(Level(f"gap_{g['session']}_border", Decimal(g["border"])))
    return sorted(out, key=lambda lv: lv.price)
