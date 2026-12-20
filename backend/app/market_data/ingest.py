"""Coverage-aware history download: fetch only missing days, store candles + coverage + raw archive."""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.broker.interfaces import HistoryResult
from app.core.clock import epoch_to_utc, ist_trading_date, now_utc
from app.market_data.coverage import contiguous_runs, days_to_fetch, split_by_day
from app.market_data.store import archive_raw, existing_coverage, save_day

log = logging.getLogger(__name__)

Fetcher = Callable[[str, str, date, date], HistoryResult]


@dataclass
class IngestReport:
    symbol: str
    timeframe: str
    requested_days: list[date]
    skipped_days: list[date] = field(default_factory=list)
    requests_made: int = 0
    statuses: dict[str, str] = field(default_factory=dict)  # trading_date -> status
    error: str | None = None


def weekdays(start: date, end: date) -> list[date]:
    """Candidate trading days. Exchange holidays come back EMPTY and are retried after a day."""
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _day_payload(raw: dict | None, day: date) -> dict:
    raw = dict(raw or {})
    candles = raw.get("candles") or []
    columns = raw.get("columns")
    ts_idx = columns.index("timestamp") if columns and "timestamp" in columns else 0
    raw["candles"] = [r for r in candles if ist_trading_date(epoch_to_utc(r[ts_idx])) == day]
    return raw


def ingest_range(db: Session, fetch: Fetcher, provider: str, instrument_id: uuid.UUID, symbol: str,
                 timeframe: str, start: date, end: date, raw_dir: Path, force: bool = False) -> IngestReport:
    days = weekdays(start, end)
    report = IngestReport(symbol, timeframe, days)
    now = now_utc()
    todo = days_to_fetch(days, existing_coverage(db, provider, instrument_id, timeframe, days), now, force)
    report.skipped_days = [d for d in days if d not in todo]
    if not todo:
        return report

    for run in contiguous_runs(todo, max_len=90):
        result = fetch(symbol, timeframe, run[0], run[-1])
        report.requests_made += 1
        if result.status == "error":
            report.error = result.error
        request_ref = f"{provider}:{symbol}:{timeframe}:{run[0]}:{run[-1]}:{now:%Y%m%dT%H%M%S}"
        for day in split_by_day(result, run, now):
            raw_path = archive_raw(raw_dir, provider, instrument_id, timeframe, day.trading_date,
                                   _day_payload(result.raw, day.trading_date)) if result.raw else None
            save_day(db, result, instrument_id, day, raw_path, request_ref, now)
            report.statuses[day.trading_date.isoformat()] = day.status
    return report
