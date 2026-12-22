"""Conversations in the database: the claim, the state, the messages.

Every function is one short transaction. Nothing here is held open while a model or a tool runs.
"""

import secrets
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import or_, select, update

from twiggy.db import utcnow
from twiggy.errors import ServiceError
from twiggy.genie import understand
from twiggy.models import Conversation, Message


class ClaimLost(Exception):
    """Another turn took this conversation over. Write nothing more."""


@dataclass
class State:
    """One claimed conversation, as the running turn sees it."""

    id: str
    user_id: int
    turn: int
    claim: str = field(repr=False, default="")
    pending: dict | None = None
    price_cap: int | None = None
    veg_only: bool = False
    avoid_allergens: list[str] = field(default_factory=list)
    asked: bool = False
    showed_food: bool = False


def _not_found() -> ServiceError:
    return ServiceError("CONVERSATION_NOT_FOUND", "You have no conversation with that id.", 404)


def _find(session, user_id: int, conversation_id: str) -> Conversation:
    """Someone else's conversation looks exactly like one that doesn't exist."""
    query = select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user_id)
    conversation = session.scalar(query.execution_options(populate_existing=True))
    if conversation is None:
        raise _not_found()
    return conversation


def _state(conversation: Conversation) -> State:
    names = State.__dataclass_fields__
    return State(**{name: getattr(conversation, name) for name in names})


def claim(session, user_id: int, conversation_id: str | None, claim_seconds: int) -> State:
    """Take the conversation for one turn, or create one. CONVERSATION_BUSY if another turn has it."""
    claim_id, now = secrets.token_hex(16), utcnow()
    if conversation_id is None:
        conversation = Conversation(
            id=secrets.token_hex(16), user_id=user_id, turn=1, claim=claim_id, claimed_at=now, avoid_allergens=[]
        )
        session.add(conversation)
        session.flush()
        return _state(conversation)
    stale = now - timedelta(seconds=claim_seconds)
    # One conditional update, so two requests can't both take it.
    taken = session.execute(
        update(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
            or_(Conversation.claim.is_(None), Conversation.claimed_at < stale),
        )
        .values(claim=claim_id, claimed_at=now, turn=Conversation.turn + 1, updated_at=now)
        .execution_options(synchronize_session=False)
    )
    conversation = _find(session, user_id, conversation_id)
    if taken.rowcount != 1:
        raise ServiceError("CONVERSATION_BUSY", "Another message is still being answered.", 409)
    return _state(conversation)


def _write(session, state: State, **values) -> None:
    """Update the conversation, only while we still hold the claim."""
    done = session.execute(
        update(Conversation)
        .where(Conversation.id == state.id, Conversation.claim == state.claim)
        .values(updated_at=utcnow(), **values)
        .execution_options(synchronize_session=False)
    )
    if done.rowcount != 1:
        raise ClaimLost


def save(session, state: State) -> None:
    """Everything but the allergens, which add_allergens writes: the user may clear them meanwhile."""
    _write(
        session,
        state,
        pending=state.pending,
        price_cap=state.price_cap,
        veg_only=state.veg_only,
        asked=state.asked,
        showed_food=state.showed_food,
    )


def add_allergens(session, state: State, names: list[str]) -> None:
    _write(session, state)  # takes the row, so the read below can't be out of date
    current = session.scalar(select(Conversation.avoid_allergens).where(Conversation.id == state.id))
    state.avoid_allergens = understand.merge(current, names)
    _write(session, state, avoid_allergens=state.avoid_allergens)


def add_message(session, state: State, role: str, content: str, data: dict | None = None) -> None:
    _write(session, state)
    message = Message(user_id=state.user_id, conversation_id=state.id, turn=state.turn, role=role, content=content)
    message.data = data
    session.add(message)


def release(session, state: State) -> None:
    _write(session, state, claim=None, claimed_at=None)


def messages(session, state: State | Conversation, last_turns: int | None = None) -> list[Message]:
    query = select(Message).where(Message.conversation_id == state.id, Message.user_id == state.user_id)
    if last_turns is not None:
        query = query.where(Message.turn >= state.turn - last_turns, Message.turn < state.turn)
    return list(session.scalars(query.order_by(Message.turn, Message.id)))


def card_data(pending: dict) -> dict:
    """The `confirm` event: the pending card without our own bookkeeping."""
    keys = ("turn", "kind", "question", "confirmation_id", "reasons", "total", "cap", "preview")
    return {key: pending[key] for key in keys}


def read(session, user_id: int, conversation_id: str | None, claim_seconds: int) -> dict:
    """What a reload of the chat page shows. With no id, the latest conversation."""
    if conversation_id is None:
        query = select(Conversation.id).where(Conversation.user_id == user_id)
        conversation_id = session.scalar(query.order_by(Conversation.updated_at.desc()).limit(1))
        if conversation_id is None:
            raise _not_found()
    conversation = _find(session, user_id, conversation_id)
    busy = conversation.claim is not None and conversation.claimed_at >= utcnow() - timedelta(seconds=claim_seconds)
    pending = conversation.pending
    if pending and pending["expires_at"] <= utcnow().isoformat():
        pending = None
    return {
        "conversation_id": conversation.id,
        "turn": conversation.turn,
        "busy": busy,
        "pending": card_data(pending) if pending else None,
        "messages": [
            {
                "turn": message.turn,
                "role": message.role,
                "text": message.content,
                "tools": (message.data or {}).get("tools", []),
                "confirm": (message.data or {}).get("confirm"),
                "order": (message.data or {}).get("order"),
            }
            for message in messages(session, conversation)
        ],
    }
