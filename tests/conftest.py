"""Shared fixtures: a throwaway database per test, a real server on a free port, and fake rules."""

import os
import shutil
import threading
import time

import anyio
import httpx
import httpx2
import pytest
import uvicorn
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from twiggy import ask_or_act, rules
from twiggy.app import create_app
from twiggy.config import Settings
from twiggy.db import make_sessions
from twiggy.seed import seed
from twiggy.services import accounts


@pytest.fixture(scope="session")
def seeded_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("seed") / "seeded.db"
    sessions = make_sessions(f"sqlite:///{path.as_posix()}")
    seed(sessions)
    sessions.kw["bind"].dispose()
    return path


@pytest.fixture(autouse=True)
def fast_passwords(monkeypatch):
    hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    monkeypatch.setattr(accounts, "hasher", hasher)
    monkeypatch.setattr(accounts, "DUMMY_HASH", hasher.hash("nobody"))


@pytest.fixture(autouse=True)
def fake_rules(monkeypatch):
    """FAKE rules, only for these tests. twiggy/rules.py is written by hand and tested on its own.

    No aliases, plurals or fish handling: just enough to see that the services call the rules.
    """

    def normalise_allergens(names):
        names = {n.strip().lower() for n in names if n.strip()}
        return rules.Allergens(frozenset(names & rules.TRACKED), frozenset(names - rules.TRACKED))

    def blocked_reason(dish, cuisine, diet, allergens):
        if allergens.known & set(dish["allergens"]):
            return "ALLERGEN_BLOCKED"
        allowed = {
            "veg": dish["veg_type"] == "veg",
            "jain": dish["veg_type"] == "veg" and dish["jain_friendly"],
            "eggetarian": dish["veg_type"] in ("veg", "egg"),
            "nonveg": True,
        }
        return None if allowed.get(diet) else "DIET_BLOCKED"

    monkeypatch.setattr(rules, "normalise_allergens", normalise_allergens)
    monkeypatch.setattr(rules, "blocked_reason", blocked_reason)

    def second_confirmation_reasons(total, budget, allergens):
        checks = {
            "ABOVE_2000": total > 2000,
            "ABOVE_BUDGET": budget is not None and total > budget,
            "UNVERIFIED_ALLERGEN": bool(allergens.unverified),
        }
        return [reason for reason, applies in checks.items() if applies]

    monkeypatch.setattr(rules, "second_confirmation_reasons", second_confirmation_reasons)


@pytest.fixture(autouse=True)
def fake_ask_or_act(monkeypatch):
    """FAKE ask-or-act, only for tests. twiggy/ask_or_act.py is written by hand and tested on its own."""
    monkeypatch.setattr(ask_or_act, "should_ask", lambda message, has_context: (
        not has_context and message.lower() in ("something nice", "make it two")
    ))
    monkeypatch.setattr(ask_or_act, "is_clear_yes", lambda message: (
        message.lower().strip(" .!") in ("yes", "yes please", "haan", "ok")
    ))


@pytest.fixture
def settings(seeded_db, tmp_path):
    path = tmp_path / "test.db"
    shutil.copy(seeded_db, path)
    return Settings(database_url=f"sqlite:///{path.as_posix()}", allowed_hosts=("twiggy.example",))


@pytest.fixture
def app(settings):
    app = create_app(settings)
    yield app
    app.state.sessions.kw["bind"].dispose()


@pytest.fixture
def client(app):
    # https, because the session cookie is Secure. No lifespan: these tests don't touch /mcp.
    return TestClient(app, base_url="https://testserver")


@pytest.fixture
def server(app):
    """The base URL of the app running under uvicorn."""
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", timeout_graceful_shutdown=2)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "server did not start"
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def eval_token(server):
    def make(diet="nonveg", allergens=(), city="Bengaluru"):
        body = {"diet": diet, "allergens": list(allergens), "city": city}
        response = httpx.post(f"{server}/api/eval/token", json=body, timeout=5)
        assert response.status_code == 200, response.text
        return response.json()["token"]

    return make


@pytest.fixture
def mcp_calls(server):
    """Run [(tool, arguments), ...] with the real MCP client and return the results."""

    def call(token, calls):
        async def run():
            headers = {"Authorization": f"Bearer {token}"}
            with anyio.fail_after(20):
                async with httpx2.AsyncClient(headers=headers, timeout=5) as http:
                    async with streamable_http_client(f"{server}/mcp", http_client=http) as streams:
                        async with ClientSession(streams[0], streams[1]) as session:
                            await session.initialize()
                            return [await session.call_tool(name, args) for name, args in calls]

        return anyio.run(run)

    return call


@pytest.fixture(params=["sqlite", "postgres"])
def concurrent_sessions(request):
    """For tests of simultaneous requests: SQLite always, Postgres when TEST_DATABASE_URL is set.

    Use a database you can throw away; the tables and test users stay behind.
    """
    if request.param == "sqlite":
        yield request.getfixturevalue("app").state.sessions
        return
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    sessions = make_sessions(url)
    seed(sessions)
    yield sessions
    sessions.kw["bind"].dispose()
