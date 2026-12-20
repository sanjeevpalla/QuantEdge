"""Server-side dashboard sessions in Redis. The browser holds only a random session ID (HTTP-only cookie)."""

import json
import secrets
from dataclasses import dataclass

from redis import Redis

SESSION_COOKIE = "qe_session"
CSRF_COOKIE = "qe_csrf"
CSRF_HEADER = "X-CSRF-Token"
_PREFIX = "session:"


@dataclass(frozen=True)
class SessionData:
    session_id: str
    username: str
    csrf_token: str


def create_session(redis: Redis, username: str, ttl_seconds: int) -> SessionData:
    sid = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    redis.setex(_PREFIX + sid, ttl_seconds, json.dumps({"username": username, "csrf": csrf}))
    return SessionData(sid, username, csrf)


def get_session(redis: Redis, session_id: str | None) -> SessionData | None:
    if not session_id:
        return None
    raw = redis.get(_PREFIX + session_id)
    if raw is None:
        return None
    data = json.loads(raw)
    return SessionData(session_id, data["username"], data["csrf"])


def delete_session(redis: Redis, session_id: str) -> None:
    redis.delete(_PREFIX + session_id)


def delete_all_sessions(redis: Redis) -> None:
    for key in redis.scan_iter(_PREFIX + "*"):
        redis.delete(key)
