"""Strategy routes (spec §15): rulebook catalogue with feature-flag state, and stored signals."""

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db
from app.db.models import OptionSetupRow, RiskEvent, StrategySignal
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
    ids = [r.id for r in rows]
    picked = {s.signal_id: s for s in db.scalars(select(OptionSetupRow).where(
        OptionSetupRow.signal_id.in_(ids), OptionSetupRow.selected.is_(True)))} if ids else {}
    tried = set(db.scalars(select(OptionSetupRow.signal_id).where(OptionSetupRow.signal_id.in_(ids)))) if ids else set()
    return {"signals": [_signal_dict(r) | {"risk": ("ALLOWED" if r.id in picked else "REJECTED") if r.id in tried
                                            else None,
                                            "selected_structure": picked[r.id].structure if r.id in picked else None}
                        for r in rows]}


def _signal_dict(r: StrategySignal) -> dict:
    return {"id": str(r.id), "dedupe_key": r.dedupe_key, "trading_date": r.trading_date.isoformat(),
            "underlying": r.underlying, "strategy_id": r.strategy_id, "strategy_ids": r.strategy_ids,
            "status": r.status, "direction": r.direction, "candle_ts": r.candle_ts.isoformat(),
            "candle_number": r.candle_number, "entry": str(r.entry) if r.entry is not None else None,
            "stop": str(r.stop) if r.stop is not None else None, "targets": r.targets,
            "reason_codes": r.reason_codes, "flags": r.flags, "explanation": r.explanation, "mode": r.mode,
            "research": r.research, "rule_versions": r.rule_versions}


@router.get("/signals/{signal_id}")
def signal_detail(signal_id: uuid.UUID, db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    """Signal with its option setups and risk decisions (spec §15)."""
    r = db.get(StrategySignal, signal_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "signal not found")
    setups = db.scalars(select(OptionSetupRow).where(OptionSetupRow.signal_id == r.id)
                        .order_by(OptionSetupRow.created_at)).all()
    events = db.scalars(select(RiskEvent).where(RiskEvent.signal_id == r.id).order_by(RiskEvent.ts)).all()
    return {"signal": _signal_dict(r) | {"payload": r.payload},
            "option_setups": [{"id": str(s.id), "structure": s.structure, "mode": s.mode, "valid": s.valid,
                               "selected": s.selected, "reasons": s.reasons, **s.payload} for s in setups],
            "risk_events": [{"ts": e.ts.isoformat(), "option_setup_id": str(e.option_setup_id) if e.option_setup_id
                             else None, **e.details} for e in events]}
