"""The deploy config, and the public host worked out from Vercel's variables."""

import json
import tomllib
from pathlib import Path

import httpx
import pytest

from twiggy.config import Settings

ROOT = Path(__file__).parent.parent
VERCEL_NAMES = ("VERCEL_ENV", "VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL")


@pytest.fixture
def env(monkeypatch):
    for name in ("VERCEL", *VERCEL_NAMES, "PUBLIC_URL", "ALLOWED_HOSTS", "TRUST_PROXY", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)

    def set_(**values):
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        return Settings.from_env()

    return set_


DEPLOYED = {
    "VERCEL": "1",
    "VERCEL_URL": "genie-9x8y.vercel.app",
    "VERCEL_BRANCH_URL": "genie-git-ops.vercel.app",
    "VERCEL_PROJECT_PRODUCTION_URL": "genie.vercel.app",
}


def test_production_uses_the_production_domain(env):
    settings = env(**DEPLOYED, VERCEL_ENV="production")
    assert settings.public_url == "https://genie.vercel.app" and settings.trust_proxy
    for host in ("genie.vercel.app", "genie-9x8y.vercel.app", "genie-git-ops.vercel.app"):
        assert host in settings.mcp_hosts() and f"https://{host}" in settings.mcp_origins()


def test_a_preview_uses_its_own_url(env):
    assert env(**DEPLOYED, VERCEL_ENV="preview").public_url == "https://genie-9x8y.vercel.app"


def test_public_url_wins(env):
    settings = env(**DEPLOYED, VERCEL_ENV="production", PUBLIC_URL="https://food.example/", ALLOWED_HOSTS="a.example")
    assert settings.public_url == "https://food.example"
    assert {"food.example", "a.example", "genie.vercel.app"} <= set(settings.mcp_hosts())


def test_a_custom_domain_keeps_the_old_address_working(env):
    """Vercel then reports the custom domain as the production one, so the old name must be listed by hand."""
    custom = {**DEPLOYED, "VERCEL_ENV": "production", "VERCEL_PROJECT_PRODUCTION_URL": "food.example"}
    assert "genie.vercel.app" not in env(**custom).mcp_hosts()
    settings = env(**custom, ALLOWED_HOSTS="genie.vercel.app")
    assert settings.public_url == "https://food.example"
    assert {"food.example", "genie.vercel.app"} <= set(settings.mcp_hosts())


def test_off_vercel_those_variables_are_ignored(env):
    settings = env(VERCEL_URL="stray.example", VERCEL_PROJECT_PRODUCTION_URL="stray.example")
    assert settings.public_url == "http://localhost:8000" and settings.allowed_hosts == ()


class TestDeployedHost:
    @pytest.fixture
    def settings(self, settings, env):
        deployed = env(**DEPLOYED, VERCEL_ENV="production")
        return Settings(
            database_url=settings.database_url,
            public_url=deployed.public_url,
            allowed_hosts=deployed.allowed_hosts,
        )

    def test_mcp_answers_on_it_and_no_other(self, server, eval_token):
        token = eval_token()
        headers = {"authorization": f"Bearer {token}", "accept": "application/json, text/event-stream"}
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
        }

        def status(**extra):
            return httpx.post(f"{server}/mcp", json=body, headers={**headers, **extra}, timeout=5).status_code

        assert status(host="genie.vercel.app") == 200
        assert status(host="evil.example") == 421
        # What a request claims about itself doesn't widen the list.
        assert status(host="evil.example", **{"x-forwarded-host": "genie.vercel.app"}) == 421


def test_the_two_requirement_lists_match():
    """Vercel installs from pyproject.toml; CI and local setups from requirements.txt."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]
    lines = (ROOT / "requirements.txt").read_text(encoding="utf8").splitlines()
    assert project["dependencies"] == [line for line in lines if line and not line.startswith("#")]


def test_vercel_config_points_at_the_app():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf8"))
    entry = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["tool"]["vercel"]["entrypoint"]
    module = entry.split(":")[0].replace(".", "/") + ".py"
    assert (ROOT / module).is_file() and config["functions"][module]["maxDuration"] == 300
