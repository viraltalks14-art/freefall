"""Stream text commands from the OpenAI Responses SSE endpoint."""

import base64
import json
import os
from dataclasses import asdict

import httpx

from . import _http
from ..toolcalls import make_call
from ._http import _safe_error_text
from .base import Frame, Message, ProviderError, StreamTiming, parse_retry_after


def image_part(frame: Frame):
    data = base64.b64encode(frame.jpeg).decode("ascii")
    return {"type": "input_image", "image_url": "data:image/jpeg;base64," + data}


def inputs(messages, images):
    items = []
    for m in messages:
        if m.role == "tool":
            items.append({"type": "function_call_output", "call_id": m.tool_call_id, "output": m.content})
            continue
        if m.tool_calls:
            if m.content:
                items.append({"role": "assistant", "content": m.content})
            items.extend(
                {
                    "type": "function_call",
                    "call_id": call.id,
                    "name": call.name,
                    "arguments": call.raw_arguments or json.dumps(call.arguments, ensure_ascii=False),
                }
                for call in m.tool_calls
            )
            continue
        items.append({"role": m.role, "content": m.content})
    if images:
        if not items or items[-1].get("role") != "user":
            items.append({"role": "user", "content": ""})
        text = items[-1]["content"]
        parts = [{"type": "input_text", "text": text}] if text else []
        items[-1]["content"] = parts + [image_part(f) for f in images]
    return items


