"""Strategy builder routes: the owner's own strategies (C001, ...).

Saved strategies join the strategy list (`GET /api/v1/strategies`), can be enabled for paper trading in the same
way as S01-S15, and can be picked in backtests. Every edit is saved as a new version, and every version is a
strategy of its own (C002 = version 1, C002v2, ...): it can be enabled and backtested by itself. Every change is
audited.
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
from app.db.models import CustomStrategyVersion as Version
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
    split_id,
    stop_text,
)
from app.strategies.option_legs import OptionLegs, legs_summary, legs_trade_text
from app.strategies.registry import live_versions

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


def _validated(body: StrategyIn) -> tuple[Meta, Definition | PremiumBreakout | OptionLegs]:
    try:
        return Meta(name=body.name.strip(), description=body.description.strip()), parse_definition(body.definition)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            exc.errors(include_url=False, include_context=False)) from exc


def out(v: Version) -> dict:
    d = parse_definition(v.definition)
    if isinstance(d, OptionLegs):
        text = {"kind": d.kind, "summary": legs_summary(d), "stop": "per leg and overall, as set",
                "option_trade": legs_trade_text(d), "policy": None}
    elif isinstance(d, PremiumBreakout):
        text = {"kind": d.kind, "summary": premium_summary(d), "stop": f"{d.stop_multiplier.normalize():f}× entry fill",
                "option_trade": f"buy {'/'.join(d.sides)} on a premium breakout", "policy": policy_text(d.policy)}
    else:
        text = {"kind": d.kind, "summary": describe(d), "stop": stop_text(d.stop, d.direction),
                "option_trade": option_text(d.options, d.direction), "policy": None}
    return {"id": v.id, "base_id": v.strategy_id, "version": v.version, "name": v.name,
            "description": v.description, "direction": v.direction, "definition": v.definition,
            "archived": v.archived, **text, "created_by": v.created_by,
            "created_at": v.created_at.isoformat() if v.created_at else None}


def _resolve(db: Session, sid: str) -> tuple[Row, Version]:
    """A version's id (C002, C002v3) -> its strategy row and version; 404 when either is deleted."""
    key = split_id(sid)
    r = db.get(Row, key[0]) if key else None
    v = db.get(Version, key) if key else None
    if r is None or r.archived or v is None or v.archived:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "strategy not found")
    return r, v


def _name_taken(db: Session, name: str, except_id: str | None = None) -> bool:
    """Names are unique between strategies; the versions of one strategy share or change their name freely."""
    q = select(Row.id).where(func.lower(Row.name) == name.lower(), Row.archived.is_(False))
    if except_id:
        q = q.where(Row.id != except_id)
    return db.scalars(q).first() is not None


@router.get("/catalog")
def building_blocks(_: str = Depends(current_owner)) -> dict:
    return catalog()


