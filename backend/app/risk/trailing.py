"""Pivot trailing stop (rulebook §2.9.1, v0.18.0; owner decision 2026-12-20). Pure.

When a final 5-minute candle closes beyond a pivot level that lies between the entry and that close, the spot
stop moves to the pivot just behind the crossed one (long: the next lower level; short: the next higher level).
The stop only ever tightens. Example, long with entry between P and R1: a close above R1 moves the stop to the
level below R1 (P or TC, whichever is higher), a close above R2 moves it to R1.

For a long option the new spot stop is turned into an option stop the same way as at entry (spec §10.4):
Black-Scholes at the spot stop with the entry volatility, time to expiry from now, less half the spread.
"""

from datetime import date, datetime
from decimal import Decimal

from app.options.pricing import bs_price, expiry_datetime, years_between
from app.options.setups import tick_down

CPR_KEYS = {"cpr_top", "cpr_bottom"}


def trail_levels(daily_pivots: dict[str, Decimal], cpr_top: Decimal | None, cpr_bottom: Decimal | None,
                 names: list[str]) -> list[Decimal]:
    """The configured levels for one day, sorted and de-duplicated."""
    out = {daily_pivots[n] for n in names if n not in CPR_KEYS and daily_pivots.get(n) is not None}
    if "cpr_top" in names and cpr_top is not None:
        out.add(cpr_top)
    if "cpr_bottom" in names and cpr_bottom is not None:
        out.add(cpr_bottom)
    return sorted(Decimal(x) for x in out)


def trail_stop(direction: str, entry: Decimal, stop: Decimal, close: Decimal, levels: list[Decimal]) -> Decimal:
    """The spot stop after one final candle close. Never loosens."""
    lv = sorted(set(levels))
    if direction == "LONG":
        crossed = [x for x in lv if entry < x < close]
        if not crossed:
            return stop
        k = lv.index(max(crossed))
        return max(stop, lv[k - 1]) if k > 0 else stop
    crossed = [x for x in lv if close < x < entry]
    if not crossed:
        return stop
    k = lv.index(min(crossed))
    return min(stop, lv[k + 1]) if k + 1 < len(lv) else stop


def option_stop(strike: Decimal, call: bool, expiry: date, iv: float, rate: float, spot_stop: Decimal,
                now: datetime, half_spread: Decimal, tick: Decimal) -> Decimal:
    """Option premium expected when the spot reaches `spot_stop` (bid side), as at entry."""
    t = years_between(now, expiry_datetime(expiry))
    theo = Decimal(str(bs_price(float(spot_stop), float(strike), t, iv, rate, call)))
    return max(tick_down(theo - half_spread, tick), tick).quantize(Decimal("0.01"))
