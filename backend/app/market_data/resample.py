"""Chart timeframes from stored candles (dashboard Live Chart).

Intraday buckets start at the 09:15 IST session open, as NSE charts do (15m: 09:15, 09:30, ...; 1h: 09:15, 10:15,
..., the last one shorter; 4h: 09:15 and 13:15). Daily bars are one per trading date. Only stored candles are
combined: a bucket with no candles is absent, never filled in.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.context.bars import Bar
from app.core.clock import IST, SESSION_OPEN, in_regular_session

# timeframe -> (stored timeframe it is built from, minutes per bucket; 0 = one bar per trading date)
TIMEFRAMES: dict[str, tuple[str, int]] = {
    "1m": ("1m", 1), "3m": ("1m", 3), "5m": ("5m", 5), "15m": ("5m", 15), "30m": ("5m", 30),
    "1h": ("5m", 60), "4h": ("5m", 240), "1D": ("5m", 0),
}


@dataclass(frozen=True)
class ChartBar:
    ts: datetime  # bucket start (UTC); for 1D the session open of that date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    trading_date: date


def bucket_start(ts: datetime, minutes: int) -> datetime:
    local = ts.astimezone(IST)
    session_open = datetime.combine(local.date(), SESSION_OPEN, tzinfo=IST)
    if minutes == 0:
        return session_open
    offset = int((local - session_open).total_seconds() // 60)
    return session_open + timedelta(minutes=offset - offset % minutes)


def resample(bars: list[Bar], timeframe: str) -> list[ChartBar]:
    _, minutes = TIMEFRAMES[timeframe]
    out: list[ChartBar] = []
    for b in sorted(bars, key=lambda x: x.ts):
        if not in_regular_session(b.ts):  # FYERS prints bars after 15:30; NSE charts end at the close
            continue
        start = bucket_start(b.ts, minutes)
        if out and out[-1].ts == start:
            last = out[-1]
            out[-1] = ChartBar(start, last.open, max(last.high, b.high), min(last.low, b.low), b.close,
                               last.trading_date)
        else:
            out.append(ChartBar(start, b.open, b.high, b.low, b.close, start.astimezone(IST).date()))
    return out


def daily_from_rows(rows: list[tuple]) -> list[ChartBar]:
    """Daily bars from per-(trading_date, source) aggregates; FYERS history preferred over live candles."""
    from app.market_data.candles_repo import REST_SOURCE

    best: dict[date, tuple] = {}
    for r in rows:  # (trading_date, source, open, high, low, close)
        if r[0] not in best or r[1] == REST_SOURCE:
            best[r[0]] = r
    return [ChartBar(datetime.combine(d, SESSION_OPEN, tzinfo=IST), r[2], r[3], r[4], r[5], d)
            for d, r in sorted(best.items())]
