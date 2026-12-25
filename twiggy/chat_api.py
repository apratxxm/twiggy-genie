"""The chat and order events routes. See docs/GENIE.md, "HTTP". The turn itself is in twiggy/genie."""

import asyncio
from typing import Annotated

import anyio
from anyio import to_thread
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import Field, StrictBool, StringConstraints, model_validator

from twiggy import ask_or_act
from twiggy.api import UserId, _client_ip
from twiggy.errors import ServiceError
from twiggy.genie import store, understand
from twiggy.genie.events import sse
from twiggy.genie.turn import Turn
from twiggy.schemas import Id, Input
from twiggy.services import accounts, orders

router = APIRouter(prefix="/api")

STREAM_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
# Postgres can't store a NUL.
MessageText = Annotated[str, StringConstraints(min_length=1, max_length=1000, pattern=r"^[^\x00]*$")]


class Answer(Input):
    confirmation_id: Id
    yes: StrictBool


class ChatRequest(Input):
    conversation_id: Id | None = None
    seen_turn: int | None = Field(None, ge=0)
    message: MessageText | None = None
    answer: Answer | None = None

    @model_validator(mode="after")
    def one_of_each(self):
        if (self.message is None) == (self.answer is None):
            raise ValueError("Send either message or answer.")
        if self.conversation_id is None and self.answer is not None:
            raise ValueError("An answer needs a conversation_id.")
        if self.conversation_id is not None and self.seen_turn is None:
            raise ValueError("seen_turn is required with conversation_id.")
        return self


def _begin(app, user_id: int, ip: str, body: ChatRequest) -> store.State:
    """Claim the conversation and count the turn, in one transaction: a refusal undoes both."""
    limits = app.state.settings.genie
    with app.state.sessions.begin() as db:
        state = store.claim(db, user_id, body.conversation_id, limits.claim_seconds)
        # A yes or a no to a waiting card costs no model call, so no limit can block it. A typed
        # yes to a card that only its button can answer does go to the model, so it counts.
        answering = state.pending is not None and (
            body.answer is not None
            or understand.only_declines(body.message)
            or (not state.pending.get("button_only") and ask_or_act.is_clear_yes(body.message))
        )
        if not answering and not accounts.count_chat_turn(
            db, user_id, ip, limits.user_turns_per_day, limits.ip_turns_per_day
        ):
            raise ServiceError("RATE_LIMITED", "That's all the chat for today. Try again tomorrow.", 429)
        text = body.message if body.answer is None else ("Yes" if body.answer.yes else "No")
        store.add_message(db, state, "user", text)
        return state


async def _events(turn: Turn):
    task = asyncio.create_task(turn.run())
    try:
        while (event := await turn.queue.get()) is not None:
            yield event
    finally:
        turn.leave()  # changes nothing unless the user left early
        with anyio.CancelScope(shield=True):
            await task


@router.post("/chat")
async def chat(body: ChatRequest, user_id: UserId, request: Request) -> StreamingResponse:
    state = await to_thread.run_sync(_begin, request.app, user_id, _client_ip(request), body)
    turn = Turn(request.app, state, body.message, body.answer, body.seen_turn)
    return StreamingResponse(_events(turn), media_type="text/event-stream", headers=STREAM_HEADERS)


def _read(request: Request, user_id: int, conversation_id: str | None) -> dict:
    with request.app.state.sessions.begin() as db:
        return store.read(db, user_id, conversation_id, request.app.state.settings.genie.claim_seconds)


@router.get("/chat")
def latest_conversation(user_id: UserId, request: Request) -> dict:
    return _read(request, user_id, None)


@router.get("/chat/{conversation_id}")
def conversation(conversation_id: Id, user_id: UserId, request: Request) -> dict:
    return _read(request, user_id, conversation_id)


@router.get("/orders/{order_id}/events")
async def order_events(order_id: Id, user_id: UserId, request: Request) -> StreamingResponse:
    settings = request.app.state.settings

    def look() -> dict:
        with request.app.state.sessions.begin() as db:
            return orders.snapshot(db, user_id, order_id, settings.order_thresholds)

    first = await to_thread.run_sync(look)  # someone else's order is a 404 before the stream starts

    async def stream():
        order, sent, quiet_since = first, None, anyio.current_time()
        end = quiet_since + settings.genie.order_events_seconds
        while True:
            if order["status"] != sent:
                sent, quiet_since = order["status"], anyio.current_time()
                yield sse("order", order)
            elif anyio.current_time() - quiet_since > 15:
                quiet_since = anyio.current_time()
                yield ": keep-alive\n\n"
            if sent in ("DELIVERED", "CANCELLED") or anyio.current_time() >= end:
                return
            await anyio.sleep(settings.genie.order_events_poll_seconds)
            order = await to_thread.run_sync(look)

    return StreamingResponse(stream(), media_type="text/event-stream", headers=STREAM_HEADERS)
