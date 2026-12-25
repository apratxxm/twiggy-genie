"""When what the user named isn't sold: Genie says so, stops searching in time, and never ends in silence.

Real dataset and real MCP path, with a scripted model. The food rules are the fakes from conftest.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from twiggy.genie import cards, missing
from twiggy.genie import turn as genie_turn
from twiggy.models import Order

from fake_model import Chat, app, db, limits, model, say  # noqa: F401 (fixtures)
from shop import PLAIN

NOTE = "I couldn't find"


@pytest.fixture
def chat(app):
    with TestClient(app, base_url="https://testserver") as client:
        yield Chat(client)  # in Bengaluru, which sells no biryani


def search(**arguments):
    return say("", ("search_restaurants", arguments))


ADD = say("", ("add_to_cart", {"dish_id": PLAIN}))
PREVIEW = say("", ("preview_order", {}))


# ---- a swap is said


def test_a_silent_swap_is_said_before_the_card(chat, model, db):
    model.then(search(query="chicken biryani"), search(query="dosa"), ADD, PREVIEW)
    turn = chat.send("two chicken biryanis for the office")
    assert "“chicken biryanis”" in turn.text and NOTE in turn.text and "Bengaluru" in turn.text
    assert "I picked something else" in turn.text and "?" not in turn.text
    assert turn.names.index("text") < turn.names.index("confirm")
    assert db(select(func.count()).select_from(Order)) == 0
    assert chat.read()["messages"][-1]["text"] == turn.text
    assert [s["name"] for s in turn.all("tool_start")].count("search_restaurants") == 2  # the check isn't shown


def test_a_restaurant_that_does_not_exist_is_said(chat, model):
    model.then(search(query="Spice House 7"), search(query="Spice House"), search(), ADD, PREVIEW)
    text = chat.send("order from Spice House 7, whatever they recommend").text
    assert text.count(NOTE) == 1 and "“spice house 7”" in text


def test_nothing_is_said_when_a_narrow_search_was_the_reason(chat, model):
    """Dosa is sold; the model asked for one in the wrong cuisine and under a price nobody gave."""
    model.then(search(query="dosa", cuisine="Chinese", max_price=1), ADD, PREVIEW)
    turn = chat.send("get me a dosa")
    assert turn.one("confirm") and NOTE not in turn.text


def test_the_models_own_ideas_are_not_what_the_user_asked_for(chat, model):
    model.then(search(query="chicken biryani"), search(query="221B Baker Street"), ADD, PREVIEW)
    assert chat.send("get me lunch").text == ""


def test_it_is_not_said_twice(chat, model):
    model.then(search(query="biryani"), ADD, say("Sorry, no biryani here. A dosa instead.", ("preview_order", {})))
    assert chat.send("biryani please").text == "Sorry, no biryani here. A dosa instead."


def test_the_users_own_price_is_part_of_the_check(chat, model):
    model.then(search(query="dosa", max_price=5), say("Tell me more."))
    text = chat.send("a dosa under 5 rupees").text
    assert "for ₹5 or less" in text and "picked something else" not in text


def test_an_allergy_can_be_why(chat, model):
    chat.client.patch("/api/profile", json={"diet": "veg", "allergens": ["dairy", "gluten", "tree_nut", "soy"]})
    model.then(search(query="paneer"), say("How about a dosa?"))
    assert "“paneer” that fits your diet and allergies" in chat.send("paneer please").text


# ---- it stops searching in time


def test_the_model_is_told_to_stop_searching_once(chat, model):
    model.then(*[search(query=word) for word in ("biryani", "pulao", "rice bowl", "thali")], ADD, PREVIEW)
    turn = chat.send("biryani please")
    notes = [m for m in model.bodies[-1]["messages"] if m["content"] == genie_turn.ENOUGH_LOOKING]
    assert len(notes) == 1 and turn.one("confirm") and not turn.errors
    assert model.bodies[3]["messages"][-1]["role"] == "tool"  # not before the fourth


@pytest.mark.parametrize("limits", [{"turn_tool_calls": 3}])
def test_out_of_calls_the_model_still_answers(chat, model):
    """A batch that crosses the limit: every call gets a result, and one last answer is allowed."""
    model.then(say("", *[("view_cart", {})] * 5), say("Biryani isn't sold here."))
    turn = chat.send("biryani please")
    assert turn.errors == [] and turn.text == "Biryani isn't sold here."
    assert len(turn.all("tool_start")) == 3
    results = model.tool_results()
    assert len(results) == 5 and [r.startswith("Not run") for r in results] == [False] * 3 + [True] * 2
    assert model.bodies[-1]["messages"][-1]["content"] == genie_turn.OUT_OF_CALLS


@pytest.mark.parametrize("limits", [{"turn_tool_calls": 2}])
def test_a_filled_cart_at_the_limit_gets_its_card(chat, model):
    model.then(search(query="biryani"), ADD, PREVIEW)
    turn = chat.send("biryani please")
    assert turn.one("confirm") and not turn.errors and NOTE in turn.text
    assert len(model.requests) == 3


@pytest.mark.parametrize("limits", [{"turn_tool_calls": 2}])
def test_a_model_that_never_stops_still_ends_but_not_in_silence(chat, model):
    model.then(*[search(query="biryani") for _ in range(9)])
    turn = chat.send("biryani please")
    assert turn.errors == ["TURN_LIMIT"] and "“biryani”" in turn.text
    assert len(model.requests) == 4 and len(turn.all("tool_start")) == 2


# ---- an empty answer


def test_an_empty_answer_is_sent_back_once(chat, model):
    model.then(search(query="biryani"), say(""), say("There is no biryani in your city."))
    turn = chat.send("biryani please")
    assert turn.text == "There is no biryani in your city."
    assert model.bodies[-1]["messages"][-1] == {"role": "user", "content": genie_turn.SAID_NOTHING}


def test_a_model_that_stays_silent_never_leaves_an_empty_reply(chat, model):
    model.then(search(query="biryani"), say(""), say(" "))
    assert NOTE in chat.send("biryani please").text and len(model.requests) == 3
    model.then(say(""), say(""))
    assert chat.send("what is there to eat").text == cards.NO_ANSWER


def test_a_model_that_stays_silent_after_an_old_card(chat, model):
    model.then(ADD, PREVIEW)
    assert chat.send("lunch").one("confirm")
    model.then(say(""), say(""))
    assert chat.send("what else is there").text == cards.NO_ANSWER


# ---- the words


@pytest.mark.parametrize("query, cuisine, message, asked", [
    ("paneer biryani", "Biryani", "order 10 paneer biryanis for the office", ("paneer", "biryanis")),
    ("", "Desserts", "a dessert under 150", ("dessert",)),
    ("dosa", "South Indian", "south indian dosa", ("south", "indian", "dosa")),
    ("dosa", "South Indian", "a dosa", ("dosa",)),
    ("cheap biryani", None, "cheap biryani please", ("biryani",)),
    ("light spicy lunch", None, "a light spicy lunch", ()),
    ("not spicy", None, "not spicy", ()),
    ("biryani", None, "anything but biryani", ()),
    ("gulab jamun", None, "a dessert", ()),
    ("7", None, "order 7", ()),
    ("soy", None, "I can't eat soy", ()),
    (None, None, "lunch", ()),
    (5, ["x"], "lunch", ()),
])  # fmt: skip
def test_what_counts_as_asked_for(query, cuisine, message, asked):
    assert missing.asked_for({"query": query, "cuisine": cuisine}, message, ["soy"]) == asked


def _found(name, cuisine, *dishes):
    return {"restaurants": [{"name": name, "cuisine": cuisine, "dishes": [{"name": d} for d in dishes]}]}


@pytest.mark.parametrize("asked, found, sold", [
    (("chicken", "biryani"), _found("Biryani Express 93", "Chinese", "Chicken Kathi Roll"), False),
    (("chicken", "biryani"), _found("Tadka 1", "Biryani", "Chicken Kathi Roll"), False),
    (("chicken", "biryanis"), _found("Tadka 1", "Biryani", "Hyderabadi Chicken Biryani"), True),
    (("biryani",), _found("Biryani Express 93", "Chinese", "Chicken Kathi Roll"), False),
    (("spice", "house", "7"), _found("Spice House 7", "Chinese", "Idli"), True),
    (("masala", "dosa", "house", "41"), _found("Dosa House 41", "Chinese", "Masala Dosa"), True),
    (("chinese", "noodles"), _found("Tadka 1", "Chinese", "Hakka Noodles"), True),
    (("desserts",), _found("Tadka 1", "Desserts", "Kulfi"), True),
    (("biryani",), {"restaurants": []}, False),
])  # fmt: skip
def test_what_counts_as_sold(asked, found, sold):
    assert missing.is_sold(asked, found) is sold
