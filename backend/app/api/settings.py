from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db
from app.db.models import AuditLog
from app.settings.schema import CONFIRM_REQUIRED, EDITABLE_SECTIONS
from app.settings.service import get_active, update_section

router = APIRouter(prefix="/api/v1", tags=["settings"])


class SettingsOut(BaseModel):
    version: int
    config: dict[str, Any]


class SectionUpdate(BaseModel):
    values: dict[str, Any]
    confirm: bool = False


def _out(version: int, config) -> SettingsOut:
    return SettingsOut(version=version, config=config.model_dump(mode="json"))


@router.get("/settings", response_model=SettingsOut)
def read_settings(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> SettingsOut:
    version, config = get_active(db)
    return _out(version, config)


def _refuse_unrunnable(db: Session, ids: list[str]) -> None:
    """Multi-leg option strategies are built but have no engine yet (spec §10.7): they cannot be switched on."""
    from app.strategies.custom import RUNNABLE_KINDS, kind_of
    from app.strategies.registry import live_versions

    kinds = {v.id: kind_of(v.definition) for v in live_versions(db)}
    blocked = sorted(x for x in ids if x in kinds and kinds[x] not in RUNNABLE_KINDS)
    if blocked:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"multi-leg option strategies cannot be paper traded yet: {blocked}")


@router.put("/settings/{section}", response_model=SettingsOut)
def write_section(section: str, body: SectionUpdate, db: Session = Depends(get_db),
                  owner: str = Depends(current_owner)) -> SettingsOut:
    if section not in EDITABLE_SECTIONS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown or read-only section: {section}")
    if section in CONFIRM_REQUIRED and not body.confirm:
        raise HTTPException(status.HTTP_428_PRECONDITION_REQUIRED, f"changing {section} requires confirm=true")
    if section == "strategies":
        _refuse_unrunnable(db, body.values.get("enabled") or [])
    try:
        version, config = update_section(db, section, body.values, owner)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]) from None
    return _out(version, config)


class AuditOut(BaseModel):
    ts: str
    actor: str
    action: str
    entity: str
    details: dict[str, Any] | None


@router.get("/audit", response_model=list[AuditOut])
def read_audit(limit: int = 100, db: Session = Depends(get_db), _: str = Depends(current_owner)) -> list[AuditOut]:
    rows = db.scalars(select(AuditLog).order_by(AuditLog.ts.desc()).limit(min(max(limit, 1), 500)))
    return [AuditOut(ts=r.ts.isoformat(), actor=r.actor, action=r.action, entity=r.entity, details=r.details)
            for r in rows]
