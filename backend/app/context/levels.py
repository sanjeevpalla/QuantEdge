"""Floor pivots and CPR (rulebook §2.2, §2.3)."""

from dataclasses import asdict, dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.context.bars import DailyBar

Q = Decimal("0.01")


def _r(x: Decimal) -> Decimal:
    return x.quantize(Q, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Pivots:
    pp: Decimal
    r1: Decimal
    r2: Decimal
    r3: Decimal
    s1: Decimal
    s2: Decimal
    s3: Decimal

    def as_dict(self) -> dict[str, str]:
        return {k: str(v) for k, v in asdict(self).items()}


@dataclass(frozen=True)
class CPR:
    pivot: Decimal
    bc: Decimal
    tc: Decimal
    top: Decimal
    bottom: Decimal
    width_pct: Decimal

    def as_dict(self) -> dict[str, str]:
        return {k: str(v) for k, v in asdict(self).items()}


def pivots(prev: DailyBar) -> Pivots:
    h, low, c = prev.high, prev.low, prev.close
    pp = (h + low + c) / 3
    return Pivots(pp=_r(pp), r1=_r(2 * pp - low), r2=_r(pp + (h - low)), r3=_r(h + 2 * (pp - low)),
                  s1=_r(2 * pp - h), s2=_r(pp - (h - low)), s3=_r(low - 2 * (h - pp)))


def cpr(prev: DailyBar) -> CPR:
    h, low, c = prev.high, prev.low, prev.close
    pivot = (h + low + c) / 3
    bc = (h + low) / 2
    tc = (pivot - bc) + pivot
    top, bottom = max(tc, bc), min(tc, bc)
    width = (top - bottom) / pivot * 100
    return CPR(pivot=_r(pivot), bc=_r(bc), tc=_r(tc), top=_r(top), bottom=_r(bottom),
               width_pct=width.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def percentile(values: list[Decimal], pct: float) -> Decimal:
    """Linear-interpolation percentile (same as numpy's default 'linear' method)."""
    if not values:
        raise ValueError("no values")
    s = sorted(values)
    k = (len(s) - 1) * Decimal(str(pct)) / 100
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


@dataclass(frozen=True)
class WidthClass:
    label: str  # NARROW | AVERAGE | WIDE | INSUFFICIENT_HISTORY
    very_wide: bool
    narrow_below: Decimal | None
    wide_above: Decimal | None
    very_wide_above: Decimal | None
    history_days: int


def classify_width(width_pct: Decimal, history: list[Decimal], lookback: int, narrow_pct: float, wide_pct: float,
                   very_wide_pct: float) -> WidthClass:
    """Classify today's CPR width against the previous `lookback` sessions' widths."""
    hist = history[-lookback:]
    if len(hist) < lookback:
        return WidthClass("INSUFFICIENT_HISTORY", False, None, None, None, len(hist))
    n, w, vw = (percentile(hist, p) for p in (narrow_pct, wide_pct, very_wide_pct))
    label = "NARROW" if width_pct < n else "WIDE" if width_pct > w else "AVERAGE"
    return WidthClass(label, width_pct > vw, n, w, vw, len(hist))
