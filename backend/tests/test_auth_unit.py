import fakeredis
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import current_owner, get_redis
from app.auth.passwords import hash_password, verify_password
from app.auth.sessions import CSRF_HEADER, SESSION_COOKIE, create_session, delete_session, get_session


def test_password_hash_roundtrip_and_minimum_length():
    h = hash_password("correct horse battery")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "correct horse battery")
    assert not verify_password(h, "wrong password!!")
    assert not verify_password("not-a-hash", "x")
    with pytest.raises(ValueError):
        hash_password("short")


def test_session_lifecycle():
    r = fakeredis.FakeRedis(decode_responses=True)
    s = create_session(r, "owner", 60)
    assert get_session(r, s.session_id).username == "owner"
    assert get_session(r, "bogus") is None and get_session(r, None) is None
    delete_session(r, s.session_id)
    assert get_session(r, s.session_id) is None


@pytest.fixture
def client_and_session():
    r = fakeredis.FakeRedis(decode_responses=True)
    app = FastAPI()

    @app.get("/x")
    def read(owner: str = Depends(current_owner)):
        return {"owner": owner}

    @app.post("/x")
    def write(owner: str = Depends(current_owner)):
        return {"owner": owner}

    app.dependency_overrides[get_redis] = lambda: r
    return TestClient(app), create_session(r, "owner", 60)


def test_requires_session(client_and_session):
    client, _ = client_and_session
    assert client.get("/x").status_code == 401


def test_get_needs_no_csrf_but_post_does(client_and_session):
    client, s = client_and_session
    client.cookies.set(SESSION_COOKIE, s.session_id)
    assert client.get("/x").json() == {"owner": "owner"}
    assert client.post("/x").status_code == 403
    assert client.post("/x", headers={CSRF_HEADER: "wrong"}).status_code == 403
    assert client.post("/x", headers={CSRF_HEADER: s.csrf_token}).status_code == 200
