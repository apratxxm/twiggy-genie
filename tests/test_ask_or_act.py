"""The two judgement calls in twiggy/ask_or_act.py, which is written by hand. Plain cases."""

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
