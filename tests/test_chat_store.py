"""The claim and the daily counters under simultaneous requests. Postgres too, when set."""

import secrets

from twiggy.errors import ServiceError
from twiggy.genie import store
from twiggy.services import accounts

from shop import at_once, make_user, run


def test_only_one_request_claims_a_conversation(concurrent_sessions):
    user = make_user(concurrent_sessions)
    state = run(concurrent_sessions, store.claim, user, None, 120)
    run(concurrent_sessions, store.release, state)

    taken = at_once(*[lambda: run(concurrent_sessions, store.claim, user, state.id, 120)] * 4)
    winners = [t for t in taken if isinstance(t, store.State)]
    assert len(winners) == 1 and winners[0].turn == 2
    assert [t.code for t in taken if isinstance(t, ServiceError)] == ["CONVERSATION_BUSY"] * 3


def test_daily_counts_hold_under_load(concurrent_sessions):
    name = secrets.token_hex(8)  # the Postgres database keeps counts between runs
    turns = at_once(*[lambda: run(concurrent_sessions, accounts.count_chat_turn, name, name, 3, 100)] * 8)
    assert sorted(turns) == [False] * 5 + [True] * 3


def test_total_model_calls_hold_under_load(concurrent_sessions):
    def used():
        # One higher limit until it fits tells how many were counted before (Postgres keeps them).
        with concurrent_sessions.begin() as session:
            n = 1
            while not accounts.count_llm_call(session, n):
                n += 1
            session.rollback()
            return n - 1

    limit = used() + 3
    calls = at_once(*[lambda: run(concurrent_sessions, accounts.count_llm_call, limit)] * 8)
    assert sorted(calls) == [False] * 5 + [True] * 3
