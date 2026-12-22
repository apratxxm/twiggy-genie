import hashlib

import pytest
from sqlalchemy import select, update

from twiggy.db import utcnow
from twiggy.models import Token, User
from twiggy.services import accounts

PASSWORD = "correct horse battery"


def signup(client, email="a@example.com"):
    response = client.post("/api/signup", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    return response


def test_signup_sets_a_safe_cookie_and_stores_no_secrets(client, app):
    cookie = signup(client, " A@Example.com ").headers["set-cookie"].lower()
    for flag in ("httponly", "secure", "samesite=lax"):
        assert flag in cookie
    with app.state.sessions.begin() as db:
        user = db.scalars(select(User)).one()
        token = db.scalars(select(Token)).one()
    assert user.email == "a@example.com"
    assert user.password_hash.startswith("$argon2")
    assert token.token_hash != client.cookies["session"]
    assert len(token.token_hash) == 64


def test_login_and_logout(client):
    signup(client)
    old = client.cookies["session"]
    assert client.post("/api/logout").status_code == 204
    client.cookies.set("session", old)  # a stolen copy of the old cookie
    assert client.get("/api/profile").status_code == 401
    client.cookies.clear()
    assert client.post("/api/login", json={"email": "A@example.com", "password": PASSWORD}).status_code == 200
    assert client.get("/api/profile").json()["email"] == "a@example.com"


@pytest.mark.parametrize("email", ["a@example.com", "nobody@example.com"])
def test_bad_login_looks_the_same(client, email):
    signup(client)
    client.cookies.clear()
    response = client.post("/api/login", json={"email": email, "password": "wrong password"})
    assert response.status_code == 401
    assert response.json()["code"] == "BAD_LOGIN"
    assert "set-cookie" not in response.headers


def test_duplicate_email_and_weak_input(client):
    signup(client)
    again = client.post("/api/signup", json={"email": "a@example.com", "password": PASSWORD})
    assert again.status_code == 409
    short = client.post("/api/signup", json={"email": "b@example.com", "password": "hunter2"})
    assert short.status_code == 422
    assert "hunter2" not in short.text


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/api/profile"),
        ("patch", "/api/profile"),
        ("post", "/api/mcp-token"),
        ("delete", "/api/mcp-token"),
        ("get", "/api/search"),
        ("get", "/api/menu/R001"),
    ],
)
def test_routes_need_a_web_session(client, method, path):
    kwargs = {"json": {}} if method == "patch" else {}
    assert client.request(method, path, **kwargs).status_code == 401
    client.cookies.set("session", "made-up")
    assert client.request(method, path, **kwargs).status_code == 401


def test_only_web_tokens_work_as_a_cookie(client):
    body = {"diet": "veg", "allergens": [], "city": "Pune"}
    token = client.post("/api/eval/token", json=body).json()["token"]
    client.cookies.set("session", token)
    assert client.get("/api/profile").status_code == 401


def test_expired_session(client, app):
    signup(client)
    with app.state.sessions.begin() as db:
        db.execute(update(Token).values(expires_at=utcnow()))
    assert client.get("/api/profile").status_code == 401


def test_profile_update(client):
    signup(client)
    changes = {"diet": "veg", "allergens": ["peanut", "mustard"], "city": "bangalore", "budget": 500}
    profile = client.patch("/api/profile", json=changes).json()
    assert profile["city"] == "Bengaluru"
    assert profile["allergens"] == ["peanut"]
    assert profile["unknown_allergens"] == ["mustard"]

    client.patch("/api/profile", json={"lat": 12.9, "lng": 77.6, "address": "12 MG Road"})
    profile = client.patch("/api/profile", json={"budget": None}).json()
    # Fields that weren't sent stay as they were.
    assert (profile["budget"], profile["diet"], profile["lat"]) == (None, "veg", 12.9)
    profile = client.patch("/api/profile", json={"city": "Pune"}).json()
    assert profile["lat"] is None and profile["lng"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"diet": "keto"},
        {"diet": None},
        {"city": "Kolkata"},
        {"budget": -1},
        {"lat": 12.9},
        {"allergies": ["peanut"]},
        {"id": 2},
        {"password_hash": "x"},
    ],
)
def test_bad_profile_update_changes_nothing(client, changes):
    signup(client)
    before = client.get("/api/profile").json()
    assert client.patch("/api/profile", json=changes).status_code in (400, 422)
    assert client.get("/api/profile").json() == before


def test_one_users_session_never_reaches_another(client, app):
    signup(client)
    client.patch("/api/profile", json={"address": "Alice's flat", "city": "Pune"})
    alice_mcp = client.post("/api/mcp-token").json()["token"]
    client.cookies.clear()
    signup(client, "b@example.com")
    profile = client.get("/api/profile")
    assert profile.json()["email"] == "b@example.com"
    assert "Alice" not in profile.text
    # Bob revoking his token leaves Alice's alone.
    client.delete("/api/mcp-token")
    with app.state.sessions.begin() as db:
        live = db.scalars(select(Token).where(Token.kind == "mcp", Token.revoked_at.is_(None))).all()
    assert [t.token_hash for t in live] == [hashlib.sha256(alice_mcp.encode()).hexdigest()]


@pytest.mark.parametrize("email", ["a@example.com", "nobody@example.com"])
def test_login_is_refused_after_ten_failures(client, email):
    signup(client)
    signup(client, "b@example.com")
    client.cookies.clear()

    def attempt(address, password="wrong password"):
        return client.post("/api/login", json={"email": address, "password": password})

    for _ in range(3):  # right passwords don't count
        assert attempt("a@example.com", PASSWORD).status_code == 200
    assert [attempt(email).status_code for _ in range(10)] == [401] * 10
    refusal = attempt(email, PASSWORD)
    assert refusal.status_code == 429 and "set-cookie" not in refusal.headers
    assert refusal.json() == {"code": "RATE_LIMITED", "message": "Too many failed logins. Try again in 15 minutes."}
    assert attempt(email.upper()).status_code == 429
    assert attempt("b@example.com", PASSWORD).status_code == 200  # per email


def test_login_and_signup_limits_per_ip(client, monkeypatch):
    monkeypatch.setattr(accounts, "LOGIN_FAILURE_LIMIT_PER_IP", 3)
    monkeypatch.setattr(accounts, "SIGNUP_LIMIT_PER_IP", 1)
    now = utcnow()
    monkeypatch.setattr(accounts, "utcnow", lambda: now)

    def post(path, email):
        return client.post(path, json={"email": email, "password": PASSWORD}).status_code

    assert [post("/api/signup", f"s{n}@example.com") for n in range(2)] == [201, 429]
    assert [post("/api/login", "s0@example.com") for _ in range(5)] == [200] * 5  # right passwords don't count
    assert [post("/api/login", f"x{n}@example.com") for n in range(4)] == [401, 401, 401, 429]


def test_nul_characters_are_refused(client):
    """Postgres can't store them, so they would be a crash there."""
    bad = {"email": "a\x00b@example.com", "password": PASSWORD}
    assert client.post("/api/signup", json=bad).status_code == 422
    assert client.post("/api/signup", json={**bad, "email": "ab@example.com"}).status_code == 201
    assert client.patch("/api/profile", json={"address": "1 Test\x00Road"}).status_code == 422
    assert client.patch("/api/profile", json={"address": "Flat 2\n1 Test Road"}).status_code == 200
