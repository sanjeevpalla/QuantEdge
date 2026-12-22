"""Read canonical candles. Per session, REST history (FYERS) is preferred; live WebSocket candles (FYERS_WS) are
used only for sessions REST does not cover yet (normally today)."""

import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import Time, cast, func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from app.context.bars import Bar, session_bounds
from app.core.clock import SESSION_CLOSE, SESSION_OPEN
from app.db.models import Candle, DataCoverage, Instrument

REST_SOURCE = "FYERS"
LIVE_SOURCE = "FYERS_WS"
INDEX_KEYS = {"NIFTY": "NSE:NIFTY:INDEX", "BANKNIFTY": "NSE:BANKNIFTY:INDEX", "FINNIFTY": "NSE:FINNIFTY:INDEX",
              "MIDCPNIFTY": "NSE:MIDCPNIFTY:INDEX"}


def index_instrument(db: Session, underlying: str) -> Instrument | None:
    return db.scalars(select(Instrument).where(Instrument.contract_key == INDEX_KEYS[underlying])).first()


def load_bars(db: Session, instrument_id: uuid.UUID, start: date, end: date, timeframe: str = "5m") -> list[Bar]:
    """Session candles for trading dates start..end inclusive, one source per session."""
    lo, _ = session_bounds(start)
    _, hi = session_bounds(end)
    rows = db.scalars(select(Candle).where(
        Candle.instrument_id == instrument_id, Candle.timeframe == timeframe, Candle.ts >= lo, Candle.ts < hi,
        Candle.source.in_([REST_SOURCE, LIVE_SOURCE])).order_by(Candle.ts))
    by_day: dict[date, dict[str, list[Bar]]] = defaultdict(lambda: defaultdict(list))
    for c in rows:
        by_day[c.trading_date][c.source].append(Bar(c.ts, c.open, c.high, c.low, c.close))
    out: list[Bar] = []
    for d in sorted(by_day):
        sources = by_day[d]
        out += sources.get(REST_SOURCE) or sources.get(LIVE_SOURCE, [])
    return out


def in_session_clause():
    """SQL filter: 5m candles starting inside the regular session (FYERS also prints bars after 15:30)."""
    t = cast(func.timezone("Asia/Kolkata", Candle.ts), Time)
    return (t >= SESSION_OPEN) & (t < SESSION_CLOSE)


def daily_aggregates(db: Session, instrument_id: uuid.UUID, start: date, end: date) -> list[tuple]:
    """(trading_date, source, open, high, low, close) per session and source, from 5m candles inside 09:15-15:30
    IST, aggregated in the database (chart daily bars over years of history)."""
    local = func.timezone("Asia/Kolkata", Candle.ts)
    t = cast(local, Time)
    rows = db.execute(select(
        Candle.trading_date, Candle.source,
        func.array_agg(aggregate_order_by(Candle.open, Candle.ts))[1], func.max(Candle.high), func.min(Candle.low),
        func.array_agg(aggregate_order_by(Candle.close, Candle.ts.desc()))[1],
    ).where(
        Candle.instrument_id == instrument_id, Candle.timeframe == "5m", Candle.trading_date >= start,
        Candle.trading_date <= end, Candle.source.in_([REST_SOURCE, LIVE_SOURCE]),
        t >= SESSION_OPEN, t < SESSION_CLOSE,
    ).group_by(Candle.trading_date, Candle.source))
    return [tuple(r) for r in rows]


def bar_sources(db: Session, instrument_id: uuid.UUID, start: date, end: date) -> dict[str, str]:
    """trading_date -> source used, for data-quality reporting."""
    rows = db.execute(select(Candle.trading_date, Candle.source).where(
        Candle.instrument_id == instrument_id, Candle.trading_date >= start, Candle.trading_date <= end).distinct())
    seen: dict[date, set[str]] = defaultdict(set)
    for d, s in rows:
        seen[d].add(s)
    return {d.isoformat(): (REST_SOURCE if REST_SOURCE in s else LIVE_SOURCE) for d, s in sorted(seen.items())}


def coverage_status(db: Session, instrument_id: uuid.UUID, start: date, end: date,
                    provider: str = REST_SOURCE, timeframe: str = "5m") -> dict[str, str]:
    rows = db.scalars(select(DataCoverage).where(
        DataCoverage.instrument_id == instrument_id, DataCoverage.provider == provider,
        DataCoverage.timeframe == timeframe, DataCoverage.trading_date >= start, DataCoverage.trading_date <= end))
    return {r.trading_date.isoformat(): r.status for r in rows}


def lookback_start(as_of: date, sessions: int) -> date:
    """Calendar start far enough back to include `sessions` trading days (weekends and ~10% holidays)."""
    return as_of - timedelta(days=int(sessions * 1.6) + 10)


__all__ = ["datetime"]
