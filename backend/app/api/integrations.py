"""FYERS connection (spec §15: /integrations/fyers/*). Secrets never reach the browser."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from redis import Redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db, get_redis
from app.broker.fyers.auth import FyersAuthError, exchange_auth_code, login_url, new_state, store_token
from app.core.clock import now_utc
from app.core.config import get_settings
from app.db.models import AuditLog, BrokerSession

router = APIRouter(prefix="/api/v1/integrations/fyers", tags=["integrations"])
STATE_TTL_SECONDS = 600


class FyersStatus(BaseModel):
    configured: bool
    authenticated: bool
    expires_at: str | None
    redirect_uri: str


class ConnectOut(BaseModel):
    login_url: str


def fyers_status(db: Session) -> FyersStatus:
    settings = get_settings()
    row = db.scalars(select(BrokerSession).where(BrokerSession.provider == "FYERS", BrokerSession.status == "ACTIVE")
                     .order_by(BrokerSession.issued_at.desc())).first()
    valid = row is not None and row.expires_at > now_utc()
    return FyersStatus(configured=bool(settings.fyers_client_id and settings.fyers_secret_key.get_secret_value()),
                       authenticated=valid, expires_at=row.expires_at.isoformat() if valid else None,
                       redirect_uri=settings.fyers_redirect_uri)


@router.get("/status", response_model=FyersStatus)
def status(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> FyersStatus:
    return fyers_status(db)


@router.post("/connect", response_model=ConnectOut)
def connect(redis: Redis = Depends(get_redis), owner: str = Depends(current_owner)) -> ConnectOut:
    state = new_state()
    try:
        url = login_url(get_settings(), state)
    except FyersAuthError as exc:
        raise HTTPException(400, str(exc)) from None
    redis.setex(f"fyers:oauth_state:{state}", STATE_TTL_SECONDS, owner)
    return ConnectOut(login_url=url)


@router.get("/callback")
def callback(auth_code: str | None = None, state: str | None = None, db: Session = Depends(get_db),
             redis: Redis = Depends(get_redis)) -> RedirectResponse:
    """FYERS redirects here after login. Bound to a state value that only the logged-in owner can create."""
    dashboard = get_settings().dashboard_url.rstrip("/")
    if not auth_code or not state:
        return RedirectResponse(f"{dashboard}/settings?fyers=missing_code")
    owner = redis.getdel(f"fyers:oauth_state:{state}")
    if not owner:
        return RedirectResponse(f"{dashboard}/settings?fyers=expired_state")
    try:
        token = exchange_auth_code(get_settings(), auth_code)
    except FyersAuthError:
        db.add(AuditLog(actor=owner, action="FYERS_CONNECT_FAILED", entity="broker_sessions"))
        return RedirectResponse(f"{dashboard}/settings?fyers=exchange_failed")
    row = store_token(db, token)
    db.add(AuditLog(actor=owner, action="FYERS_CONNECTED", entity="broker_sessions",
                    details={"expires_at": row.expires_at.isoformat()}))
    return RedirectResponse(f"{dashboard}/settings?fyers=connected")
