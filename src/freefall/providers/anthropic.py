"""Anthropic Messages API (streaming SSE) over httpx."""

from __future__ import annotations

import json
import re
from typing import AsyncIterator, Sequence

from ..toolcalls import make_call
from ._http import sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolCall, ToolSpec

API_VERSION = "2023-06-01"

# Claude counts thinking against max_tokens, and Claude 5 models think unless
# told not to (some of them cannot turn it off at all). At the planner's 600
# tokens a turn that thinks longer ends with no command (public #2971). The
# same room thinking Gemini and reasoning OpenRouter turns get, on top of the
# caller's own max_tokens; room a reply does not use costs nothing. Never above
# the Claude 5 output cap, which the server would refuse.
THINKING_HEADROOM = 2048
MAX_OUTPUT_CAP = 128000
CLAUDE_GENERATION = re.compile(r"claude-(?:[a-z]+-)?(\d+)")  # claude-haiku-5-5, claude-3-5-haiku-20241022


def output_budget(model: str, max_tokens: int) -> int:
    """max_tokens for a reply of `max_tokens` visible tokens. Claude 4 and
    older think only when asked, which Freefall never does, and a model that
    is not Claude (behind a compatible server) may have a lower output cap:
    both get what the caller asked for. A Claude name we cannot read gets the
    room."""
    if "claude" not in model:
        return max_tokens
    m = CLAUDE_GENERATION.search(model)
    if m and int(m.group(1)) < 5:
        return max_tokens
    return max(max_tokens, min(max_tokens + THINKING_HEADROOM, MAX_OUTPUT_CAP))


def build_payload(
    model: str,
    messages: list[Message],
    images: Sequence[Frame],
    max_tokens: int,
    tools: Sequence[ToolSpec] = (),
) -> dict:
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    convo: list[dict] = []
    pending_results: list[dict] = []

    def flush_results() -> None:
        if pending_results:
            convo.append({"role": "user", "content": pending_results[:]})
            pending_results.clear()

    for m in messages:
        if m.role == "system":
            continue
        if m.role == "tool":
            pending_results.append({"type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.content})
            continue
        flush_results()
        if m.tool_calls:
            blocks = [{"type": "text", "text": m.content}] if m.content else []
            blocks += [
                {"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments} for call in m.tool_calls
            ]
            convo.append({"role": "assistant", "content": blocks})
            continue
        convo.append({"role": m.role, "content": [{"type": "text", "text": m.content}]})
    flush_results()
    if images:
        if not convo or convo[-1]["role"] != "user":
            convo.append({"role": "user", "content": []})
        blocks = [
            {"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}} for f in images
        ]
        # Images before the text of the last user turn, as Anthropic recommends.
        convo[-1]["content"] = blocks + convo[-1]["content"]
    payload = {"model": model, "max_tokens": output_budget(model, max_tokens), "messages": convo, "stream": True}
    if system:
        payload["system"] = system
    if tools:
        payload["tools"] = [
            {"name": t.name, "description": t.description, "input_schema": t.parameters or {"type": "object"}}
            for t in tools
        ]
    return payload


class AnthropicProvider:
    supports_images = True
    supports_audio_in = False
    supports_tools = True

    def __init__(self, model: str, api_key: str | None, base_url: str):
        self.model = model
        self.name = f"anthropic:{model}"
        self._key = api_key
        self.base_url = base_url
        self.timing = StreamTiming()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self._key:
            raise ProviderError("no Anthropic API key (set ANTHROPIC_API_KEY)")
        self.timing = StreamTiming()
        headers = {"x-api-key": self._key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        payload = build_payload(self.model, messages, images, max_tokens)
        async for ev in sse_json(
            f"{self.base_url}/messages",
            headers=headers,
            payload=payload,
            timing=self.timing,
            base_url=self.base_url,
            model_spec=self.name,
            last=lambda ev: ev.get("type") == "message_stop",
        ):
            kind = ev.get("type")
            if kind == "content_block_delta":
                delta = ev.get("delta")
                if not isinstance(delta, dict):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                if delta.get("type") != "text_delta":
                    continue
                text = delta.get("text")
                if not isinstance(text, str):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                if text:
                    self.timing.mark_token()
                    yield text
            elif kind == "message_start":
                usage = ev.get("message", {}).get("usage", {})
                self.timing.input_tokens = usage.get("input_tokens")
            elif kind == "message_delta":
                self.timing.output_tokens = ev.get("usage", {}).get("output_tokens")
                if (ev.get("delta") or {}).get("stop_reason") == "max_tokens":
                    self.timing.truncated = True
            elif kind == "error":
                raise ProviderError(f"Anthropic error: {ev.get('error', {}).get('type', 'unknown')}")
            elif kind == "message_stop":
                self.timing.mark_done()
                return
        raise ProviderError("Anthropic stream ended before message_stop")

    async def stream_tools(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str | ToolCall]:
        if not self._key:
            raise ProviderError("no Anthropic API key (set ANTHROPIC_API_KEY)")
        self.timing = StreamTiming()
        headers = {"x-api-key": self._key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        payload = build_payload(self.model, messages, images, max_tokens, tools)
        calls: dict[int, dict] = {}
        async for ev in sse_json(
            f"{self.base_url}/messages",
            headers=headers,
            payload=payload,
            timing=self.timing,
            base_url=self.base_url,
            model_spec=self.name,
            last=lambda ev: ev.get("type") == "message_stop",
        ):
            kind = ev.get("type")
            if kind == "content_block_start":
                block = ev.get("content_block")
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    supplied = block.get("input")
                    calls[int(ev.get("index", len(calls)))] = {
                        "id": str(block.get("id") or ""),
                        "name": str(block.get("name") or ""),
                        "arguments": json.dumps(supplied, ensure_ascii=False) if supplied else "",
                    }
            elif kind == "content_block_delta":
                delta = ev.get("delta")
                if not isinstance(delta, dict):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                if delta.get("type") == "text_delta":
                    text = delta.get("text")
                    if not isinstance(text, str):
                        raise ProviderError("Anthropic sent an invalid content block delta")
                    if text:
                        self.timing.mark_token()
                        yield text
                elif delta.get("type") == "input_json_delta":
                    index = int(ev.get("index", 0))
                    slot = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                    slot["arguments"] += str(delta.get("partial_json") or "")
            elif kind == "message_start":
                usage = ev.get("message", {}).get("usage", {})
                self.timing.input_tokens = usage.get("input_tokens")
            elif kind == "message_delta":
                self.timing.output_tokens = ev.get("usage", {}).get("output_tokens")
                if (ev.get("delta") or {}).get("stop_reason") == "max_tokens":
                    self.timing.truncated = True
            elif kind == "error":
                raise ProviderError(f"Anthropic error: {ev.get('error', {}).get('type', 'unknown')}")
            elif kind == "message_stop":
                for index in sorted(calls):
                    call = calls[index]
                    if call["name"]:
                        self.timing.mark_token()
                        yield make_call(call["id"] or f"call_{index}", call["name"], call["arguments"])
                self.timing.mark_done()
                return
        raise ProviderError("Anthropic stream ended before message_stop")


def create(model: str, config) -> AnthropicProvider:
    return AnthropicProvider(model, config.api_key("anthropic"), config.base_url("anthropic"))
