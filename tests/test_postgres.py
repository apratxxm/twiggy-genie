"""What only Postgres can show: row locks, deadlocks and time zones. Set TEST_DATABASE_URL.

Use a database you can throw away; the tables and test users stay behind.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from twiggy.app import create_app
from twiggy.config import Settings
from twiggy.db import UTCDateTime
from twiggy.models import Token
from twiggy.seed import seed
from twiggy.services import accounts

from shop import at_once

ROUNDS = 25


@pytest.fixture
def app():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    app = create_app(Settings(database_url=url))
    seed(app.state.sessions)
    yield app
    app.state.sessions.kw["bind"].dispose()


def new_account(app):
    email, password = f"{uuid.uuid4().hex}@example.com", "long enough"
    with app.state.sessions.begin() as db:
        user_id = accounts.signup(db, email, password)
    return user_id, {"email": email, "password": password}


def browser(app):
    return TestClient(app, base_url="https://testserver")


def test_two_mcp_tokens_at_once_leave_one_live(app):
    user_id, credentials = new_account(app)
    clients = [browser(app), browser(app)]
    for client in clients:
        assert client.post("/api/login", json=credentials).status_code == 200
    for _ in range(ROUNDS):
        responses = at_once(*(lambda c=c: c.post("/api/mcp-token") for c in clients))
        assert [r.status_code for r in responses] == [201, 201]
        with app.state.sessions.begin() as db:
            live = db.scalar(
                select(func.count())
                .select_from(Token)
                .where(Token.user_id == user_id, Token.kind == "mcp", Token.revoked_at.is_(None))
            )
        assert live == 1


def test_simultaneous_logins_for_one_email_do_not_deadlock(app):
    _, credentials = new_account(app)
    clients = [browser(app) for _ in range(6)]  # under the limit of 10 attempts, so none is refused
    for _ in range(ROUNDS):
        responses = at_once(*(lambda c=c: c.post("/api/login", json=credentials) for c in clients))
        assert [r.status_code for r in responses] == [200] * len(clients)


def test_times_come_back_as_utc():
    """Postgres answers in the connection's time zone. This one needs no database."""
    ist = timezone(timedelta(hours=5, minutes=30))
    read = UTCDateTime().process_result_value(datetime(2030, 1, 1, 5, 30, tzinfo=ist), None)
    assert read.utcoffset() == timedelta(0) and read == datetime(2030, 1, 1, tzinfo=timezone.utc)
