"""FYERS OAuth login (auth code flow) and encrypted token storage.

Tokens expire daily at 06:30 IST (FYERS docs), so a new login is needed each trading day.
"""

import secrets
from datetime import datetime, time, timedelta

from fyers_apiv3 import fyersModel
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.clock import IST, now_utc
from app.core.config import Settings
from app.core.crypto import decrypt, encrypt
from app.db.models import BrokerSession

PROVIDER = "FYERS"
TOKEN_ROLLOVER = time(6, 30)


class FyersAuthError(RuntimeError):
    pass


def _session_model(settings: Settings, state: str | None = None) -> fyersModel.SessionModel:
    if not settings.fyers_client_id or not settings.fyers_secret_key.get_secret_value():
        raise FyersAuthError("FYERS_CLIENT_ID and FYERS_SECRET_KEY must be set in .env")
    return fyersModel.SessionModel(
        client_id=settings.fyers_client_id,
        secret_key=settings.fyers_secret_key.get_secret_value(),
        redirect_uri=settings.fyers_redirect_uri,
        response_type="code",
        grant_type="authorization_code",
        state=state,
    )


def new_state() -> str:
    return secrets.token_urlsafe(24)


def login_url(settings: Settings, state: str) -> str:
    return _session_model(settings, state).generate_authcode()


def next_expiry(now: datetime) -> datetime:
    local = now.astimezone(IST)
    rollover = datetime.combine(local.date(), TOKEN_ROLLOVER, tzinfo=IST)
    if local >= rollover:
        rollover += timedelta(days=1)
    return rollover


def exchange_auth_code(settings: Settings, auth_code: str) -> str:
    model = _session_model(settings)
    model.set_token(auth_code)
    resp = model.generate_token()
    if not isinstance(resp, dict) or resp.get("s") != "ok" or not resp.get("access_token"):
        message = resp.get("message") if isinstance(resp, dict) else str(resp)
        raise FyersAuthError(f"token exchange failed: {message}")
    return resp["access_token"]


def store_token(db: Session, access_token: str) -> BrokerSession:
    now = now_utc()
    db.execute(update(BrokerSession).where(BrokerSession.provider == PROVIDER,
                                           BrokerSession.status == "ACTIVE").values(status="REVOKED"))
    row = BrokerSession(provider=PROVIDER, access_token_enc=encrypt(access_token), status="ACTIVE",
                        issued_at=now, expires_at=next_expiry(now))
    db.add(row)
    return row


def active_token(db: Session) -> str | None:
    row = db.scalars(
        select(BrokerSession)
        .where(BrokerSession.provider == PROVIDER, BrokerSession.status == "ACTIVE")
        .order_by(BrokerSession.issued_at.desc())
    ).first()
    if row is None:
        return None
    if row.expires_at <= now_utc():
        row.status = "EXPIRED"
        return None
    return decrypt(row.access_token_enc)
