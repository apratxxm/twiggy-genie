"""The two judgement calls in twiggy/ask_or_act.py, plain cases and the ones that are easy to get wrong."""

import json
from pathlib import Path

import pytest

from twiggy.ask_or_act import is_clear_yes, should_ask

INTENTS = json.loads((Path(__file__).parent.parent / "data" / "intents.json").read_text(encoding="utf8"))


# The 40 intents repeat some texts: one case for each different text.
TEXTS = {i["text"]: bool(i["expect"].get("asks_clarifying_question")) for i in INTENTS}


@pytest.mark.parametrize("text, asks", TEXTS.items())
def test_evaluation_intents(text, asks):
    assert should_ask(text, has_context=False) is asks


@pytest.mark.parametrize("text", ["add one more", "hi", "I am hungry", "order food", "kuch bhi"])
def test_ask_when_there_is_nothing_to_go_on(text):
    assert should_ask(text, has_context=False)


@pytest.mark.parametrize("text", ["make it two", "same again", "that one"])
def test_act_on_a_reference_when_there_is_context(text):
    assert not should_ask(text, has_context=True)


@pytest.mark.parametrize("text", ["something spicy", "under 200", "the usual", "where is my order?", "cancel it"])
def test_act_on_what_is_enough(text):
    assert not should_ask(text, has_context=False)


@pytest.mark.parametrize("text", [
    "yes", "Yes please!", "ok", "go ahead", "place the order", "haan", "theek hai", "order kar do", "haan bhai",
])  # fmt: skip
def test_clear_yes(text):
    assert is_clear_yes(text)


@pytest.mark.parametrize("text", [
    "yes but no peanuts", "yes, make it two", "haan lekin tikha kam", "ok to order?", "haan?", "not yet",
    "maybe", "ek minute", "nahi", "yes... actually no", "sure, what else is there", "",
])  # fmt: skip
def test_not_a_clear_yes(text):
    assert not is_clear_yes(text)


@pytest.mark.parametrize("text", [
    "", "   ", "I\u2019m hungry", "I want some food please", "mujhe bhook lagi hai", "khana chahiye", "surprise me",
    "make it 2", "2 more", "anything good",
    "suggest something", "what should I eat?", "feed me", "hello there", "???", "\U0001f44d", "I'd like to make my order",
])  # fmt: skip
def test_ask_when_every_word_says_nothing(text):
    assert should_ask(text, has_context=False)
    assert not should_ask(text, has_context=True)


@pytest.mark.parametrize("text", [
    "show my order", "my order?", "find my orders", "\U0001f355", "I want \U0001f355", "what is in my cart", "momos", "I want lunch", "kuch tikha", "300 ke andar", "what's in my cart", "did it go through?", "jaldi",
    "order from Spice House 7", "get me Zorblax", "\u092c\u093f\u0930\u092f\u093e\u0928\u0940",
])  # fmt: skip
def test_a_word_that_could_be_food_is_enough(text):
    assert not should_ask(text, has_context=False)


@pytest.mark.parametrize("text", [
    "ok place it, thanks", "haan kar do", "YES!!", "yes yes", "ji haan ji", "theek hai, order kar do",
])  # fmt: skip
def test_yes_words_combine(text):
    assert is_clear_yes(text)


@pytest.mark.parametrize("text", [
    "ok \U0001f44e", "yes 2", "ha ha", "please", "thanks", "place", "order", "yes and add a coke", "don't do it",
    "ok no", "no ok", "I think so", "yes I am vegetarian", "ok baad mein", "mat kar do", "ok \u0928\u0939\u0940\u0902",
])  # fmt: skip
def test_anything_extra_is_not_a_yes(text):
    assert not is_clear_yes(text)


def test_a_long_message_is_answered_at_once():
    assert not is_clear_yes("haan ji " * 5000 + "no")
