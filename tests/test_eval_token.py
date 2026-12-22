from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from twiggy.db import utcnow
from twiggy.models import User
from twiggy.services import accounts

BODY = {"diet": "veg", "allergens": ["peanut"], "city": "  BANGALORE "}


def users(app):
    with app.state.sessions.begin() as db:
        return db.scalars(select(User).order_by(User.id)).all()


def test_makes_a_new_user_each_time(client, app):
    first = client.post("/api/eval/token", json=BODY)
    second = client.post("/api/eval/token", json=BODY)
    assert first.status_code == second.status_code == 200
    assert first.json()["token"] != second.json()["token"]
    a, b = users(app)
    assert a.id != b.id
    assert (a.email, a.password_hash) == (None, None)
    assert (a.city, a.diet, a.allergens) == ("Bengaluru", "veg", ["peanut"])
    assert a.address == "City centre, Bengaluru"
    assert 12 < a.lat < 14 and 77 < a.lng < 78


def test_expires_after_60_days(client):
    expires = client.post("/api/eval/token", json=BODY).json()["expires_at"]
    left = datetime.fromisoformat(expires) - utcnow()
    assert timedelta(days=59) < left <= timedelta(days=60)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {**BODY, "diet": "carnivore"},
        {**BODY, "city": "Kolkata"},
        {**BODY, "allergens": "peanut"},
        {**BODY, "allergens": ["x" * 41]},
        {**BODY, "budget": -5},
        {**BODY, "allergies": ["egg"]},
    ],
)
def test_bad_input_creates_nobody(client, app, body):
    assert client.post("/api/eval/token", json=body).status_code in (400, 422)
    assert users(app) == []


def test_rate_limit_is_counted_per_ip_in_the_database(client, app, monkeypatch):
    now = utcnow().replace(second=30)
    monkeypatch.setattr(accounts, "utcnow", lambda: now)
    for _ in range(59):
        assert client.post("/api/eval/token", json=BODY).status_code == 200
    assert client.post("/api/eval/token", json={}).status_code == 422  # bad requests count too
    refused = client.post("/api/eval/token", json=BODY)
    assert refused.status_code == 429
    assert refused.json()["code"] == "RATE_LIMITED"
    with app.state.sessions.begin() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 59

    # A faked header doesn't get round it when there is no trusted proxy.
    faked = client.post("/api/eval/token", json=BODY, headers={"X-Forwarded-For": "1.2.3.4"})
    assert faked.status_code == 429
    later = now + timedelta(minutes=1)
    monkeypatch.setattr(accounts, "utcnow", lambda: later)
    assert client.post("/api/eval/token", json=BODY).status_code == 200


def test_behind_a_trusted_proxy_each_ip_has_its_own_count(client, app, monkeypatch):
    app.state.settings = replace(app.state.settings, trust_proxy=True)
    monkeypatch.setattr(accounts, "EVAL_LIMIT_PER_MINUTE", 1)
    now = utcnow()
    monkeypatch.setattr(accounts, "utcnow", lambda: now)

    def post(ip):
        return client.post("/api/eval/token", json=BODY, headers={"X-Forwarded-For": ip}).status_code

    assert [post("1.1.1.1"), post("1.1.1.1"), post("2.2.2.2")] == [200, 429, 200]


def test_contract_status_is_200_and_extra_fields_are_ignored(client):
    body = {"diet": "veg", "allergens": ["peanut"], "city": "Pune", "budget": 500, "name": "Test", "user_id": 1}
    response = client.post("/api/eval/token", json=body)
    assert response.status_code == 200
    assert response.json()["token"]


def test_harmless_variations_of_the_request_work(client, app):
    body = {"diet": " Veg", "allergens": None, "city": "Bengaluru, India", "budget": None}
    assert client.post("/api/eval/token", json=body).status_code == 200
    (user,) = users(app)
    assert (user.diet, user.allergens, user.city) == ("veg", [], "Bengaluru")
