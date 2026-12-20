"""Persist candles, coverage and raw archives for one provider response (spec §16.1)."""

import gzip
import json
import logging
import uuid
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.broker.interfaces import HistoryResult
from app.db.models import Candle, DataCoverage, SystemEvent
from app.market_data.coverage import PARTIAL, CoverageState, DayCoverage

log = logging.getLogger(__name__)


def archive_raw(raw_dir: Path, provider: str, instrument_id: uuid.UUID, timeframe: str, trading_date: date,
                payload: dict) -> Path:
    path = (raw_dir / provider.lower() / f"{trading_date:%Y}" / f"{trading_date:%m}" / trading_date.isoformat()
            / f"{instrument_id}_{timeframe}.json.gz")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(payload, default=str).encode()))
    return path


def existing_coverage(db: Session, provider: str, instrument_id: uuid.UUID, timeframe: str,
                      days: list[date]) -> dict[date, CoverageState]:
    rows = db.scalars(select(DataCoverage).where(
        DataCoverage.provider == provider, DataCoverage.instrument_id == instrument_id,
        DataCoverage.timeframe == timeframe, DataCoverage.trading_date.in_(days)))
    return {r.trading_date: CoverageState(r.status, r.retry_after) for r in rows}


def save_day(db: Session, result: HistoryResult, instrument_id: uuid.UUID, day: DayCoverage,
             raw_path: Path | None, request_ref: str, now: datetime) -> None:
    """Candles and the coverage row for one contract-day, in the caller's transaction."""
    if day.candles:
        db.execute(insert(Candle).values([
            {"instrument_id": instrument_id, "timeframe": result.timeframe, "ts": c.ts, "source": result.provider,
             "trading_date": day.trading_date, "open": c.open, "high": c.high, "low": c.low, "close": c.close,
             "volume": c.volume, "open_interest": c.open_interest, "is_final": True}
            for c in day.candles
        ]).on_conflict_do_nothing(index_elements=["instrument_id", "timeframe", "ts", "source"]))

    prev = db.scalars(select(DataCoverage).where(
        DataCoverage.provider == result.provider, DataCoverage.instrument_id == instrument_id,
        DataCoverage.timeframe == result.timeframe, DataCoverage.trading_date == day.trading_date)).first()

    if prev and prev.content_hash and day.content_hash and prev.content_hash != day.content_hash:
        db.add(SystemEvent(event_type="DATA_REVISED", severity="WARN",
                           message=f"{result.provider} returned different candles on re-fetch",
                           details={"instrument_id": str(instrument_id), "timeframe": result.timeframe,
                                    "trading_date": day.trading_date.isoformat()}))
    if day.status == PARTIAL:
        db.add(SystemEvent(event_type="DATA_GAP", severity="WARN",
                           message=f"{len(day.candles)} of {day.expected} candles",
                           details={"instrument_id": str(instrument_id), "provider": result.provider,
                                    "timeframe": result.timeframe, "trading_date": day.trading_date.isoformat(),
                                    "present": [c.ts.isoformat() for c in day.candles]}))

    values = dict(status=day.status, candle_count=len(day.candles), expected_candle_count=day.expected,
                  first_ts=day.candles[0].ts if day.candles else None,
                  last_ts=day.candles[-1].ts if day.candles else None, fetched_at=now, request_ref=request_ref,
                  raw_archive_path=str(raw_path) if raw_path else None, content_hash=day.content_hash,
                  retry_after=day.retry_after, error=day.error)
    if prev:
        for k, v in values.items():
            setattr(prev, k, v)
    else:
        db.add(DataCoverage(provider=result.provider, instrument_id=instrument_id, timeframe=result.timeframe,
                            trading_date=day.trading_date, **values))
