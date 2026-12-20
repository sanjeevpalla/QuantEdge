"""Opening gaps and their fill state (rulebook §2.6). Gap up: open above PDH; gap down: open below PDL."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.context.bars import Bar, DailyBar


@dataclass(frozen=True)
class Gap:
    session: date
    direction: str  # UP | DOWN
    border: Decimal  # PDH for a gap up, PDL for a gap down
    open: Decimal
    size_pts: Decimal
    size_pct: Decimal
    is_gap: bool  # size >= gap.min_size_pct
    is_big: bool  # size >= gap.big_size_pct
    filled_at: str | None
    days_open: int  # trading days since the gap session, as of evaluation

    def as_dict(self) -> dict:
        return {"session": self.session.isoformat(), "direction": self.direction, "border": str(self.border),
                "open": str(self.open), "size_pts": str(self.size_pts), "size_pct": str(self.size_pct),
                "is_gap": self.is_gap, "is_big": self.is_big, "filled_at": self.filled_at,
                "days_open": self.days_open}


def opening_gap(prev: DailyBar, today_open: Decimal, session: date, min_pct: Decimal, big_pct: Decimal) -> Gap | None:
    if today_open > prev.high:
        direction, border, size = "UP", prev.high, today_open - prev.high
    elif today_open < prev.low:
        direction, border, size = "DOWN", prev.low, prev.low - today_open
    else:
        return None
    pct = (size / border * 100).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return Gap(session, direction, border, today_open, size, pct, pct >= min_pct, pct >= big_pct, None, 0)


def fill_time(gap: Gap, bars_after_open: list[Bar]) -> str | None:
    """First bar (from the gap session's first bar onward) that trades back to the border."""
    for b in bars_after_open:
        if (gap.direction == "UP" and b.low <= gap.border) or (gap.direction == "DOWN" and b.high >= gap.border):
            return b.ts.isoformat()
    return None
