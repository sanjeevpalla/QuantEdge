"""Virgin CPR detection, consumption and age (rulebook §2.4).

A session's own CPR (computed from the session before it) is virgin when no candle body entered it and at most
`max_wick_entries` candle wicks did. It is consumed when a later 5m candle closes inside the zone, or closes on
the other side of it from the previous close (price traded through it, including across a gap).
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.context.bars import Bar
from app.context.levels import CPR


@dataclass(frozen=True)
class VirginCPR:
    session: date  # the session that did not enter its CPR
    top: Decimal
    bottom: Decimal
    pivot: Decimal
    wick_entries: int
    consumed_at: str | None  # ISO timestamp of the consuming candle
    age_days: int  # trading days since `session` as of the evaluation day
    eligible: bool

    def as_dict(self) -> dict:
        return {"session": self.session.isoformat(), "top": str(self.top), "bottom": str(self.bottom),
                "pivot": str(self.pivot), "wick_entries": self.wick_entries, "consumed_at": self.consumed_at,
                "age_days": self.age_days, "eligible": self.eligible}


def _overlaps(lo: Decimal, hi: Decimal, bottom: Decimal, top: Decimal) -> bool:
    return lo <= top and hi >= bottom


def is_virgin(session_bars: list[Bar], zone: CPR, max_wick_entries: int) -> tuple[bool, int]:
    wicks = 0
    for b in session_bars:
        if _overlaps(b.body_low, b.body_high, zone.bottom, zone.top):
            return False, wicks
        if _overlaps(b.low, b.high, zone.bottom, zone.top):
            wicks += 1
    return wicks <= max_wick_entries, wicks


def _side(price: Decimal, bottom: Decimal, top: Decimal) -> int:
    return 1 if price > top else -1 if price < bottom else 0


def first_consumption(later_bars: list[Bar], bottom: Decimal, top: Decimal, last_close: Decimal) -> Bar | None:
    """First later candle that closes inside the zone or on the other side of it from the previous close."""
    prev_side = _side(last_close, bottom, top)
    for b in later_bars:
        side = _side(b.close, bottom, top)
        if side == 0 or side != prev_side:
            return b
        prev_side = side
    return None


def find_virgin_cprs(sessions: list[tuple[date, list[Bar], CPR]], as_of: date, max_wick_entries: int,
                     max_age_days: int, bars_until_as_of: list[Bar] | None = None) -> list[VirginCPR]:
    """Virgin CPRs from `sessions` (oldest first, each with its own CPR), evaluated at the start of `as_of`.

    Consumption is checked on every candle after the virgin session up to (excluding) `as_of`, plus
    `bars_until_as_of` when evaluating intraday.
    """
    days = [d for d, _, _ in sessions]
    out: list[VirginCPR] = []
    for i, (d, bars, zone) in enumerate(sessions):
        if d >= as_of or not bars:
            continue
        virgin, wicks = is_virgin(bars, zone, max_wick_entries)
        if not virgin:
            continue
        later = [b for dd, bs, _ in sessions[i + 1:] if dd < as_of for b in bs]
        later += bars_until_as_of or []
        consumer = first_consumption(later, zone.bottom, zone.top, bars[-1].close)
        age = sum(1 for x in days if d < x < as_of) + 1
        out.append(VirginCPR(d, zone.top, zone.bottom, zone.pivot, wicks,
                             consumer.ts.isoformat() if consumer else None, age,
                             consumer is None and age <= max_age_days))
    return out