@router.get("")
def list_custom(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    return {"strategies": [out(v) for v in live_versions(db)]}


@router.get("/{sid}")
def get_custom(sid: str, db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    return out(_resolve(db, sid)[1])


@router.get("/{sid}/versions")
def versions(sid: str, db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    r, _v = _resolve(db, sid)
    rows = db.scalars(select(Version).where(Version.strategy_id == r.id, Version.archived.is_(False))
                      .order_by(Version.version)).all()
    return {"id": r.id, "latest_version": r.version, "versions": [out(v) for v in rows]}


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: StrategyIn, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    meta, d = _validated(body)
    if _name_taken(db, meta.name):
        raise HTTPException(status.HTTP_409_CONFLICT, "a strategy with this name already exists")
    ids = db.scalars(select(Row.id)).all()
    nxt = max((int(x[1:]) for x in ids), default=0) + 1
    if nxt > 999:
        raise HTTPException(status.HTTP_409_CONFLICT, "strategy id space exhausted")
    definition = d.model_dump(mode="json")
    r = Row(id=f"C{nxt:03d}", name=meta.name, description=meta.description, direction=d.direction, version=1,
            definition=definition, archived=False, created_by=owner, updated_at=now_utc())
    db.add(r)
    db.flush()
    v = Version(strategy_id=r.id, version=1, name=meta.name, description=meta.description, direction=d.direction,
                definition=definition, archived=False, created_by=owner, created_at=now_utc())
    db.add(v)
    db.flush()
    db.add(AuditLog(actor=owner, action="CUSTOM_STRATEGY_CREATED", entity="custom_strategies",
                    new_value=out(v), details={"id": v.id, "version": 1}))
    db.commit()
    return out(v)


@router.put("/{sid}")
def update(sid: str, body: StrategyIn, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    """Save an edit of version `sid` as the strategy's next version (a strategy of its own, switched off). The
    edited version stays as it was. An edit that changes nothing makes no version."""
    r, base = _resolve(db, sid)
    meta, d = _validated(body)
    definition = d.model_dump(mode="json")
    if (base.name, base.description, base.definition) == (meta.name, meta.description, definition):
        return out(base)
    if _name_taken(db, meta.name, except_id=r.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "a strategy with this name already exists")
    n = r.version + 1
    if n > 99999:
        raise HTTPException(status.HTTP_409_CONFLICT, "version numbers exhausted")
    v = Version(strategy_id=r.id, version=n, name=meta.name, description=meta.description, direction=d.direction,
                definition=definition, archived=False, created_by=owner, created_at=now_utc())
    r.name, r.description, r.direction = meta.name, meta.description, d.direction
    r.definition, r.version, r.updated_at = definition, n, now_utc()
    db.add(v)
    db.flush()
    db.add(AuditLog(actor=owner, action="CUSTOM_STRATEGY_UPDATED", entity="custom_strategies",
                    old_value=out(base), new_value=out(v),
                    details={"id": v.id, "version": n, "edited_from": base.id}))
    db.commit()
    return out(v)


@router.delete("/{sid}")
def archive(sid: str, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    """Delete one version (archived: its signals, trades and backtests keep their records) and switch it off.
    Deleting the last version deletes the strategy."""
    r, v = _resolve(db, sid)
    _, config = get_active(db)
    if v.id in config.strategies.enabled:
        update_section(db, "strategies", {"enabled": [x for x in config.strategies.enabled if x != v.id]}, owner)
    v.archived = True
    left = db.scalars(select(Version.version).where(Version.strategy_id == r.id, Version.archived.is_(False),
                                                    Version.version != v.version)).first()
    if left is None:
        r.archived = True
    r.updated_at = now_utc()
    db.add(AuditLog(actor=owner, action="CUSTOM_STRATEGY_ARCHIVED", entity="custom_strategies",
                    old_value=out(v), details={"id": v.id, "version": v.version, "strategy_archived": r.archived}))
    db.commit()
    return {"id": v.id, "archived": True, "strategy_archived": r.archived}


@router.post("/preview")
def preview(body: PreviewIn, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    """Run a draft definition over one stored day (nothing is saved) and return its triggers."""
    from app.strategies.service import build_context

    try:
        strat = build("C000", "Draft", 0, body.definition, load_shared(), body.date, owner)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            exc.errors(include_url=False, include_context=False)) from exc
    if isinstance(strat.d, PremiumBreakout | OptionLegs):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "option strategies are not previewed on index candles")
    candles, sctx, notes = build_context(db, body.underlying, body.date)
    if sctx is None or not candles:
        return {"candles": len(candles), "signals": [], "notes": notes + ([] if candles else ["NO_CANDLES"])}
    evs = [e for e in strat.scan(candles, sctx) if e.is_trigger]
    return {"candles": len(candles), "notes": notes,
            "signals": [{k: v for k, v in e.as_dict().items() if k not in ("details", "rule_version")} for e in evs]}
