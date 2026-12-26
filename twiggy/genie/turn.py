"""One chat turn: the steps of docs/GENIE.md, "A turn", in order. Step 1 (the claim) and
step 2 (the daily count) happen in twiggy/chat_api.py, before the answer starts streaming.

The turn runs as its own task and puts events on a queue. If the user goes away, `leave`
cuts the model off and stops new tool calls. A tool call that has started is finished and
its outcome saved: nothing cancels the task itself, only the model call inside it.
"""

import asyncio
import json
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager

import anyio
from anyio import to_thread

from twiggy import ask_or_act
from twiggy.genie import cards, missing, prompt, store, understand
from twiggy.genie.events import LLMLimit, LLMUnavailable, ToolsUnavailable, TurnError, TurnLimit, sse
from twiggy.genie.llm import Chat, assistant_message
from twiggy.genie.tools import Result, attach_limits, open_session, veg_refusal
from twiggy.schemas import CartOut
from twiggy.services import accounts, orders

log = logging.getLogger("twiggy.genie")

SHOWS_CART = ("add_to_cart", "update_cart_item", "view_cart", "preview_order")
# Fields of a tool result the model has no use for. It never gets a confirmation id.
NOT_FOR_MODEL = {"summary", "open_hours", "price_band", "distance_km", "confirmation_id", "expires_at"}

# "Let me check the menu." with no tool call behind it. Only looking things up counts: a reminder
# must never push the model to add something the user hasn't agreed to.
PROMISE = re.compile(
    r"\b(?:let me|let[’']?s|i[’']?ll|i will|going to) (?:\w+ ){0,2}?(?:try|search|look|find|check|show|get|see)\b",
    re.IGNORECASE,
)
# "If you want, I'll look again" and "tell me and I'll check" wait for the user.
WAITS_FOR_USER = re.compile(r"\?|\b(?:if|once|when|after|unless|tell me|let me know|say|set your|and i[’']?ll)\b", re.IGNORECASE)
CARRY_ON = (
    "(App note: you said what you would do next, but made no tool call for it, so that step was not done. "
    "Do it now, or ask the user one question if you can't.)"
)
# "I added Bhel Puri instead" with no change to the cart behind it. "I've picked" may be a suggestion, so
# it doesn't count next to a question.
CLAIMS_DONE = re.compile(
    r"\bi(?:[’']ve| have)?(?: (?:just|also|now|already|then|successfully|went ahead and|gone ahead and))* (?:added|ordered|placed)\b|"
    r"^\W*added\b.*\bcart\b|\border is (?:now )?(?:placed|confirmed)\b|\bi(?:[’']ve| have)? (?:swapped\b.*\bfor|put\b(?! together\b).*\bcart)\b|"
    r"\b(?:has|have) (?:now |just )?been (?:added|ordered|placed)\b|\bin your cart now\b|\bis now in your cart\b",
    re.IGNORECASE,
)
CLAIMS_PICK = re.compile(
    r"\bi(?:[’']ve| have)?(?: (?:just|also|now|already|then|went ahead and))* (?:picked|chose|chosen|selected)\b"
    r"(?! out\b)(?!.*\b(?:options|places|restaurants|dishes|two|three|few|some)\b)",
    re.IGNORECASE,
)
# About no change, an older order, or their limits: not a claim that food was added now.
NO_CLAIM = re.compile(
    r"\b(?:nothing|never|not|last|earlier|previous|before)\b|(?:\b(?:no|none)\b|n[’']t\b).*\b(?:added|ordered|placed|picked)\b|"
    r"\badded (?:\w+ ){0,3}(?:all?erg\w*|limits?|diet|budget)\b(?!.*\bcart\b)",
    re.IGNORECASE,
)
NOT_DONE = (
    "(App note: you told the user something was picked, added or ordered, but the cart was not changed in this turn. "
    "If they only asked a question, add nothing and say that nothing was added. "
    "If they asked you to order, add that dish now if it keeps every limit, then call preview_order.)"
)
# A letter in any script, a price or an emoji. A small model once answered just "0".
SAYS_SOMETHING = re.compile("[^\\W\\d_]|₹|[\u2600-\u27bf\U0001f300-\U0001faff]")
SAID_NOTHING = (
    "(App note: your answer was empty, so the user sees nothing. Say in plain words what you found or what "
    "isn't available, and what they could have instead.)"
)
# Searches in one turn before the model is told to stop. Both leave room to add a dish and preview it.
MISSES_BEFORE_NOTE = 3  # that didn't have what was asked for
LOOKUPS_BEFORE_NOTE = 6  # of any kind
MISSING_CHECKS = 4
MISSING_SECONDS = 80  # into the turn. No check starts after this, so the turn ends well inside its claim.
ENOUGH_LOOKING = (
    "(App note: that is enough searching for the same thing. If what they asked for wasn't found, say so. "
    "If they asked you to order, add the closest dish you have already seen that keeps every limit, then call "
    "preview_order; if you have seen none, search once more without query or cuisine. If nothing fits, or they "
    "only asked a question, answer now and add nothing.)"
)
OUT_OF_CALLS = "(App note: no tool calls are left this turn. Answer the user now, from what you have already seen.)"
# "Just add it, don't order yet": the cart changes, and no card is shown for it.
# "Don't order anything spicy" is about the food, so it still gets a card.
NO_CARD_YET = re.compile(
    r"\bjust add\b(?!.*\border\b)|\bnot yet\b|"
    r"\b(?:don[’']?t|do not) (?:\w+ )?(?:order|place|checkout|check out)"
    r"(?: (?:it|this|that|anything|(?:(?:the|an|my) )?order))?(?: (?:yet|now|just yet|right now))?\s*(?:[.,;!?]|$|\b(?:and|but)\b)",
    re.IGNORECASE,
)


