"""One client for OpenAI-compatible chat completions, with streaming, tools and a second provider."""

import json
import logging
import secrets
from dataclasses import dataclass, field

import httpx2

from twiggy.genie.events import LLMUnavailable
from twiggy.genie.settings import Provider

log = logging.getLogger("twiggy.genie")


@dataclass
class ToolCall:
    id: str
    name: str = ""
    arguments: str = ""
    # Fields only this provider knows, such as Gemini's thought signature in `extra_content`,
    # which it wants back: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/thought-signatures
    extra: dict = field(default_factory=dict)


@dataclass
class Reply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    provider: int = 0


class ProviderError(Exception):
    pass


def assistant_message(reply: Reply, arguments: list[str]) -> dict:
    """The model's turn, to send back with the tool results. `arguments` are valid JSON."""
    calls = [
        {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": text}, "_extra": call.extra}
        for call, text in zip(reply.tool_calls, arguments)
    ]
    return {"role": "assistant", "content": reply.text or None, "tool_calls": calls, "_provider": reply.provider}


def _for_provider(message: dict, provider: int) -> dict:
    """Give a provider back its own extra fields, and nobody else's."""
    out = {key: value for key, value in message.items() if not key.startswith("_")}
    if "tool_calls" in out:
        own = message["_provider"] == provider
        out["tool_calls"] = [
            {**(call["_extra"] if own else {}), **{k: v for k, v in call.items() if k != "_extra"}}
            for call in out["tool_calls"]
        ]
    return out


class Chat:
    """The model for one turn. Once it moves to the second provider it stays there."""

    def __init__(self, providers: tuple[Provider, ...], timeout: float, transport=None):
        self.providers = providers
        self.timeout = timeout
        self.transport = transport
        self.current = 0
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.model: str | None = None

    async def complete(self, messages: list[dict], tools: list[dict], on_text, before_call) -> Reply:
        """One answer. `before_call` runs before every request and may refuse it."""
        if not self.providers:
            raise LLMUnavailable
        while True:
            await before_call()
            self.calls += 1
            provider = self.providers[self.current]
            self.model = provider.model
            reply = Reply(provider=self.current)
            try:
                await self._stream(provider, messages, tools, reply, on_text)
                return reply
            except Exception as error:
                # Only the kind of failure is logged: the request holds the key and the user's words.
                status = error.args[0] if isinstance(error, ProviderError) else type(error).__name__
                log.warning("model provider %d failed: %s", self.current + 1, status)
                if reply.text or self.current + 1 >= len(self.providers):
                    raise LLMUnavailable from None
                self.current += 1
            finally:
                self.input_tokens += reply.input_tokens
                self.output_tokens += reply.output_tokens

    async def _stream(self, provider: Provider, messages, tools, reply: Reply, on_text) -> None:
        body = {
            "model": provider.model,
            "messages": [_for_provider(m, self.current) for m in messages],
            "tools": tools,
            "stream": True,
            # Gemini: https://aistudio.google.com/docs/openai  Groq puts usage in `x_groq` instead.
            "stream_options": {"include_usage": True},
            **provider.extra_body,
        }
        headers = {"Authorization": f"Bearer {provider.api_key}"} if provider.api_key else {}
        url = f"{provider.base_url}/chat/completions"
        finished = False
        async with httpx2.AsyncClient(transport=self.transport, timeout=self.timeout) as http:
            async with http.stream("POST", url, json=body, headers=headers) as response:
                if response.status_code != 200:
                    raise ProviderError(f"HTTP {response.status_code}")
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    finished = _read_chunk(json.loads(data), reply, on_text) or finished
        if not finished:
            raise ProviderError("stream cut off")
        for call in reply.tool_calls:
            call.id = call.id or f"call_{secrets.token_hex(8)}"


def _read_chunk(chunk: dict, reply: Reply, on_text) -> bool:
    """Add one streamed piece to the reply. True once the model says it has finished."""
    if chunk.get("error"):
        # Errors can arrive inside a 200 stream, e.g. Groq's invalid tool call:
        # https://console.groq.com/docs/tool-use/local-tool-calling
        raise ProviderError("error in stream")
    usage = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage")
    if usage:
        reply.input_tokens = usage.get("prompt_tokens") or 0
        reply.output_tokens = usage.get("completion_tokens") or 0
    finished = False
    for choice in chunk.get("choices") or []:
        delta = choice.get("delta") or {}
        if delta.get("content"):
            reply.text += delta["content"]
            on_text(delta["content"])
        for piece in delta.get("tool_calls") or []:
            _read_tool_call(piece, reply)
        finished = finished or bool(choice.get("finish_reason"))
    return finished


def _read_tool_call(piece: dict, reply: Reply) -> None:
    """A tool call comes in pieces: the name once, the arguments bit by bit."""
    calls = reply.tool_calls
    index, call_id = piece.get("index"), piece.get("id")
    # Some servers leave out `index`, or reuse it, so a new id always means a new call.
    by_id = next((c for c in calls if call_id and c.id == call_id), None)
    if by_id:
        call = by_id
    elif call_id or not calls or (index is not None and index >= len(calls)):
        call = ToolCall(id=call_id or "")
        calls.append(call)
    else:
        call = calls[index if index is not None else -1]
    function = piece.get("function") or {}
    if function.get("name") and not call.name:
        call.name = function["name"]
    call.arguments += function.get("arguments") or ""
    call.extra.update({k: v for k, v in piece.items() if k not in ("index", "id", "type", "function")})
