from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from redis import Redis
from sqlalchemy.orm import Session

from app.api.deps import current_session, get_db, get_redis
from app.auth.service import LoginLocked, authenticate
from app.auth.sessions import CSRF_COOKIE, SESSION_COOKIE, SessionData, create_session, delete_session
from app.core.clock import now_utc
from app.core.config import get_settings
from app.db.models import AuditLog

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
IP_WINDOW_SECONDS = 900
IP_MAX_ATTEMPTS = 20


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)


class MeOut(BaseModel):
    username: str
    csrf_token: str


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/login", response_model=MeOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db),
          redis: Redis = Depends(get_redis)) -> MeOut:
    settings = get_settings()
    ip_key = f"login_attempts:{_client_ip(request)}"
    attempts = redis.incr(ip_key)
    if attempts == 1:
        redis.expire(ip_key, IP_WINDOW_SECONDS)
    if attempts > IP_MAX_ATTEMPTS:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too many login attempts; try again later")
    try:
        user = authenticate(db, body.username, body.password, now_utc(), settings.login_max_failures,
                            timedelta(minutes=settings.login_lockout_minutes))
    except LoginLocked as exc:
        db.commit()
        raise HTTPException(status.HTTP_423_LOCKED, f"account locked until {exc.until:%H:%M} UTC") from None
    if user is None:
        db.commit()  # keep the failed-attempt count
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid username or password")

    redis.delete(ip_key)
    ttl = settings.session_ttl_hours * 3600
    session = create_session(redis, user.username, ttl)
    response.set_cookie(SESSION_COOKIE, session.session_id, max_age=ttl, httponly=True,
                        secure=settings.cookie_secure, samesite="strict", path="/")
    response.set_cookie(CSRF_COOKIE, session.csrf_token, max_age=ttl, httponly=False,
                        secure=settings.cookie_secure, samesite="strict", path="/")
    db.add(AuditLog(actor=user.username, action="LOGIN", entity="app_users", details={"ip": _client_ip(request)}))
    return MeOut(username=user.username, csrf_token=session.csrf_token)


@router.post("/logout", status_code=204)
def logout(response: Response, session: SessionData = Depends(current_session),
           redis: Redis = Depends(get_redis)) -> Response:
    delete_session(redis, session.session_id)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=MeOut)
def me(session: SessionData = Depends(current_session)) -> MeOut:
    return MeOut(username=session.username, csrf_token=session.csrf_token)
