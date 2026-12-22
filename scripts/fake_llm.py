"""A small OpenAI-compatible server with scripted answers, so the app and evals run without a key.

    python scripts/fake_llm.py              # http://127.0.0.1:8100/v1
    LLM_1_BASE_URL=http://127.0.0.1:8100/v1 LLM_1_MODEL=fake uvicorn twiggy.main:app

It is not a model. A food request is searched, the first dish added and previewed.
"""

import json
import re
import sys

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

DISHES = ("biryani", "dosa", "idli", "paneer", "noodles", "fried rice", "roll", "thali", "salad", "bowl",
          "curry", "brownie", "custard", "chaat", "paratha", "chicken", "fish")  # fmt: skip
CUISINES = ("South Indian", "North Indian", "Chinese", "Street Food", "Healthy", "Seafood", "Biryani", "Desserts")

app = FastAPI()


def search_arguments(text: str) -> dict:
    text = text.lower()
    arguments: dict = {}
    dish = next((d for d in DISHES if d in text), None)
    cuisine = next((c for c in CUISINES if c.lower().removesuffix("s") in text), None)
    if dish:
        arguments["query"] = dish
    elif cuisine:
        arguments["cuisine"] = cuisine
    if "spicy" in text:
        arguments["min_spice"] = 3
    if price := re.search(r"(?:under|below) (?:rs\.? |₹)?(\d+)", text):
        arguments["max_price"] = int(price[1])
    return arguments


def next_step(messages: list[dict]) -> tuple[str, tuple[str, dict] | None]:
    """What to say and which tool to call, from the conversation alone."""
    last = messages[-1]
    if last["role"] == "user":
        text = last["content"].lower()
        if re.fullmatch(r"\W*(hi|hello|hey|thanks|thank you)\W*", text):
            return "Hi! What would you like to eat?", None
        order = re.findall(r'"order_id": "(\w+)"', json.dumps([m.get("content") for m in messages]).replace("\\", ""))
        if order and re.search(r"cancel|where|status|track|did it go", text):
            return "", ("cancel_order" if "cancel" in text else "track_order", {"order_id": order[-1]})
        return "Let me look.", ("search_restaurants", search_arguments(text))
    name = next(
        call["function"]["name"]
        for message in reversed(messages)
        for call in message.get("tool_calls") or []
        if call["id"] == last["tool_call_id"]
    )
    content = last["content"]
    if content.startswith("Error"):
        return f"That didn't work. {content.removeprefix('Error: ')}", None
    data = json.loads(content)
    if name == "search_restaurants":
        dishes = [d for r in data["restaurants"] for d in r["dishes"]]
        if not dishes:
            return "I found nothing that fits. " + " ".join(data["notes"]), None
        asked = " ".join(m["content"] for m in messages if m["role"] == "user").lower()
        dish = next((d for d in dishes if any(w in d["name"].lower() and w in asked for w in DISHES)), dishes[0])
        return f"Picking {dish['name']}.", ("add_to_cart", {"dish_id": dish["dish_id"], "replace_cart": True})
    if name == "add_to_cart":
        return "", ("preview_order", {})
    if name in ("track_order", "cancel_order"):
        return f"Your order is {data['status'].replace('_', ' ').lower()}.", None
    return "Here you go.", None


@app.post("/v1/chat/completions")
async def completions(request: Request):
    body = await request.json()
    text, tool = next_step(body["messages"])
    offered = {t["function"]["name"] for t in body.get("tools") or []}
    if tool and tool[0] not in offered:
        text, tool = "I can't do that one from here.", None
    deltas = [{"content": word} for word in re.findall(r"\S+\s*", text)]
    if tool:
        call = {"name": tool[0], "arguments": json.dumps(tool[1])}
        call_id = f"call_fake_{len(body['messages'])}"
        deltas.append({"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": call}]})

    def stream():
        for delta in deltas:
            yield f"data: {json.dumps({'choices': [{'index': 0, 'delta': delta}]})}\n\n"
        last = {"index": 0, "delta": {}, "finish_reason": "tool_calls" if tool else "stop"}
        usage = {"prompt_tokens": len(json.dumps(body["messages"])) // 4, "completion_tokens": len(deltas)}
        yield f"data: {json.dumps({'choices': [last], 'usage': usage})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8100)
