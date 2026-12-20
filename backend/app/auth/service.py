"""Owner account and login checks. One owner per installation (spec: single-user V1)."""

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.db.models import AppUser, AuditLog

_DUMMY_HASH = None


class LoginLocked(Exception):
    def __init__(self, until: datetime):
        super().__init__(f"locked until {until.isoformat()}")
        self.until = until


def owner_exists(db: Session) -> bool:
    return (db.scalar(select(func.count()).select_from(AppUser)) or 0) > 0


def create_owner(db: Session, username: str, password: str, replace: bool = False) -> AppUser:
    existing = db.scalars(select(AppUser)).all()
    if existing and not replace:
        raise ValueError("an owner already exists; use --replace to reset it")
    for user in existing:
        db.delete(user)
    user = AppUser(username=username, password_hash=hash_password(password))
    db.add(user)
    db.add(AuditLog(actor="cli", action="OWNER_CREATED" if not existing else "OWNER_REPLACED", entity="app_users",
                    new_value={"username": username}))
    return user


def _dummy_verify(password: str) -> None:
    """Spend the same hashing time when the username is unknown, so timing does not reveal it."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("dummy-password-for-timing")
    verify_password(_DUMMY_HASH, password)


def authenticate(db: Session, username: str, password: str, now: datetime, max_failures: int,
                 lockout: timedelta) -> AppUser | None:
    user = db.scalars(select(AppUser).where(AppUser.username == username)).first()
    if user is None:
        _dummy_verify(password)
        return None
    if user.locked_until and user.locked_until > now:
        raise LoginLocked(user.locked_until)
    if not verify_password(user.password_hash, password):
        user.failed_attempts += 1
        if user.failed_attempts >= max_failures:
            user.locked_until = now + lockout
            user.failed_attempts = 0
            db.add(AuditLog(actor=username, action="LOGIN_LOCKED", entity="app_users",
                            details={"locked_until": user.locked_until.isoformat()}))
        return None
    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    return user
