"""Genie's settings: the model providers and every limit."""

import json
import os
from dataclasses import dataclass, field, fields


@dataclass(frozen=True)
class Provider:
    """One OpenAI-compatible chat completions endpoint."""

    base_url: str
    model: str
    api_key: str = field(default="", repr=False)  # never printed or logged
    extra_body: dict = field(default_factory=dict)  # added to the request, e.g. reasoning settings


@dataclass(frozen=True)
class GenieSettings:
    providers: tuple[Provider, ...] = ()  # the first is used; the second takes over when it fails
    llm_timeout_seconds: float = 30  # waiting to connect, or for the next piece of the answer
    tool_timeout_seconds: float = 15
    turn_seconds: float = 60  # for the model loop
    turn_tool_calls: int = 8
    claim_seconds: int = 120  # a turn older than this is taken to be dead
    user_turns_per_day: int = 60
    ip_turns_per_day: int = 150
    llm_calls_per_day: int = 1500
    history_turns: int = 10
    order_events_seconds: float = 240
    order_events_poll_seconds: float = 2

    @classmethod
    def from_env(cls) -> "GenieSettings":
        providers = []
        for number in (1, 2):
            base_url = os.getenv(f"LLM_{number}_BASE_URL")
            model = os.getenv(f"LLM_{number}_MODEL")
            if not (base_url and model):
                continue
            extra = os.getenv(f"LLM_{number}_EXTRA_BODY")
            try:
                extra = json.loads(extra) if extra else {}
            except ValueError:
                extra = None
            if not isinstance(extra, dict):
                raise ValueError(f"LLM_{number}_EXTRA_BODY must be a JSON object.")
            base_url = base_url.rstrip("/")
            api_key = os.getenv(f"LLM_{number}_API_KEY", "")
            if not api_key and providers and providers[0].base_url == base_url:
                api_key = providers[0].api_key  # a second model at the same service, on the same key
            providers.append(Provider(base_url, model, api_key, extra))
        values = {}
        for setting in fields(cls):
            raw = os.getenv(f"GENIE_{setting.name.upper()}")
            if setting.name != "providers" and raw:
                values[setting.name] = setting.type(raw)
        return cls(providers=tuple(providers), **values)
