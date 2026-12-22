"""A scripted OpenAI-compatible model for chat tests, and helpers to talk to /api/chat.

The model is fake; the MCP path behind the tools is the real one.
"""

import json
from dataclasses import replace

import anyio
import httpx2
import pytest

from twiggy.app import create_app
from twiggy.genie.settings import Provider

FIRST = Provider("http://first.test/v1", "model-one", "key-one-SECRET")
SECOND = Provider("http://second.test/v1", "model-two", "key-two-SECRET")


def say(text="", *calls, usage=(10, 5)):
    """One answer: some text, then tool calls given as (name, arguments)."""
    return {"text": text, "calls": calls, "usage": usage}


class Model:
    """Give it the answers in order. An answer may be `say(...)`, an HTTP status, or a
    function of the request that returns one of those, or an async generator of SSE lines."""

    def __init__(self):
        self.answers = []
        self.requests = []  # (host, body, headers)
        self.transport = httpx2.MockTransport(self.handle)

    def then(self, *answers):
        self.answers += answers

    @property
    def bodies(self):
        return [body for _, body, _ in self.requests]

    def tool_results(self, request=-1):
        return [m["content"] for m in self.bodies[request]["messages"] if m["role"] == "tool"]

    async def handle(self, request):
        body = json.loads(request.content)
        self.requests.append((request.url.host, body, dict(request.headers)))
        answer = self.answers.pop(0) if self.answers else say("Done.")
        if callable(answer):
            answer = answer(body)
        if isinstance(answer, int):
            return httpx2.Response(answer, json={"error": {"message": "nope key-one-SECRET", "type": "x"}})
        if not isinstance(answer, dict):
            return httpx2.Response(200, content=answer)
        return httpx2.Response(200, content=_lines(answer, len(self.requests)))


def chunk(delta, **extra):
    return f"data: {json.dumps({'choices': [{'index': 0, 'delta': delta, **extra}]})}\n\n".encode()


async def _lines(answer, number):
    if answer["text"]:
        yield chunk({"content": answer["text"]})
    for index, (name, arguments) in enumerate(answer["calls"]):
        arguments = arguments if isinstance(arguments, str) else json.dumps(arguments)
        half = len(arguments) // 2  # arguments arrive in pieces, as real providers send them
        yield chunk({"tool_calls": [{"index": index, "id": f"call_{number}_{index}", "type": "function",
                                     "function": {"name": name, "arguments": arguments[:half]}}]})  # fmt: skip
        yield chunk({"tool_calls": [{"index": index, "function": {"arguments": arguments[half:]}}]})
    yield chunk({}, finish_reason="tool_calls" if answer["calls"] else "stop")
    prompt, completion = answer["usage"]
    usage = {"prompt_tokens": prompt, "completion_tokens": completion}
    yield f"data: {json.dumps({'choices': [], 'usage': usage})}\n\n".encode()
    yield b"data: [DONE]\n\n"


def slow(seconds, text=""):
    async def lines():
        if text:
            yield chunk({"content": text})
        await anyio.sleep(seconds)
        yield chunk({}, finish_reason="stop")

    return lambda body: lines()


@pytest.fixture
def model():
    return Model()


@pytest.fixture
def limits():
    """GenieSettings fields to change, with @pytest.mark.parametrize("limits", [{...}])."""
    return {}


@pytest.fixture
def app(settings, model, limits):
    genie = replace(settings.genie, **{"providers": (FIRST, SECOND), **limits})
    app = create_app(replace(settings, genie=genie))
    app.state.llm_transport = model.transport
    yield app
    app.state.sessions.kw["bind"].dispose()


@pytest.fixture
def db(app):
    def run(statement):
        with app.state.sessions.begin() as session:
            result = session.execute(statement)
            return result.scalar() if statement.is_select else result.rowcount

    return run


def events(response):
    """[(type, data), ...] from an SSE body."""
    assert response.status_code == 200, response.text
    found = []
    for block in response.text.split("\n\n"):
        if block.startswith("event: "):
            name, data = block.split("\n", 1)
            found.append((name[7:], json.loads(data.removeprefix("data: "))))
    return found


class Turn:
    def __init__(self, response):
        self.events = events(response)

    def all(self, name):
        return [data for kind, data in self.events if kind == name]

    def one(self, name):
        found = self.all(name)
        assert len(found) == 1, (name, self.events)
        return found[0]

    @property
    def names(self):
        return [kind for kind, _ in self.events]

    @property
    def text(self):
        return "".join(d["delta"] for d in self.all("text"))

    @property
    def errors(self):
        return [d["code"] for d in self.all("error")]


class Chat:
    """One user talking to Genie."""

    def __init__(self, client, email="a@example.com"):
        self.client = client
        client.cookies.clear()
        made = client.post("/api/signup", json={"email": email, "password": "long enough"})
        assert made.status_code == 201, made.text
        client.patch("/api/profile", json={"city": "Bengaluru", "address": "1 Test Road"})
        self.session = client.cookies["session"]
        self.conversation_id = None
        self.turn = None

    def use(self):
        self.client.cookies.clear()
        self.client.cookies.set("session", self.session, domain="testserver.local")

    def post(self, body):
        self.use()
        return self.client.post("/api/chat", json=body)

    def body(self, **fields):
        if self.conversation_id:
            fields = {"conversation_id": self.conversation_id, "seen_turn": self.turn, **fields}
        return fields

    def send(self, message=None, **fields):
        if message is not None:
            fields["message"] = message
        turn = Turn(self.post(self.body(**fields)))
        start = turn.one("start")
        self.conversation_id, self.turn = start["conversation_id"], start["turn"]
        assert turn.names[0] == "start" and turn.names[-1] == "done", turn.names
        return turn

    def press(self, card, yes=True, **fields):
        return self.send(answer={"confirmation_id": card["confirmation_id"], "yes": yes}, **fields)

    def read(self):
        self.use()
        response = self.client.get(f"/api/chat/{self.conversation_id}")
        assert response.status_code == 200, response.text
        return response.json()

    def get(self, path):
        self.use()
        return self.client.get(path)
