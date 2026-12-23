"""Strategy builder routes: the owner's own strategies (C001, ...).

Saved strategies join the strategy list (`GET /api/v1/strategies`), can be enabled for paper trading in the same
way as S01-S15, and can be picked in backtests. Every change is audited and bumps the strategy's version.
"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db
from app.core.clock import now_utc
from app.db.models import AuditLog
from app.db.models import CustomStrategy as Row
from app.settings.service import get_active, update_section
from app.strategies.config import load_shared
from app.strategies.custom import (
    Definition,
    Meta,
    PremiumBreakout,
    build,
    catalog,
    describe,
    option_text,
    parse_definition,
    policy_text,
    premium_summary,
    stop_text,
)

router = APIRouter(prefix="/api/v1/custom-strategies", tags=["strategy-builder"])


class StrategyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: str = ""
    definition: dict


class PreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    definition: dict
    underlying: Literal["NIFTY", "BANKNIFTY"] = "NIFTY"
    date: date


def _validated(body: StrategyIn) -> tuple[Meta, Definition | PremiumBreakout]:
    try:
        return Meta(name=body.name.strip(), description=body.description.strip()), parse_definition(body.definition)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            exc.errors(include_url=False, include_context=False)) from exc


def out(r: Row) -> dict:
    d = parse_definition(r.definition)
    if isinstance(d, PremiumBreakout):
        text = {"kind": d.kind, "summary": premium_summary(d), "stop": f"{d.stop_multiplier.normalize():f}× entry fill",
                "option_trade": f"buy {'/'.join(d.sides)} on a premium breakout", "policy": policy_text(d.policy)}
    else:
        text = {"kind": d.kind, "summary": describe(d), "stop": stop_text(d.stop, d.direction),
                "option_trade": option_text(d.options, d.direction), "policy": None}
    return {"id": r.id, "name": r.name, "description": r.description, "direction": r.direction,
            "version": r.version, "definition": r.definition, "archived": r.archived, **text,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None}


def _get(db: Session, sid: str) -> Row:
    r = db.get(Row, sid)
    if r is None or r.archived:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "strategy not found")
    return r


def _name_taken(db: Session, name: str, except_id: str | None = None) -> bool:
    q = select(Row.id).where(func.lower(Row.name) == name.lower(), Row.archived.is_(False))
    if except_id:
        q = q.where(Row.id != except_id)
    return db.scalars(q).first() is not None


@router.get("/catalog")
def building_blocks(_: str = Depends(current_owner)) -> dict:
    return catalog()


@router.get("")
def list_custom(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    rows = db.scalars(select(Row).where(Row.archived.is_(False)).order_by(Row.id)).all()
    return {"strategies": [out(r) for r in rows]}


@router.get("/{sid}")
def get_custom(sid: str, db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    return out(_get(db, sid))


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: StrategyIn, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    meta, d = _validated(body)
    if _name_taken(db, meta.name):
        raise HTTPException(status.HTTP_409_CONFLICT, "a strategy with this name already exists")
    ids = db.scalars(select(Row.id)).all()
    nxt = max((int(x[1:]) for x in ids), default=0) + 1
    if nxt > 999:
        raise HTTPException(status.HTTP_409_CONFLICT, "strategy id space exhausted")
    r = Row(id=f"C{nxt:03d}", name=meta.name, description=meta.description, direction=d.direction, version=1,
            definition=d.model_dump(mode="json"), archived=False, created_by=owner, updated_at=now_utc())
    db.add(r)
    db.flush()
    db.add(AuditLog(actor=owner, action="CUSTOM_STRATEGY_CREATED", entity="custom_strategies",
                    new_value=out(r), details={"id": r.id}))
    db.commit()
    return out(r)


@router.put("/{sid}")
def update(sid: str, body: StrategyIn, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    r = _get(db, sid)
    meta, d = _validated(body)
    if _name_taken(db, meta.name, except_id=sid):
        raise HTTPException(status.HTTP_409_CONFLICT, "a strategy with this name already exists")
    old = out(r)
    r.name, r.description, r.direction = meta.name, meta.description, d.direction
    r.definition, r.version, r.updated_at = d.model_dump(mode="json"), r.version + 1, now_utc()
    db.flush()
    db.add(AuditLog(actor=owner, action="CUSTOM_STRATEGY_UPDATED", entity="custom_strategies",
                    old_value=old, new_value=out(r), details={"id": r.id}))
    db.commit()
    return out(r)


@router.delete("/{sid}")
def archive(sid: str, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    """Archive (signals and backtests that used it keep their records) and switch it off."""
    r = _get(db, sid)
    _, config = get_active(db)
    if sid in config.strategies.enabled:
        update_section(db, "strategies", {"enabled": [x for x in config.strategies.enabled if x != sid]}, owner)
    r.archived, r.updated_at = True, now_utc()
    db.add(AuditLog(actor=owner, action="CUSTOM_STRATEGY_ARCHIVED", entity="custom_strategies",
                    old_value=out(r), details={"id": r.id}))
    db.commit()
    return {"id": sid, "archived": True}


@router.post("/preview")
def preview(body: PreviewIn, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    """Run a draft definition over one stored day (nothing is saved) and return its triggers."""
    from app.strategies.service import build_context

    try:
        strat = build("C000", "Draft", 0, body.definition, load_shared(), body.date, owner)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            exc.errors(include_url=False, include_context=False)) from exc
    if isinstance(strat.d, PremiumBreakout):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "premium-breakout strategies are tested with a backtest, not a one-day index preview")
    candles, sctx, notes = build_context(db, body.underlying, body.date)
    if sctx is None or not candles:
        return {"candles": len(candles), "signals": [], "notes": notes + ([] if candles else ["NO_CANDLES"])}
    evs = [e for e in strat.scan(candles, sctx) if e.is_trigger]
    return {"candles": len(candles), "notes": notes,
            "signals": [{k: v for k, v in e.as_dict().items() if k not in ("details", "rule_version")} for e in evs]}
