"""Streams over a real server: the user leaving mid-turn, two requests at once, order events."""

import json
import time
from dataclasses import replace

import httpx
import pytest
from sqlalchemy import func, select

from twiggy.models import CartItem, Conversation, Message, Order, Token
from twiggy.services import carts, orders

from fake_model import Chat, app, db, limits, model, say, slow  # noqa: F401 (fixtures)
from shop import PLAIN


class Web:
    """A logged-in user over real HTTP."""

    def __init__(self, server, email="a@example.com"):
        self.server = server
        with httpx.Client(base_url=server, timeout=10) as http:
            made = http.post("/api/signup", json={"email": email, "password": "long enough"})
            # The cookie is Secure and this is http, so it is sent by hand.
            self.headers = {"Cookie": f"session={made.cookies['session']}"}
            http.patch("/api/profile", json={"city": "Bengaluru", "address": "1 Test Road"}, headers=self.headers)

    def post(self, body):
        return httpx.post(f"{self.server}/api/chat", json=body, headers=self.headers, timeout=20)

    def stream(self, body):
        return httpx.stream("POST", f"{self.server}/api/chat", json=body, headers=self.headers, timeout=10)


def read_events(text):
    blocks = [b.split("\n", 1) for b in text.split("\n\n") if b.startswith("event: ")]
    return [(name[7:], json.loads(data[6:])) for name, data in blocks]


def leave_after(web, body, wanted):
    """Send a message and hang up once an event of this type has arrived."""
    with web.stream(body) as response:
        for line in response.iter_lines():
            if line == f"event: {wanted}":
                return


def wait_for(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def over(db):
    wait_for(lambda: db(select(func.count()).select_from(Message).where(Message.role == "assistant")))
    assert db(select(Conversation.claim)) is None
    # The token is revoked just after the answer is saved.
    live = select(func.count()).select_from(Token).where(Token.kind == "genie", Token.revoked_at.is_(None))
    wait_for(lambda: db(live) == 0)


def test_leaving_during_a_slow_tool_keeps_its_result(server, model, db, monkeypatch):
    web = Web(server)
    real = carts.add

    def slow_add(*args, **kwargs):
        time.sleep(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(carts, "add", slow_add)
    model.then(say("", ("add_to_cart", {"dish_id": PLAIN}), ("view_cart", {})), say("Done."))
    leave_after(web, {"message": "lunch"}, "tool_start")
    over(db)

    assert db(select(func.count()).select_from(CartItem)) == 1
    tools = db(select(Message.data).where(Message.role == "assistant"))["tools"]
    assert [(t["name"], t["ok"]) for t in tools] == [("add_to_cart", True)]
    assert len(model.requests) == 1  # nothing new was started


def test_leaving_while_the_model_answers_stops_it(server, model, db):
    web = Web(server)
    model.then(slow(30, "Thinking"))
    started = time.monotonic()
    leave_after(web, {"message": "lunch"}, "text")
    over(db)
    assert db(select(Message.content).where(Message.role == "assistant")) == "Thinking"
    assert time.monotonic() - started < 10


def test_leaving_during_place_order_still_records_the_order(server, model, db, monkeypatch):
    from twiggy import confirm

    web = Web(server)
    model.then(say("", ("add_to_cart", {"dish_id": PLAIN})), say("", ("preview_order", {})))
    first = read_events(web.post({"message": "lunch"}).text)
    card = dict(first)["confirm"]
    real = confirm.place_order

    def slow_place(*args):
        time.sleep(1)
        return real(*args)

    monkeypatch.setattr(confirm, "place_order", slow_place)
    body = {"conversation_id": dict(first)["start"]["conversation_id"], "seen_turn": 1,
            "answer": {"confirmation_id": card["confirmation_id"], "yes": True}}  # fmt: skip
    leave_after(web, body, "tool_start")
    wait_for(lambda: db(select(func.count()).select_from(Message)) == 4)

    assert db(select(func.count()).select_from(Order)) == 1
    assert db(select(Conversation.pending)) is None and db(select(Conversation.claim)) is None
    assert db(select(Message.data).where(Message.role == "assistant").order_by(Message.id.desc()))["order"]


def test_two_turns_at_once_one_is_busy(server, model, db):
    web = Web(server)
    first = dict(read_events(web.post({"message": "hello"}).text))
    body = {"conversation_id": first["start"]["conversation_id"], "seen_turn": 1, "message": "lunch"}
    model.then(slow(1, "Thinking"))
    with web.stream(body) as running:
        lines = running.iter_lines()
        assert next(lines) == "event: start"
        refused = web.post(body)
        assert refused.status_code == 409 and refused.json()["code"] == "CONVERSATION_BUSY"
        assert "event: done" in list(lines)
    assert web.post({**body, "seen_turn": 2}).status_code == 200


@pytest.fixture
def quick_orders(settings, model):
    from twiggy.app import create_app

    genie = replace(settings.genie, order_events_poll_seconds=0.1)
    app = create_app(replace(settings, genie=genie, order_thresholds=(1, 1, 2, 2)))
    app.state.llm_transport = model.transport
    yield app
    app.state.sessions.kw["bind"].dispose()


def test_order_events(quick_orders):
    from fastapi.testclient import TestClient

    client = TestClient(quick_orders, base_url="https://testserver")
    mine, other = Chat(client), Chat(client, "b@example.com")
    with quick_orders.state.sessions.begin() as session:
        user_id = session.scalar(select(Conversation.user_id)) or 1
    mine.use()
    assert client.post("/api/cart/items", json={"dish_id": PLAIN}).status_code == 200
    from twiggy import confirm

    with quick_orders.state.sessions.begin() as session:
        preview = confirm.preview_order(session, user_id, [])
    with quick_orders.state.sessions.begin() as session:
        order_id = confirm.place_order(session, user_id, preview.confirmation_id).order_id

    response = mine.get(f"/api/orders/{order_id}/events")
    seen = read_events(response.text)
    statuses = [data["status"] for _, data in seen]
    assert statuses[0] == "PLACED" and statuses[-1] == "DELIVERED" and len(set(statuses)) == len(statuses)
    assert set(seen[0][1]) == {"order_id", "status", "eta_minutes", "total"}
    assert other.get(f"/api/orders/{order_id}/events").status_code == 404
    client.cookies.clear()
    assert client.get(f"/api/orders/{order_id}/events").status_code == 401


def test_order_events_end_after_their_time(server, app, db, monkeypatch):
    web = Web(server)
    monkeypatch.setattr(
        orders, "snapshot", lambda *args: {"order_id": "x", "status": "PLACED", "eta_minutes": 1, "total": 1}
    )
    object.__setattr__(app.state.settings.genie, "order_events_seconds", 1)
    object.__setattr__(app.state.settings.genie, "order_events_poll_seconds", 0.1)
    response = httpx.get(f"{server}/api/orders/x/events", headers=web.headers, timeout=10)
    assert [data["status"] for _, data in read_events(response.text)] == ["PLACED"]
