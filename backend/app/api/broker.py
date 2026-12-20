"""FYERS login over the local callback (spec §7.1, §20.1). Secrets never reach the browser."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from redis import Redis

from app.broker.fyers.auth import active_token, exchange_auth_code, login_url, new_state, store_token
from app.core.config import get_settings
from app.db.session import session_scope

router = APIRouter(prefix="/api/v1/broker/fyers", tags=["broker"])
STATE_TTL_SECONDS = 600


def _redis() -> Redis:
    return Redis.from_url(get_settings().redis_url)


@router.get("/login")
def login() -> RedirectResponse:
    state = new_state()
    _redis().setex(f"fyers:oauth_state:{state}", STATE_TTL_SECONDS, "1")
    return RedirectResponse(login_url(get_settings(), state))


@router.get("/callback", response_class=HTMLResponse)
def callback(auth_code: str | None = None, state: str | None = None, s: str | None = None) -> str:
    if not auth_code or not state:
        raise HTTPException(400, "missing auth_code or state")
    if not _redis().delete(f"fyers:oauth_state:{state}"):
        raise HTTPException(400, "unknown or expired login state; start again from /api/v1/broker/fyers/login")
    token = exchange_auth_code(get_settings(), auth_code)
    with session_scope() as db:
        row = store_token(db, token)
    return f"<p>FYERS login complete. Token valid until {row.expires_at:%Y-%m-%d %H:%M} UTC.</p>"


@router.get("/status")
def status() -> dict:
    with session_scope() as db:
        return {"provider": "FYERS", "authenticated": active_token(db) is not None}
