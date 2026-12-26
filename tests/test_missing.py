"""When what the user named isn't sold: Genie says so, stops searching in time, and never ends in silence.

Real dataset and real MCP path, with a scripted model. The food rules are the fakes from conftest.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from twiggy.genie import cards, missing
from twiggy.genie import turn as genie_turn
from twiggy.genie.events import LLMLimit, LLMUnavailable, ToolsUnavailable
from twiggy.genie.tools import Result
from twiggy.models import Order

from fake_model import Chat, app, db, limits, model, say  # noqa: F401 (fixtures)
from shop import PLAIN
from test_catalogue import DISHES, RESTAURANTS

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
    assert "The card shows what I picked" in turn.text and "?" not in turn.text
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
    assert "for ₹5 or less" in text and "The card" not in text


def test_an_allergy_can_be_why(chat, model):
    chat.client.patch("/api/profile", json={"diet": "veg", "allergens": ["dairy", "gluten", "tree_nut", "soy"]})
    model.then(search(query="paneer"), say("How about a dosa?"))
    assert "named “paneer” that fits your diet and allergies" in chat.send("paneer please").text


# ---- it stops searching in time


def test_the_model_is_told_to_stop_searching_once(chat, model):
    model.then(*[search(query=word) for word in ("biryani", "pulao", "thali")], ADD, PREVIEW)
    turn = chat.send("biryani please")
    notes = [m for m in model.bodies[-1]["messages"] if m["content"] == genie_turn.ENOUGH_LOOKING]
    assert len(notes) == 1 and turn.one("confirm") and not turn.errors
    assert model.bodies[2]["messages"][-1]["role"] == "tool"  # not before the third


def test_searches_that_find_things_are_not_cut_short(chat, model):
    model.then(*[search(query=word) for word in ("dosa", "idli", "vada", "paneer", "paratha")], say("Dosa or idli."))
    assert chat.send("compare dosa, idli, vada, paneer and paratha").text == "Dosa or idli."
    assert not any(m["content"] == genie_turn.ENOUGH_LOOKING for m in model.bodies[-1]["messages"])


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


@pytest.mark.parametrize("limits", [{"turn_tool_calls": 2}])
def test_a_refused_card_at_the_limit_is_explained(chat, model, monkeypatch):
    async def refuse(self, tools):
        return Result(False, code="ADDRESS_REQUIRED", message="Add an address first.")

    monkeypatch.setattr(genie_turn.Turn, "preview_by_code", refuse)
    model.then(ADD, say("", ("view_cart", {})), say("", ("view_cart", {})), say("Please add your address."))
    turn = chat.send("lunch please")
    assert not turn.errors and turn.text == "Please add your address."
    assert "ADDRESS_REQUIRED" in model.bodies[-1]["messages"][-1]["content"]


@pytest.mark.parametrize("limits", [{"turn_tool_calls": 1}])
def test_a_promise_with_no_calls_left_is_the_last_word(chat, model):
    model.then(search(query="dosa"), search(query="idli"), say("Let me check the menu."))
    turn = chat.send("what is there")
    assert not turn.errors and turn.text == "Let me check the menu." and len(model.requests) == 3


@pytest.mark.parametrize("error, code", [(LLMUnavailable, "LLM_UNAVAILABLE"), (LLMLimit, "LLM_LIMIT")])
def test_a_swap_is_said_even_if_the_model_goes_away(chat, model, monkeypatch, error, code):
    ask = genie_turn.Turn.ask_model

    async def once(self, messages, *rest):
        if self.added:
            raise error
        return await ask(self, messages, *rest)

    monkeypatch.setattr(genie_turn.Turn, "ask_model", once)
    model.then(search(query="biryani"), ADD)
    turn = chat.send("biryani please")
    assert NOTE in turn.text and turn.errors == [code]


# ---- what they did get


def _add(name):
    dish = next(d for d in DISHES.values() if d["name"] == name and RESTAURANTS[d["restaurant_id"]]["city"] == "Bengaluru"
                and RESTAURANTS[d["restaurant_id"]]["is_open"])  # fmt: skip
    return say("", ("add_to_cart", {"dish_id": dish["id"]}))


@pytest.mark.parametrize("query, message, dish", [
    ("chilli panner", "one chilli panner please", "Chilli Paneer"),
    ("veg fried rice", "veg fried rice please", "Schezwan Fried Rice"),
    ("dosa under 300", "dosa under 300", "Mysore Masala Dosa"),
    ("something sweet", "something sweet", "Gulab Jamun"),
    ("hot vada", "Rainy day. Get me a hot vada", "Medu Vada"),
    ("idli dosa", "Garam idli ya dosa mangwa do", "Idli Sambar"),
    ("kuch meetha", "kuch meetha chahiye", "Gulab Jamun"),
    ("डोसा", "डोसा chahiye", "Mysore Masala Dosa"),
])  # fmt: skip
def test_nothing_is_said_when_they_got_it(chat, model, query, message, dish):
    model.then(search(query=query), _add(dish), PREVIEW)
    turn = chat.send(message)
    assert turn.one("confirm") and turn.text == ""


def test_every_name_is_checked_not_only_the_first_two(chat, model):
    searches = [search(query=q) for q in ("mysor dosa", "chilli panner", "chicken biryani")]
    model.then(*searches, _add("Chilli Paneer"), _add("Mysore Masala Dosa"), PREVIEW)
    text = chat.send("mysor dosa, chilli panner and chicken biryani").text
    assert "“chicken biryani” that fits" in text and "panner" not in text and "mysor" not in text


@pytest.mark.parametrize("query, message", [
    ("chicken biryani", "biryani please"), ("chicken biryani", "chiken biryani please"), ("pizza", "one piza please"),
    ("fries", "get me fries"), ("cola", "ek cola bhejo"),
])  # fmt: skip
def test_a_swap_is_said_however_the_model_spelt_it(chat, model, query, message):
    model.then(search(query=query), ADD, PREVIEW)
    turn = chat.send(message)
    assert turn.one("confirm") and NOTE in turn.text


def test_a_dish_named_before_our_question_is_checked_too(chat, model):
    model.then(say("Veg or chicken?"))
    chat.send("biryani chahiye, order karo")
    model.then(search(query="chicken biryani"), ADD, PREVIEW)
    assert "“biryani chicken”" in chat.send("chicken wali").text


def test_the_closing_check_keeps_what_it_knew_when_the_tools_fail(chat, model, monkeypatch):
    tool = genie_turn.Turn.tool
    checks = []

    async def failing(self, tools, name, arguments, **more):
        if more.get("traced") is False:
            checks.append(name)
            if len(checks) > 1:
                raise ToolsUnavailable
        return await tool(self, tools, name, arguments, **more)

    monkeypatch.setattr(genie_turn.Turn, "tool", failing)
    model.then(search(query="biryani"), search(query="sushi"), ADD, PREVIEW)
    turn = chat.send("biryani and sushi")
    assert len(checks) == 2 and "“biryani”" in turn.text and turn.one("confirm") and not turn.errors


def test_no_closing_check_starts_late_in_the_turn(chat, model, monkeypatch):
    monkeypatch.setattr(genie_turn, "MISSING_SECONDS", -1)
    model.then(search(query="biryani"), ADD, PREVIEW)
    turn = chat.send("biryani please")
    assert turn.one("confirm") and turn.text == ""


# ---- an empty answer


@pytest.mark.parametrize("limits", [{"turn_tool_calls": 1}])
def test_a_refused_card_is_never_silent(chat, model, monkeypatch):
    chat.client.patch("/api/profile", json={"address": ""})
    model.then(ADD, PREVIEW, say(""), say(""))
    turn = chat.send("lunch please")
    assert not turn.all("confirm") and "address" in turn.text.lower()


CLAIM = "Spice House 7 is not available, so I've picked Plain Dosa for you instead."


def test_a_dish_the_model_only_says_it_picked_gets_added(chat, model):
    model.then(search(query="dosa"), say(CLAIM), ADD, PREVIEW)
    turn = chat.send("get me a dosa")
    assert model.bodies[2]["messages"][-1]["content"] == genie_turn.NOT_DONE
    assert turn.all("confirm") and cards.NOTHING_ADDED not in turn.text


@pytest.mark.parametrize("claim", [CLAIM, "I added Bhel Puri from Dosa Cafe 8 instead.", "Your order has been placed.",
                                   "I have just added a dosa. Anything else?", "Your order is confirmed.",
                                   "I've gone ahead and added a dosa.", "Added Plain Dosa to your cart.", "I've put Plain Dosa in your cart.",
                                   "I've added Plain Dosa with no onion to your cart.",
                                   "I've added Plain Dosa within your budget to your cart."])  # fmt: skip
def test_a_claim_nothing_backs_is_corrected(chat, model, db, claim):
    model.then(search(query="dosa"), say(claim), say(claim))
    turn = chat.send("get me a dosa")
    assert turn.text.endswith(cards.NOTHING_ADDED) and len(model.requests) == 3
    assert chat.read()["messages"][-1]["text"] == turn.text
    assert db(select(func.count()).select_from(Order)) == 0


def test_a_claim_next_to_an_old_card_is_corrected(chat, model):
    model.then(search(query="dosa"), ADD, PREVIEW)
    assert chat.send("get me a dosa").all("confirm")
    model.then(search(query="bhel puri"), say("I added Bhel Puri instead."), say("I added Bhel Puri instead."))
    assert cards.NOTHING_ADDED in chat.send("make it bhel puri instead").text


def test_a_claim_taken_back_needs_no_correction(chat, model):
    model.then(search(query="dosa"), say(CLAIM), say("Nothing was added. Plain Dosa is ₹80."))
    assert cards.NOTHING_ADDED not in chat.send("what dosas are there").text


def test_a_claim_is_corrected_when_the_model_goes_away(chat, model, monkeypatch):
    ask = genie_turn.Turn.ask_model

    async def once(self, messages, *rest):
        if self.claimed:
            raise LLMUnavailable
        return await ask(self, messages, *rest)

    monkeypatch.setattr(genie_turn.Turn, "ask_model", once)
    model.then(search(query="dosa"), say(CLAIM))
    turn = chat.send("get me a dosa")
    assert turn.text.endswith(cards.NOTHING_ADDED) and turn.errors == ["LLM_UNAVAILABLE"]


@pytest.mark.parametrize("text", ["I haven't added anything yet.", "I have not ordered it.", "I've picked two you may like. Add one?",
                                  "I can add it if you like.", "Dosas start at ₹80.",
                                  "Nothing has been added to your cart yet.", "Your last order has been placed and is on its way.",
                                  "I've added your peanut allergy to your limits.", "I've picked out two dosa places for you.",
                                  "I've put together a few options for you: Plain Dosa and Masala Dosa.",
                                  "I've put the cheapest ones first for you."])  # fmt: skip
def test_what_is_no_claim(chat, model, text):
    model.then(search(query="dosa"), say(text))
    turn = chat.send("what dosas are there")
    assert turn.text == text and len(model.requests) == 2


def test_a_true_claim_is_left_alone(chat, model):
    model.then(search(query="dosa"), ADD, say("I've added a Plain Dosa."))
    assert cards.NOTHING_ADDED not in chat.send("just add a dosa").text


def _some(quantity):
    return say("", ("add_to_cart", {"dish_id": PLAIN, "quantity": quantity}))


@pytest.mark.parametrize("message, sent, then, ends", [
    ("order 10 dosas for the office", 20, 10, 10),  # seen live
    ("2 dosas each for 5 people", 10, 10, 10),  # the model meant it
    ("two dosas under 300", 4, 2, 2),
])  # fmt: skip
def test_more_than_the_user_said_is_questioned_once(chat, model, message, sent, then, ends):
    model.then(_some(sent), _some(then), PREVIEW)
    turn = chat.send(message)
    assert [e["error_code"] for e in turn.all("tool_end")][:2] == ["CHECK_QUANTITY", None]
    assert turn.all("confirm")[0]["preview"]["items"][0]["quantity"] == ends


@pytest.mark.parametrize("message, sent", [("order 10 dosas", 10), ("dosas for the team", 6), ("25 dosas", 20), ("a good one for us", 3)])
def test_an_ordinary_count_is_not_questioned(chat, model, message, sent):
    model.then(_some(sent), PREVIEW)
    turn = chat.send(message)
    assert len(model.requests) == 2 and turn.all("confirm")[0]["preview"]["items"][0]["quantity"] == sent


def test_the_count_from_before_our_question_still_holds(chat, model):
    model.then(search(query="dosa"), say("1. plain or 2. masala?"))
    chat.send("order 10 dosas")
    model.then(_some(10), PREVIEW)
    assert chat.send("option 2").all("confirm")[0]["preview"]["items"][0]["quantity"] == 10


def test_no_card_in_the_batch_whose_count_was_questioned(chat, model):
    both = say("", ("add_to_cart", {"dish_id": PLAIN, "quantity": 10}), ("preview_order", {}))
    model.then(both, both)
    turn = chat.send("2 dosas each for 5 people")
    assert [c["preview"]["items"][0]["quantity"] for c in turn.all("confirm")] == [10]


def test_an_absurd_quantity_does_not_crash_the_turn(chat, model):
    model.then(_some("9" * 5000), say("Sorry."))
    assert not chat.send("order 10 dosas").errors


def test_an_empty_answer_is_sent_back_once(chat, model):
    model.then(search(query="biryani"), say(""), say("There is no biryani in your city."))
    turn = chat.send("biryani please")
    assert turn.text == "There is no biryani in your city."
    assert model.bodies[-1]["messages"][-1] == {"role": "user", "content": genie_turn.SAID_NOTHING}


@pytest.mark.parametrize("nothing", ["0", "...", "[] "])
def test_an_answer_without_words_counts_as_empty(chat, model, nothing):
    model.then(say(nothing), say("There is no biryani in your city."))
    assert chat.send("biryani please").text == f"{nothing}\nThere is no biryani in your city."
    model.then(say(nothing), say(nothing))
    assert chat.send("what is there to eat").text.endswith(cards.NO_ANSWER)


@pytest.mark.parametrize("short", ["हाँ", "₹228", "ok", "👍", "✅"])
def test_a_short_answer_is_still_an_answer(chat, model, short):
    model.then(say(short))
    assert chat.send("is that all").text == short


@pytest.mark.parametrize("nothing, start", [("", ""), ("0", "0\n0\n")])
def test_a_refused_card_is_explained_when_the_model_says_nothing(chat, model, nothing, start):
    model.then(PREVIEW, say(nothing), say(nothing))
    text = chat.send("order it").text
    assert text.startswith(start) and "cart is empty" in text.lower()
    assert cards.NO_ANSWER not in text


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
    ("dosa under 300", None, "dosa under 300", ("dosa",)),
    ("dosa 300 tak", None, "dosa 300 tak", ("dosa",)),
    ("Spice House 7", None, "Spice House 7 se kuch", ("spice", "house", "7")),
    ("something sweet", None, "something sweet", ()),
    ("sweet lassi", None, "a sweet lassi", ("lassi",)),
    ("veg biryani", None, "veg biryani", ("biryani",)),
    ("chicken biryani", None, "biryani please", ("biryani",)),
    ("chicken biryani", None, "chiken biryani please", ("chicken", "biryani")),
    ("pizza", None, "one piza please", ("pizza",)),
    ("fried rice", None, "get me fries", ()),
    ("biryani", None, "biryani nahi chahiye, dosa do", ()),
    ("pizza", None, "I had pizza yesterday, order something else", ()),
    ("high protein family dinner", None, "high protein dinner for my family", ()),
    ("डोसा", None, "डोसा", ()),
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
    (("biryani",), _found("Tadka 1", "Biryani", "Chicken Kathi Roll"), False),
    (("fries",), _found("Tadka 1", "Chinese", "Schezwan Fried Rice"), False),
    (("cola",), _found("Tadka 1", "Desserts", "Chocolate Brownie"), False),
])  # fmt: skip
def test_what_counts_as_sold(asked, found, sold):
    assert missing.is_sold(asked, found) is sold


@pytest.mark.parametrize("text, said", [
    ("Sorry, no chicken biryani here.", True),
    ("I looked for chicken biryani but couldn't find it.", True),
    ("Chicken biryani isn't available in Bengaluru, so I added a dosa.", True),
    ("Chicken biryani nahi mila.", True),
    ("Here is your chicken biryani, not too spicy.", False),
    ("Here is your chicken biryani, but I couldn't find raita.", False),
    ("Here is your chicken biryani. The other place is closed.", False),
    ("I couldn't find a dosa.", False),
    ("Chicken biryani isn't on the menu.", True),
    ("Chicken biryani, unfortunately, isn't available.", True),
    ("Your chicken biryani is ready to order, I didn't find any allergens.", False),
    ("Chicken biryani ready hai, mirchi nahi hai.", False),
])  # fmt: skip
def test_what_counts_as_already_said(text, said):
    assert missing.already_said(("chicken", "biryani"), text) is said


@pytest.mark.parametrize("dishes, asked, places, covered", [
    (["Mysore Masala Dosa", "Idli Sambar"], ("masala", "dosa", "idli"), [], True),
    (["Mysore Masala Dosa"], ("dosa", "biryani"), [], False),
    (["Chicken Kathi Roll"], ("chicken", "biryani"), ["Biryani Express 93"], False),
    (["Masala Dosa"], ("dosa", "house", "41"), ["Dosa House 41"], True),
    (["Idli"], ("spice", "house", "7"), ["Spice House 17"], False),
    (["Aloo Tikki"], ("tikka",), [], False),
    (["Idli Sambar"], ("idly",), [], True),
    (["Vada Pav (Combo)"], ("vadapav",), [], True),
    (["Schezwan Fried Rice"], ("fries",), [], False),
])  # fmt: skip
def test_what_covers_a_request(dishes, asked, places, covered):
    assert missing.covers(dishes, asked, places) is covered
