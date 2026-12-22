"""The server-sent events. See docs/GENIE.md, "HTTP"."""

import json


class TurnError(Exception):
    """Ends the turn with an `error` event."""

    def __init__(self, code: str, message: str):
        super().__init__(code)
        self.code = code
        self.message = message


class TurnLimit(TurnError):
    def __init__(self):
        super().__init__("TURN_LIMIT", "That took too many steps, so I stopped. Try asking for less at once.")


class ToolsUnavailable(TurnError):
    def __init__(self):
        super().__init__("TOOLS_UNAVAILABLE", "I couldn't reach the ordering system. Check your cart before retrying.")


class LLMUnavailable(TurnError):
    def __init__(self):
        super().__init__("LLM_UNAVAILABLE", "The assistant's model isn't available right now. Your cart is safe.")


class LLMLimit(TurnError):
    def __init__(self):
        super().__init__("LLM_LIMIT", "The assistant has used today's limit. Try again tomorrow.")


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