class Left(Exception):
    """The user has gone. Start nothing new."""


class Turn:
    def __init__(self, app, state: store.State, message: str | None, answer, seen_turn: int | None):
        self.app = app
        self.settings = app.state.settings.genie
        self.state = state
        self.message = message  # exactly one of message and answer (a button press) is set
        self.answer = answer
        self.seen_turn = seen_turn
        self.had_card = state.pending is not None
        self.asked_last_turn, state.asked = state.asked, False
        self.stated_limit = False
        self.chat = Chat(self.settings.providers, self.settings.llm_timeout_seconds, app.state.llm_transport)
        self.queue: asyncio.Queue = asyncio.Queue()
        self.gone = False
        self.llm_scope: anyio.CancelScope | None = None
        self.started = time.monotonic()
        self.token: str | None = None
        self.lost = False
        # What gets stored with the assistant's message.
        self.text = ""
        self.tools: list[dict] = []
        self.order: dict | None = None
        self.record: dict = {}
        self.asked_for: list[tuple[str, ...]] = []  # named by the user, and missing from a search
        self.added = False  # a dish went into the cart this turn
        self.count_checked = False
        self.claimed = False  # its last answer says something was added, and nothing was
        self.in_cart: list[dict] = []  # its lines, after the last change
        self.words = ""  # what the user said, with the message a question of ours was about
        self.last_reply = ""
        self.refusal = ""  # why the last preview was refused
        self.seen: list[str] = []  # dishes a search found within the user's price

    # ---- the whole turn

    async def run(self) -> None:
        self.emit("start", {"conversation_id": self.state.id, "turn": self.state.turn})
        try:
            try:
                await self.steps()
            except Left:
                pass
            except Exception as error:
                self.fail(error)
            await self.finish()
        finally:
            self.queue.put_nowait(None)

    def leave(self) -> None:
        self.gone = True
        if self.llm_scope:
            self.llm_scope.cancel()

    def check_still_here(self) -> None:
        if self.gone:
            raise Left

    async def steps(self) -> None:
        if self.state.pending and self.state.pending["placing"] and await self.recover_placing():
            await self.read_limits()
            return
        await self.read_limits()
        if await self.answer_card():
            return
        async with self.tool_session() as tools:
            await self.tell_cart_allergens(tools)
            if await self.ask(tools):
                return
            await self.model_loop(tools)

    # ---- step 3: limits read by code

    async def read_limits(self) -> None:
        if self.message is None:
            return
        cap = understand.price_cap(self.message)
        veg = understand.veg_only(self.message)
        allergens = understand.allergens(self.message)
        self.stated_limit = cap is not None or veg is True or bool(allergens)
        if cap is not None:
            self.state.price_cap = cap
        if veg is not None:
            self.state.veg_only = veg
        if allergens:
            await self.db(store.add_allergens, self.state, allergens)
        await self.save()

    async def tell_cart_allergens(self, tools) -> None:
        """Save what was said on the cart too, so that get_menu and the cart page respect it."""
        if self.state.avoid_allergens:
            arguments = attach_limits("search_restaurants", {"limit": 1}, self.state.avoid_allergens, False)
            await self.tool(tools, "search_restaurants", arguments, traced=False)

    # ---- step 4: the pending card

    async def recover_placing(self) -> bool:
        """The last turn called place_order and never learned the outcome. True if it did order."""
        card = self.state.pending
        order_id = await self.db(orders.find_by_confirmation, self.state.user_id, card["confirmation_id"])
        if order_id is None:
            self.state.pending = {**card, "placing": False}
            await self.save()
            return False
        async with self.tool_session() as tools:
            await self.placed(tools, order_id, card)
        return True

    async def answer_card(self) -> bool:
        """Handle a yes or a no. False means the message goes on to the next steps."""
        card = self.state.pending
        if self.answer is not None:
            yes, no = self.answer.yes, not self.answer.yes
        else:
            no = card is not None and understand.only_declines(self.message)
            can_type = card is not None and not card.get("button_only")
            yes = can_type and not no and not self.stated_limit and ask_or_act.is_clear_yes(self.message)

        if no:
            self.state.pending = None
            self.record["card"] = "declined"
            await self.save()
            self.say(cards.NOT_ORDERED)
            return True
        if yes:
            # The card must be the one the user has seen: a double click or an old tab fails here.
            if (
                card is None
                or self.seen_turn != card["turn"]
                or (self.answer is not None and self.answer.confirmation_id != card["confirmation_id"])
            ):
                raise TurnError("NOTHING_TO_CONFIRM", cards.NOTHING_NEW)
            if card["kind"] == "price_cap":
                self.state.price_cap = card["total"]
                self.state.pending = cards.after_price_yes(card)
                await self.save()
            else:
                await self.place()
            return True
        if card is not None:  # anything else: forget the card and treat it as a new request
            self.state.pending = None
            self.record["card"] = "not answered"
            await self.save()
        return False

    async def place(self) -> None:
        """The only call to place_order. The card is marked first, so a lost answer can be checked."""
        card = {**self.state.pending, "placing": True}
        self.state.pending = card
        await self.save()
        async with self.tool_session() as tools:
            result = await self.tool(tools, "place_order", {"confirmation_id": card["confirmation_id"]})
            if result.ok and result.data["status"] == "placed":
                await self.placed(tools, result.data["order_id"], card)
            elif result.ok:
                self.state.pending = cards.second(card, result.data)
                self.record["card"] = "a second yes is needed"
                await self.save()
            elif result.code is None:
                raise ToolsUnavailable  # we don't know what happened; the card stays marked
            else:
                await self.not_placed(tools, card, result)

    async def not_placed(self, tools, card: dict, result: Result) -> None:
        if result.code == "CONFIRMATION_USED":
            order_id = await self.db(orders.find_by_confirmation, self.state.user_id, card["confirmation_id"])
            if order_id is not None:
                await self.placed(tools, order_id, card)
                return
        self.state.pending = None
        self.record["card"] = f"refused: {result.code}"
        await self.save()
        if result.code not in cards.STALE:
            self.say(f"Not ordered. {result.message}")
            return
        # Preview once more and show a new card. Never place in this turn.
        self.say(cards.STALE[result.code])
        arguments = attach_limits("preview_order", {}, self.state.avoid_allergens, self.state.veg_only)
        preview = await self.tool(tools, "preview_order", arguments)
        if not preview.ok:
            self.say(f"\n{preview.message}")

    async def placed(self, tools, order_id: str, card: dict) -> None:
        self.state.pending = None
        self.state.price_cap = None
        self.state.veg_only = False
        self.record["card"] = "placed"
        eta = (card["preview"] or {}).get("eta_minutes") or 0
        order = {"order_id": order_id, "status": "PLACED", "eta_minutes": eta}
        try:
            await self.save()
            tracked = await self.tool(tools, "track_order", {"order_id": order_id}, show_order=False)
            order = tracked.data if tracked.ok else order
        finally:  # the order exists, so the user hears of it even if that failed
            self.show_order({**order, "total": card["total"]})
        cart = await self.tool(tools, "view_cart", {}, traced=False)
        if cart.ok:
            self.show_cart(cart.data)

    # ---- step 5: ask or act

    async def ask(self, tools) -> bool:
        if self.message is None or self.asked_last_turn:
            return False
        has_context = self.state.showed_food
        if not ask_or_act.should_ask(self.message, has_context):
            return False
        if not has_context:  # a cart with dishes is context too
            cart = await self.tool(tools, "view_cart", {}, traced=False)
            if cart.ok and cart.data["items"] and not ask_or_act.should_ask(self.message, True):
                return False
        self.state.asked = True
        self.say(cards.QUESTION)
        return True

    # ---- steps 6 and 7: the model

    async def model_loop(self, tools) -> None:
        if not self.settings.providers:
            raise LLMUnavailable
        profile = await self.db(accounts.get_profile, self.state.user_id)
        past = await self.db(orders.recent_dish_names, self.state.user_id)
        earlier = await self.db(store.messages, self.state, self.settings.history_turns)
        self.words = self.message
        if earlier and earlier[-1].role == "assistant":
            self.last_reply = earlier[-1].content
            before = next((m.content for m in reversed(earlier) if m.role == "user"), "")
            if "?" in self.last_reply:  # "Veg or chicken?" "chicken": the dish was named one message ago
                self.words = f"{before}\n{self.message}"
        allow_cancel = not self.had_card and understand.mentions_cancel(self.message)
        definitions = await tools.definitions(allow_cancel)
        offered = {d["function"]["name"] for d in definitions}
        messages = [
            {"role": "system", "content": prompt.system_prompt(profile, past, self.state)},
            *prompt.history(earlier),
            {"role": "user", "content": self.message},
        ]
        try:
            await self.model_steps(tools, messages, definitions, offered)
        except (TurnLimit, LLMUnavailable, LLMLimit):
            await self.tell_missing(tools, profile.city)
            self.correct_claim()
            raise
        await self.tell_missing(tools, profile.city)
        self.correct_claim()
        silent = not SAYS_SOMETHING.search(self.text)
        new_line = "\n" if self.text.strip() else ""
        if silent and self.refusal and self.record.get("card") != "shown":
            self.say(new_line + self.refusal)
        elif silent and self.state.pending is None and not ({"cart", "order"} & self.record.keys()):
            self.say(new_line + cards.NO_ANSWER)

    async def model_steps(self, tools, messages: list[dict], definitions: list[dict], offered: set[str]) -> None:
        deadline = anyio.current_time() + self.settings.turn_seconds
        calls_made = lookups = misses = 0
        reminded = previewed = to_preview = out_of_calls = enough = False
        refused = ""  # why code's own preview failed when the calls ran out
        while True:
            reply = await self.ask_model(messages, definitions, deadline)
            if not reply.tool_calls:
                self.claimed = self.claims_a_change(reply.text)
                # Smaller models stop halfway. Each case below happens at most once a turn.
                if to_preview and not previewed:
                    previewed = True
                    result = await self.preview_by_code(tools)
                    if result.ok:
                        return
                    if anyio.current_time() >= deadline:
                        self.say(f"\n{result.message}" if self.text else result.message)
                        return
                    note = f"(App note: preview_order was refused. Tell the user why. {_for_model(result)})"
                elif not reminded and not out_of_calls and PROMISE.search(reply.text) and not WAITS_FOR_USER.search(reply.text):
                    reminded, note = True, CARRY_ON
                elif not reminded and not out_of_calls and self.claimed:
                    reminded, note = True, NOT_DONE
                elif not reminded and not SAYS_SOMETHING.search(self.text):
                    reminded, note = True, SAID_NOTHING
                else:
                    return
                if reply.text:
                    messages.append({"role": "assistant", "content": reply.text})
                messages.append({"role": "user", "content": note})
                continue
            sent, results, recheck = [], [], False
            for call in reply.tool_calls:
                if anyio.current_time() >= deadline:
                    raise TurnLimit
                if calls_made >= self.settings.turn_tool_calls:
                    if to_preview and not previewed:
                        previewed, to_preview = True, False
                        result = await self.preview_by_code(tools)
                        if result.ok:
                            return
                        refused = f" (App note: preview_order was refused. Tell the user why. {_for_model(result)})"
                    if out_of_calls and not results:
                        raise TurnLimit  # it was told, and still didn't answer
                    out_of_calls = True
                    sent.append(json.dumps(_parse_arguments(call.arguments) or {}, ensure_ascii=False))
                    results.append({"role": "tool", "tool_call_id": call.id, "content": "Not run: no calls are left."})
                    continue
                calls_made += 1
                arguments = _parse_arguments(call.arguments)
                if recheck and call.name == "preview_order":  # else the card comes without the dish just questioned
                    sent.append(json.dumps(arguments or {}, ensure_ascii=False))
                    results.append({"role": "tool", "tool_call_id": call.id, "content": "Not run: fix the quantity first."})
                    continue
                sent.append(json.dumps(arguments or {}, ensure_ascii=False))
                result = await self.model_call(tools, call, arguments, offered)
                recheck = recheck or result.code == "CHECK_QUANTITY"
                if call.name == "preview_order" and result.ok:
                    return  # the card ends the loop; the rest of the batch isn't run
                if call.name == "preview_order":
                    to_preview = False  # refused, and the model has been told why
                    self.refusal = result.message
                elif call.name in ("add_to_cart", "update_cart_item") and result.ok:
                    self.added = self.added or call.name == "add_to_cart"
                    self.in_cart = result.data["items"]
                    # /mcp also takes "qty".
                    left = arguments.get("quantity", arguments.get("qty"))
                    removed = call.name == "update_cart_item" and not left
                    if not result.data["items"]:
                        to_preview = False
                    elif not removed and not NO_CARD_YET.search(self.message):
                        to_preview = True
                if call.name in ("search_restaurants", "get_menu"):
                    lookups += 1
                    misses += self.note_missing(call.name, arguments, result)
                results.append({"role": "tool", "tool_call_id": call.id, "content": _for_model(result)})
            messages += [assistant_message(reply, sent), *results]
            if out_of_calls:
                messages.append({"role": "user", "content": OUT_OF_CALLS + refused})
            elif (misses >= MISSES_BEFORE_NOTE or lookups >= LOOKUPS_BEFORE_NOTE) and not enough and not to_preview:
                enough = True
                messages.append({"role": "user", "content": ENOUGH_LOOKING})

    def claims_a_change(self, text: str) -> bool:
        """The model says it picked, added or ordered something, and nothing in this turn did."""
        if self.changed_something():
            return False
        # ₹ amounts have no decimals here, so a full stop ends a sentence. "Not available, so I added X" still counts.
        parts = [part for part in re.split(r"[.!?\n]+|,|\bso\b|\bbut\b", text) if not NO_CLAIM.search(part)]
        return any(CLAIMS_DONE.search(p) or ("?" not in text and CLAIMS_PICK.search(p)) for p in parts)

    def changed_something(self) -> bool:
        """A card they typed past ("not answered") is an old one, not something this turn did."""
        return bool({"cart", "order"} & self.record.keys()) or self.record.get("card", "not answered") != "not answered"

    def correct_claim(self) -> None:
        if self.claimed and not self.changed_something():
            self.say(f"\n{cards.NOTHING_ADDED}")

    def note_missing(self, name: str, arguments: dict | None, result: Result) -> bool:
        """Whether this lookup came back without what it was for. Keeps what the user named, if it
        was missing; the check at the end finds out whether a narrower search was why."""
        if not result.ok:
            return True
        if name != "search_restaurants":
            return False
        cap = self.state.price_cap
        found = [dish for restaurant in result.data["restaurants"] for dish in restaurant["dishes"]]
        self.seen += [dish["name"] for dish in found if cap is None or dish["price"] <= cap]
        asked = missing.asked_for(arguments, self.words, self.state.avoid_allergens)
        if not asked or missing.is_sold(asked, result.data):
            return not found
        if not any(set(asked) <= set(earlier) for earlier in self.asked_for):  # "egg rice" after "egg fried rice"
            self.asked_for.append(asked)
        return True

    async def tell_missing(self, tools, city: str | None) -> None:
        """Say what they asked for and can't have, unless the model did or they got it after all.
        Checked first with a search that has only the user's own limits, because the model may have
        narrowed its own."""
        gone, checks = [], 0
        dishes, places = ([line[key] for line in self.in_cart] for key in ("name", "restaurant_name"))
        for asked in self.asked_for:
            either = missing.either_will_do(asked, self.words)
            if any(missing.already_said(asked, text) for text in (self.text, self.last_reply)):
                continue
            if missing.covers(dishes, asked, places, either=either):
                continue
            if any(missing.covers([name], asked, either=either) for name in self.seen):
                continue
            if len(gone) == 2 or checks == MISSING_CHECKS or time.monotonic() - self.started > MISSING_SECONDS:
                break
            checks += 1
            arguments = {"query": missing.to_search(asked), "limit": 50}
            if self.state.price_cap is not None:
                arguments["max_price"] = self.state.price_cap
            arguments = attach_limits("search_restaurants", arguments, self.state.avoid_allergens, self.state.veg_only)
            try:
                found = await self.tool(tools, "search_restaurants", arguments, traced=False)
            except ToolsUnavailable:
                break  # say what is already known; the answer or the card stands without the rest
            if found.ok and not missing.is_sold(asked, found.data):
                gone.append(asked)
        if gone:
            text = missing.sentence(gone, city, self.state.price_cap, self.record.get("card") == "shown" and self.added)
            self.say(f"\n{text}" if self.text else text)

    async def preview_by_code(self, tools) -> Result:
        """The card for a cart the model filled but didn't preview."""
        arguments = attach_limits("preview_order", {}, self.state.avoid_allergens, self.state.veg_only)
        result = await self.tool(tools, "preview_order", arguments)
        self.refusal = "" if result.ok else result.message
        return result

    async def ask_model(self, messages: list[dict], definitions: list[dict], deadline: float):
        """One answer from the model, cut off at the turn's deadline or when the user leaves."""
        self.check_still_here()
        if anyio.current_time() >= deadline:
            raise TurnLimit
        new_line = [bool(self.text)]  # keep one answer's text apart from the next
        with anyio.move_on_after(deadline - anyio.current_time()) as self.llm_scope:
            reply = await self.chat.complete(
                messages, definitions, lambda delta: self.say_delta(delta, new_line), self.count_llm_call
            )
        cut_off, self.llm_scope = self.llm_scope.cancelled_caught, None
        self.check_still_here()
        if cut_off:
            raise TurnLimit
        return reply

    async def model_call(self, tools, call, arguments: dict | None, offered: set[str]) -> Result:
        """A call the model asked for. Anything not offered this turn never reaches /mcp."""
        if call.name not in offered:
            refused = Result(False, code="TOOL_NOT_OFFERED", message="You can't call that tool.")
        elif arguments is None:
            refused = Result(False, code="INVALID_ARGUMENT", message="The arguments were not a JSON object.")
        else:
            said = self.too_many(call.name, arguments)
            if said:
                self.count_checked = True
                refused = Result(False, code="CHECK_QUANTITY", message=(
                    f"Nothing was added. You sent more than the user's number, {said}. Add {said}, unless they clearly meant more, "
                    "such as 2 each for 5 people: then send the same call again."
                ))  # fmt: skip
            else:
                arguments = attach_limits(call.name, arguments, self.state.avoid_allergens, self.state.veg_only)
                return await self.tool(tools, call.name, arguments, call_id=call.id)
        name = call.name[:64]
        self.tool_started(call.id, name, arguments or {})
        self.tool_ended(call.id, name, refused)
        return refused

    def too_many(self, name: str, arguments: dict) -> int | None:
        """The user's own number, if the model adds more than that. Asked once a turn, never decided here."""
        sent = arguments.get("quantity", arguments.get("qty"))
        if name != "add_to_cart" or self.count_checked or not re.fullmatch(r"[0-9]{1,6}", str(sent)):
            return None
        said = understand.biggest_count(self.words)
        return said if said and int(sent) > said else None

    async def count_llm_call(self) -> None:
        if not await self.db(accounts.count_llm_call, self.settings.llm_calls_per_day):
            raise LLMLimit

    # ---- tools

    @asynccontextmanager
    async def tool_session(self):
        """An MCP session with this turn's own token. Our errors pass through; its own mean unavailable."""
        if self.token is None:
            self.token, _ = await self.db(accounts.issue_token, self.state.user_id, "genie")
        failed = None
        try:
            async with open_session(self.app, self.token, self.settings.tool_timeout_seconds) as tools:
                try:
                    yield tools
                except Exception as error:
                    failed = error
        except Exception as error:  # a refused token arrives as an exception group
            if failed is None:
                log.warning("tool session failed: %s", type(error).__name__)
                raise ToolsUnavailable from None
        if failed is not None:
            raise failed

    async def tool(self, tools, name: str, arguments: dict, call_id=None, traced=True, show_order=True) -> Result:
        """Run one tool and take in its result. `traced` calls are shown to the user."""
        self.check_still_here()  # nothing new starts for a user who has left
        call_id = call_id or f"code_{secrets.token_hex(4)}"
        if traced:
            self.tool_started(call_id, name, arguments)
        refusal = None
        if self.state.veg_only:
            refusal = await to_thread.run_sync(
                veg_refusal, self.app.state.sessions, self.state.user_id, name, arguments
            )
        try:
            if refusal:
                result = Result(False, code="DIET_BLOCKED", message=refusal)
            else:
                result = await tools.call(name, arguments)
        except ToolsUnavailable:
            if traced:
                self.tool_ended(call_id, name, Result(False, code="TOOLS_UNAVAILABLE"))
            raise
        if traced:
            self.tool_ended(call_id, name, result)
            if result.ok:
                await self.take_in(name, result.data, show_order)
        return result

    async def take_in(self, name: str, data: dict, show_order: bool) -> None:
        if name == "search_restaurants" and data["restaurants"]:
            self.saw_dishes([d for r in data["restaurants"] for d in r["dishes"]])
        elif name == "get_menu":
            self.saw_dishes([d for d in data["dishes"] if d["allowed"]])
        elif name in SHOWS_CART:
            self.show_cart(data)
            if name == "preview_order":
                self.state.pending = cards.from_preview(data, self.state.price_cap)
                # If the model also asked something ("Want a raita too?"), a typed "yes" may be the
                # answer to that, so only the card's own button can order.
                if "?" in self.text:
                    self.state.pending["button_only"] = True
                self.record["card"] = "shown"
                await self.save()
        elif name in ("track_order", "cancel_order") and show_order:
            self.show_order({**data, "total": None})

    def saw_dishes(self, dishes: list[dict]) -> None:
        self.state.showed_food = True
        seen = self.record.setdefault("dishes", [])
        seen += [{"id": d["dish_id"], "name": d["name"], "price": d["price"]} for d in dishes]
        del seen[12:]

    def show_cart(self, data: dict) -> None:
        self.state.showed_food = self.state.showed_food or bool(data["items"])
        self.record["cart"] = {
            "items": [{"id": i["dish_id"], "name": i["name"], "quantity": i["quantity"]} for i in data["items"]],
            "total": data["total"],
        }
        self.emit("cart", {key: data[key] for key in CartOut.model_fields})

    def show_order(self, order: dict) -> None:
        self.order = order
        self.record["order"] = {"order_id": order["order_id"], "status": order["status"]}
        self.emit("order", order)

    # ---- events

    def emit(self, event: str, data: dict) -> None:
        self.queue.put_nowait(sse(event, data))

    def say(self, text: str) -> None:
        self.text += text
        self.emit("text", {"delta": text})

    def say_delta(self, delta: str, new_line: list[bool]) -> None:
        if new_line[0]:
            new_line[0] = False
            delta = "\n" + delta
        self.say(delta)

    def tool_started(self, call_id: str, name: str, arguments: dict) -> None:
        self.tools.append({"id": call_id, "name": name, "arguments": arguments, "ok": False,
                           "summary": "interrupted", "error_code": None})  # fmt: skip
        self.emit("tool_start", {"id": call_id, "name": name, "arguments": arguments})

    def tool_ended(self, call_id: str, name: str, result: Result) -> None:
        code = None if result.ok else result.code or "TOOL_ERROR"
        end = {"ok": result.ok, "summary": _summary(name, result), "error_code": code}
        for entry in reversed(self.tools):
            if entry["id"] == call_id:
                entry.update(end)
                break
        self.emit("tool_end", {"id": call_id, "name": name, **end})

    def fail(self, error: Exception) -> None:
        errors = _leaves(error)
        known = next((e for e in errors if isinstance(e, TurnError)), None)
        if known is None:
            self.lost = any(isinstance(e, store.ClaimLost) for e in errors)
            # Kinds only: a message could hold the user's words or the database's address.
            log.error("turn failed: %s", ", ".join(type(e).__name__ for e in errors))
            known = TurnError("INTERNAL", "Something went wrong on our side. Check your cart and try again.")
        if self.record.get("card") == "placed" and known.code == "INTERNAL":
            known = TurnError("INTERNAL", "Your order is placed, but something else went wrong. See it in Orders.")
        if not self.text:
            self.text = known.message
        self.emit("error", {"code": known.code, "message": known.message})

    # ---- the end

    async def finish(self) -> None:
        """Save the answer, release the claim and revoke the token. Then the card and `done`."""
        card = None
        if not self.lost:
            if self.state.pending:  # a card still waiting is shown again, under this turn's number
                self.state.pending = {**self.state.pending, "turn": self.state.turn}
                card = store.card_data(self.state.pending)
            data = {"tools": self.tools, "confirm": card, "order": self.order, "record": self.record}
            try:
                await self.db(_close, self.state, self.text, data)
            except Exception as error:
                log.error("could not close the turn: %s", type(error).__name__)
                card = None
                self.emit("error", {"code": "INTERNAL", "message": "This answer couldn't be saved."})
        if self.token:
            try:
                await self.db(accounts.revoke_token, self.token)
            except Exception as error:  # it expires in 10 minutes anyway
                log.error("could not revoke the turn's token: %s", type(error).__name__)
        if card:
            self.emit("confirm", card)
        self.emit("done", {
            "tool_calls": len(self.tools),
            "llm_calls": self.chat.calls,
            "input_tokens": self.chat.input_tokens,
            "output_tokens": self.chat.output_tokens,
            "model": self.chat.model,
            "latency_ms": int((time.monotonic() - self.started) * 1000),
        })  # fmt: skip

    # ---- the database: one short transaction each, off the event loop

    async def db(self, function, *args):
        def run():
            with self.app.state.sessions.begin() as session:
                return function(session, *args)

        return await to_thread.run_sync(run)

    async def save(self) -> None:
        await self.db(store.save, self.state)


