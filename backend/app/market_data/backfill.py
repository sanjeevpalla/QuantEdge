"""Spot index history backfill (spec §19 Phase 2) and live-vs-history comparison."""

import logging
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.broker.fyers.auth import active_token
from app.broker.fyers.history import FyersHistoryClient, ProviderLimitReached
from app.broker.fyers.symbols import contract_key
from app.broker.interfaces import InstrumentSpec
from app.core.config import Settings
from app.db.models import Candle, SystemEvent
from app.market_data.candles_repo import INDEX_KEYS, LIVE_SOURCE, REST_SOURCE
from app.market_data.ingest import ingest_range
from app.market_data.instruments import get_or_create

log = logging.getLogger(__name__)
SPOT_SYMBOLS = {"NIFTY": "NSE:NIFTY50-INDEX", "BANKNIFTY": "NSE:NIFTYBANK-INDEX", "FINNIFTY": "NSE:FINNIFTY-INDEX",
                "MIDCPNIFTY": "NSE:MIDCPNIFTY-INDEX"}


def history_client(db: Session, settings: Settings) -> FyersHistoryClient | None:
    token = active_token(db)
    if not token:
        return None
    return FyersHistoryClient(settings.fyers_client_id, token, settings.data_dir / "logs" / "fyers")


def backfill_spot(db: Session, client: FyersHistoryClient, settings: Settings, start: date, end: date,
                  underlyings: list[str]) -> list[dict]:
    out = []
    for und in underlyings:
        spec = InstrumentSpec(contract_key("NSE", und, "INDEX"), "NSE", und, "INDEX", SPOT_SYMBOLS[und], None, 0,
                              Decimal("0.05"))
        inst = get_or_create(db, spec)
        assert inst.contract_key == INDEX_KEYS[und]
        try:
            r = ingest_range(db, client.get_history, REST_SOURCE, inst.id, SPOT_SYMBOLS[und], "5m", start, end,
                             settings.raw_archive_dir)
        except ProviderLimitReached as exc:
            db.commit()  # keep the days already saved; the rest are retried on the next run
            db.add(SystemEvent(event_type="PROVIDER_DAILY_LIMIT", severity="WARN", message=str(exc)[:500],
                               details={"underlying": und, "start": start.isoformat(), "end": end.isoformat()}))
            db.commit()
            out.append({"underlying": und, "stopped": str(exc)})
            break
        db.commit()
        counts: dict[str, int] = {}
        for st in r.statuses.values():
            counts[st] = counts.get(st, 0) + 1
        out.append({"underlying": und, "requests": r.requests_made, "already_stored": len(r.skipped_days),
                    "statuses": counts, "error": r.error})
    return out


def compare_live_with_history(db: Session, instrument_id, trading_date: date) -> dict:
    """Spec §8.2: live and historical bars should match. Log a system event when they do not."""
    rows = db.scalars(select(Candle).where(Candle.instrument_id == instrument_id, Candle.trading_date == trading_date,
                                           Candle.timeframe == "5m", Candle.source.in_([REST_SOURCE, LIVE_SOURCE])))
    by_ts: dict = {}
    for c in rows:
        by_ts.setdefault(c.ts, {})[c.source] = c
    both = [v for v in by_ts.values() if len(v) == 2]
    mismatches = []
    for v in both:
        rest, live = v[REST_SOURCE], v[LIVE_SOURCE]
        diffs = {f: (str(getattr(live, f)), str(getattr(rest, f))) for f in ("open", "high", "low", "close")
                 if getattr(live, f) != getattr(rest, f)}
        if diffs:
            mismatches.append({"ts": rest.ts.isoformat(), "live_vs_rest": diffs})
    live_only = sum(1 for v in by_ts.values() if list(v) == [LIVE_SOURCE])
    result = {"compared": len(both), "mismatched": len(mismatches), "live_only": live_only}
    if mismatches:
        db.add(SystemEvent(event_type="LIVE_HISTORY_MISMATCH", severity="WARN",
                           message=f"{len(mismatches)} of {len(both)} live candles differ from FYERS history",
                           details={"instrument_id": str(instrument_id), "trading_date": trading_date.isoformat(),
                                    "examples": mismatches[:10]}))
    return result
