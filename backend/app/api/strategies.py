"""Strategy routes (spec §15): rulebook catalogue with feature-flag state, and stored signals."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db
from app.settings.service import get_active
from app.strategies.config import load_shared, load_strategy_configs
from app.strategies.service import list_signals

router = APIRouter(prefix="/api/v1", tags=["strategies"])


@router.get("/strategies")
def strategies(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    _, config = get_active(db)
    enabled = set(config.strategies.enabled)
    return {
        "rulebook_version": load_shared().version,
        "strategies": [
            {"strategy_id": c.strategy_id, "name": c.name, "version": c.version, "status": c.status,
             "direction": c.direction, "source_pages": c.source_pages, "cross_index": c.cross_index,
             "allowed_sessions": c.allowed_sessions, "enabled": c.strategy_id in enabled,
             "emits_signals": c.strategy_id in enabled and c.status == "READY"}
            for c in load_strategy_configs().values()
        ],
    }


@router.get("/signals")
def signals(day: date | None = Query(None, alias="date"), underlying: Literal["NIFTY", "BANKNIFTY"] | None = None,
            include_research: bool = False, limit: int = Query(200, ge=1, le=1000),
            db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    rows = list_signals(db, day, underlying, include_research, limit)
    return {"signals": [
        {"id": str(r.id), "dedupe_key": r.dedupe_key, "trading_date": r.trading_date.isoformat(),
         "underlying": r.underlying, "strategy_id": r.strategy_id, "strategy_ids": r.strategy_ids,
         "status": r.status, "direction": r.direction, "candle_ts": r.candle_ts.isoformat(),
         "candle_number": r.candle_number, "entry": str(r.entry) if r.entry is not None else None,
         "stop": str(r.stop) if r.stop is not None else None, "targets": r.targets,
         "reason_codes": r.reason_codes, "flags": r.flags, "explanation": r.explanation, "mode": r.mode,
         "research": r.research, "rule_versions": r.rule_versions}
        for r in rows]}