def _close(session, state: store.State, text: str, data: dict) -> None:
    store.save(session, state)
    store.add_message(session, state, "assistant", text, data)
    store.release(session, state)


def _leaves(error: BaseException) -> list[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        return [leaf for inner in error.exceptions for leaf in _leaves(inner)]
    return [error]


def _parse_arguments(text: str) -> dict | None:
    try:
        arguments = json.loads(text or "{}")
    except ValueError:
        return None
    return arguments if isinstance(arguments, dict) else None


def _for_model(result: Result) -> str:
    if not result.ok:
        return f"Error: {result.code or 'TOOL_ERROR'}: {result.message}"[:600]

    def trim(value):
        if isinstance(value, dict):
            return {k: trim(v) for k, v in value.items() if k not in NOT_FOR_MODEL}
        return [trim(v) for v in value] if isinstance(value, list) else value

    return json.dumps(trim(result.data), ensure_ascii=False)


def _count(number: int, one: str, many: str | None = None) -> str:
    return f"{number} {one if number == 1 else many or one + 's'}"


def _summary(name: str, result: Result) -> str:
    """One short line for the trace the user sees."""
    if not result.ok:
        return f"refused: {result.code}" if result.code else "failed"
    data = result.data
    if name == "search_restaurants":
        return f"found {_count(len(data['restaurants']), 'restaurant')}"
    if name == "get_menu":
        return f"menu of {data['name']}: {_count(sum(d['allowed'] for d in data['dishes']), 'dish', 'dishes')} you can have"
    if name in SHOWS_CART:
        return f"cart: {_count(len(data['items']), 'dish', 'dishes')}, ₹{data['total']}"
    if name == "place_order":
        return "order placed" if data["status"] == "placed" else "needs a second yes"
    return f"order is {data['status'].replace('_', ' ').lower()}"
