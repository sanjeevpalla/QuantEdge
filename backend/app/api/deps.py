"""Shared request dependencies: DB session, Redis, the authenticated owner and CSRF checks."""

import hmac
from collections.abc import Iterator
from functools import lru_cache

from fastapi import Depends, HTTPException, Request, status
from redis import Redis
from sqlalchemy.orm import Session, sessionmaker

from app.auth.sessions import CSRF_HEADER, SESSION_COOKIE, SessionData, get_session
from app.core.config import get_settings
from app.db.session import get_engine

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@lru_cache
def _redis_client() -> Redis:
    return Redis.from_url(get_settings().redis_url, decode_responses=True)


def get_redis() -> Redis:
    return _redis_client()


def get_db() -> Iterator[Session]:
    db = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def current_session(request: Request, redis: Redis = Depends(get_redis)) -> SessionData:
    session = get_session(redis, request.cookies.get(SESSION_COOKIE))
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not authenticated")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent, session.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "missing or invalid CSRF token")
    return session


def current_owner(session: SessionData = Depends(current_session)) -> str:
    return session.username
