"""Versioned settings: every change writes a new version and an audit entry with old and new values."""

from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import AppSettings, AuditLog
from app.settings.schema import AppConfig


def get_active(db: Session) -> tuple[int, AppConfig]:
    row = db.scalars(select(AppSettings).where(AppSettings.is_active)).first()
    if row is None:
        config = AppConfig()
        row = AppSettings(version=1, config=config.model_dump(mode="json"), is_active=True, created_by="system")
        db.add(row)
        db.add(AuditLog(actor="system", action="SETTINGS_INITIALISED", entity="app_settings",
                        new_value=row.config, details={"version": 1}))
        db.flush()
        return 1, config
    return row.version, AppConfig.model_validate(row.config)


def update_section(db: Session, section: str, values: dict[str, Any], actor: str) -> tuple[int, AppConfig]:
    """Validate the whole config with the new section, then store it as the next version."""
    version, current = get_active(db)
    old_section = current.model_dump(mode="json")[section]
    merged = current.model_dump(mode="json")
    merged[section] = {**old_section, **values}
    new_config = AppConfig.model_validate(merged)  # raises pydantic.ValidationError
    new_section = new_config.model_dump(mode="json")[section]
    if new_section == old_section:
        return version, current

    next_version = (db.scalar(select(func.max(AppSettings.version))) or 0) + 1
    db.execute(update(AppSettings).where(AppSettings.is_active).values(is_active=False))
    db.flush()
    db.add(AppSettings(version=next_version, config=new_config.model_dump(mode="json"), is_active=True,
                       created_by=actor))
    changed = {k: {"old": old_section.get(k), "new": v} for k, v in new_section.items() if old_section.get(k) != v}
    db.add(AuditLog(actor=actor, action="SETTINGS_CHANGED", entity=f"app_settings.{section}",
                    old_value=old_section, new_value=new_section,
                    details={"from_version": version, "to_version": next_version, "changed": changed}))
    db.flush()
    return next_version, new_config
