"""Synthetic fixtures for strategy tests (rulebook §6). Prices are NIFTY-like (~20000): 0.10% = 20 points,
0.60% = 120, the stop buffer (0.03%) = 6."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.context.bars import Bar
from app.core.clock import IST
from app.strategies.context import OtherIndex, Session, StrategyContext, Zone
from app.strategies.types import Status

DAY = date(2026, 12, 15)  # a Tuesday
PREV = date(2026, 12, 14)


def ts(k: int, d: date = DAY) -> datetime:
    """Start of candle k (1 = 09:15 IST) as UTC."""
    return (datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST) + timedelta(minutes=5 * (k - 1))).astimezone(UTC)


def k_at(hh: int, mm: int) -> int:
    """Candle number of the candle starting at hh:mm IST."""
    return (hh * 60 + mm - (9 * 60 + 15)) // 5 + 1


def D(x) -> Decimal:
    return Decimal(str(x))


def bars(rows: list[tuple], d: date = DAY, start: int = 1) -> list[Bar]:
    return [Bar(ts(start + i, d), D(o), D(h), D(lo), D(c)) for i, (o, h, lo, c) in enumerate(rows)]


def flat(price, n: int) -> list[tuple]:
    """n quiet doji candles at price (range 4, no body)."""
    p = D(price)
    return [(p, p + 2, p - 2, p)] * n


def pivots(**kw) -> dict[str, dict[str, Decimal]]:
    """pivots(daily={...}, weekly={...}) with Decimal values."""
    return {period: {k: D(v) for k, v in vals.items()} for period, vals in kw.items()}


DEFAULT_DAILY = {"pp": 19900, "r1": 20400, "r2": 20600, "r3": 20800, "s1": 19400, "s2": 19200, "s3": 19000}


def other_index(price=44500, open_=44600, cpr=(44000, 44100), n: int = 75, extra_pivots: dict | None = None,
                pdh=45500, pdl=43000, candles: list[Bar] | None = None) -> OtherIndex:
    """BANKNIFTY-like other index. Defaults: above its CPR but below its open -> NEUTRAL, no level nearby."""
    p, o = D(price), D(open_)
    oc = StrategyContext("BANKNIFTY", DAY, pdh=D(pdh), pdl=D(pdl), prev_close=D(44300), cpr_top=D(cpr[1]),
                         cpr_bottom=D(cpr[0]), cpr_pivot=(D(cpr[0]) + D(cpr[1])) / 2,
                         pivots=pivots(daily={"pp": 44050, "r1": 46000, "s1": 42000, **(extra_pivots or {})}))
    if candles is None:
        rows = [(o, o + 5, p - 5, p)] + [(p, p + 3, p - 3, p)] * (n - 1)
        candles = bars(rows)
    return OtherIndex(oc, tuple(candles))


def other_for_short(**kw) -> OtherIndex:
    """Below its CPR but above its open -> NEUTRAL for shorts that need the other index below its CPR."""
    return other_index(price=43900, open_=43800, **kw)


def ctx(**kw) -> StrategyContext:
    base = StrategyContext(
        underlying="NIFTY", trading_date=DAY, pdh=D(20000), pdl=D(19800), prev_close=D(19900),
        cpr_top=D(19920), cpr_bottom=D(19880), cpr_pivot=D(19900), cpr_class="AVERAGE",
        pivots=pivots(daily=DEFAULT_DAILY), first_candle_median_range=D(40), other=other_index())
    conv = {k: (D(v) if k in {"pdh", "pdl", "prev_close", "cpr_top", "cpr_bottom", "cpr_pivot",
                              "first_candle_median_range"} and v is not None else v) for k, v in kw.items()}
    return replace(base, **conv)


def zone(name, bottom, top, pivot=None, session=PREV, age=1) -> Zone:
    return Zone(name, D(top), D(bottom), D(pivot) if pivot is not None else (D(top) + D(bottom)) / 2, session, age)


def session(d: date, rows: list[tuple]) -> Session:
    return Session(d, tuple(bars(rows, d)))


def run(strategies, sid: str, candles: list[Bar], c: StrategyContext):
    return strategies[sid].scan(candles, c)


def triggers(evs):
    return [e for e in evs if e.status in (Status.CONFIRMED, Status.REJECTED)]


def only_trigger(evs):
    t = triggers(evs)
    assert len(t) == 1, f"expected one trigger, got {[(e.candle_number, e.status, e.reason_codes) for e in t]}"
    return t[0]