class OpenAIResponses:
    supports_images = True
    supports_audio_in = False
    supports_tools = True

    def __init__(self, model="gpt-6-luna", *, api_key=None, base_url="https://api.openai.com/v1"):
        self.model = model
        self.name = f"openai:{model}"
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def stream(self, messages: list[Message], *, images=(), tools=(), max_tokens=800):
        self.timing = StreamTiming()
        body = {
            "model": self.model,
            "input": inputs(messages, images),
            "stream": True,
            "store": False,
            "max_output_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [{"type": "function", **asdict(t)} for t in tools]
        key = self.api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ProviderError("no OpenAI API key (set OPENAI_API_KEY)")
        # The pooled client of this base URL: the connection of the last turn
        # (or the session's warm-up) is reused instead of a new TLS setup.
        c = _http.client(self.base_url)
        request = c.build_request(
            "POST", f"{self.base_url}/responses", headers={"Authorization": f"Bearer {key}"}, json=body
        )
        response = await c.send(request, stream=True)
        handed_off = False
        try:
            self.timing.mark_headers()
            host = httpx.URL(self.base_url).host
            if not response.is_success:
                # The body says why (invalid_api_key, model_not_found,
                # rate_limit_exceeded); keys are scrubbed from it.
                reason = _safe_error_text(await response.aread(), limit=200)
                raise ProviderError(
                    f"HTTP {response.status_code} from {host}" + (f": {reason}" if reason else ""),
                    status=response.status_code,
                    retry_after=parse_retry_after(response.headers.get("retry-after")),
                )
            saw_event = False
            lines = response.aiter_lines()
            async for line in lines:
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    self.timing.mark_done()
                    handed_off = True
                    _http.finish_later(response, lines)  # the connection goes back to the pool
                    return
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    raise ProviderError(f"{host} sent a reply that is not valid JSON") from None
                saw_event = True
                kind = event.get("type") if isinstance(event, dict) else None
                if kind == "response.output_text.delta":
                    self.timing.mark_token()
                    yield event["delta"]
                elif kind == "response.completed":
                    self.timing.mark_done()
                    usage = event["response"].get("usage") or {}
                    self.timing.input_tokens = usage.get("input_tokens")
                    self.timing.output_tokens = usage.get("output_tokens")
                    handed_off = True
                    _http.finish_later(response, lines)  # the connection goes back to the pool
                    return
                elif kind in (
                    "error",
                    "response.failed",
                    "response.incomplete",
                    "response.refusal.done",
                ):
                    raise ProviderError(f"OpenAI Responses: {kind}" + _event_reason(event))
            if not saw_event:
                kind = response.headers.get("content-type", "").split(";")[0] or "no content type"
                raise ProviderError(f"{host} sent no stream events (reply type {kind})")
            raise ProviderError("Responses stream ended prematurely")
        finally:
            if not handed_off:
                await response.aclose()

    async def stream_tools(
        self,
        messages: list[Message],
        *,
        images=(),
        tools=(),
        max_tokens=800,
    ):
        self.timing = StreamTiming()
        body = {
            "model": self.model,
            "input": inputs(messages, images),
            "stream": True,
            "store": False,
            "max_output_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [{"type": "function", **asdict(t)} for t in tools]
            body["tool_choice"] = "auto"
        key = self.api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ProviderError("no OpenAI API key (set OPENAI_API_KEY)")
        c = _http.client(self.base_url)
        request = c.build_request(
            "POST", f"{self.base_url}/responses", headers={"Authorization": f"Bearer {key}"}, json=body
        )
        response = await c.send(request, stream=True)
        handed_off = False
        calls: dict[str, dict] = {}
        order: list[str] = []
        emitted: set[str] = set()

        async def emit_calls():
            for item_id in order:
                if item_id in emitted:
                    continue
                call = calls[item_id]
                if not call.get("name"):
                    continue
                emitted.add(item_id)
                self.timing.mark_token()
                yield make_call(call.get("call_id") or item_id, call["name"], call.get("arguments") or "")

        def slot(item: dict) -> str:
            item_id = str(item.get("id") or item.get("item_id") or item.get("call_id") or f"call_{len(calls)}")
            if item_id not in calls:
                calls[item_id] = {
                    "call_id": str(item.get("call_id") or ""),
                    "name": str(item.get("name") or ""),
                    "arguments": str(item.get("arguments") or ""),
                }
                order.append(item_id)
            else:
                if item.get("call_id"):
                    calls[item_id]["call_id"] = str(item["call_id"])
                if item.get("name"):
                    calls[item_id]["name"] = str(item["name"])
                if item.get("arguments"):
                    calls[item_id]["arguments"] = str(item["arguments"])
            return item_id

        try:
            self.timing.mark_headers()
            host = httpx.URL(self.base_url).host
            if not response.is_success:
                reason = _safe_error_text(await response.aread(), limit=200)
                raise ProviderError(
                    f"HTTP {response.status_code} from {host}" + (f": {reason}" if reason else ""),
                    status=response.status_code,
                    retry_after=parse_retry_after(response.headers.get("retry-after")),
                )
            saw_event = False
            lines = response.aiter_lines()
            async for line in lines:
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    async for call in emit_calls():
                        yield call
                    self.timing.mark_done()
                    handed_off = True
                    _http.finish_later(response, lines)
                    return
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    raise ProviderError(f"{host} sent a reply that is not valid JSON") from None
                saw_event = True
                kind = event.get("type") if isinstance(event, dict) else None
                if kind == "response.output_text.delta":
                    self.timing.mark_token()
                    yield event["delta"]
                elif kind in ("response.output_item.added", "response.output_item.done"):
                    item = event.get("item")
                    if isinstance(item, dict) and item.get("type") == "function_call":
                        slot(item)
                elif kind == "response.function_call_arguments.delta":
                    item_id = str(event.get("item_id") or "")
                    if item_id:
                        if item_id not in calls:
                            slot({"id": item_id, "call_id": event.get("call_id")})
                        calls[item_id]["arguments"] += str(event.get("delta") or "")
                elif kind == "response.function_call_arguments.done":
                    item_id = str(event.get("item_id") or "")
                    if item_id and item_id in calls and event.get("arguments"):
                        calls[item_id]["arguments"] = str(event["arguments"])
                elif kind == "response.completed":
                    async for call in emit_calls():
                        yield call
                    self.timing.mark_done()
                    usage = event["response"].get("usage") or {}
                    self.timing.input_tokens = usage.get("input_tokens")
                    self.timing.output_tokens = usage.get("output_tokens")
                    handed_off = True
                    _http.finish_later(response, lines)
                    return
                elif kind in (
                    "error",
                    "response.failed",
                    "response.incomplete",
                    "response.refusal.done",
                ):
                    raise ProviderError(f"OpenAI Responses: {kind}" + _event_reason(event))
            if not saw_event:
                kind = response.headers.get("content-type", "").split(";")[0] or "no content type"
                raise ProviderError(f"{host} sent no stream events (reply type {kind})")
            async for call in emit_calls():
                yield call
            raise ProviderError("Responses stream ended prematurely")
        finally:
            if not handed_off:
                await response.aclose()


def _event_reason(event: dict) -> str:
    """ ": <code>: <message>" of an error event, scrubbed, or ""."""
    err = event.get("error")
    if not isinstance(err, dict):
        response = event.get("response")
        err = response.get("error") or response.get("incomplete_details") if isinstance(response, dict) else None
    if not isinstance(err, dict):
        return ""
    text = _safe_error_text(json.dumps({"error": err}).encode(), limit=200)
    return f": {text}" if text else ""


def create(model, config):
    return OpenAIResponses(
        model,
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
    )
