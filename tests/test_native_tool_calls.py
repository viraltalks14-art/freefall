import asyncio
import json

import httpx
import pytest

from freefall.providers import _http as _http_module
from freefall.agent import Agent
from freefall.providers.anthropic import AnthropicProvider, build_payload as anthropic_payload
from freefall.providers.fake import FakeProvider
from freefall.providers.gemini import GeminiProvider, build_payload as gemini_payload
from freefall.providers.openai_compatible import OpenAICompatibleProvider
from freefall.providers.openai_responses import OpenAIResponses
from freefall.plan import Plan
from freefall.toolcalls import tool_specs
from freefall.types import Message, ToolCall
from freefall.workspace import Workspace

MSGS = [Message("system", "sys"), Message("user", "hazlo")]
TOOLS = tool_specs()[:2]


def sse(events, done=True):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    if done:
        body += "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


@pytest.fixture
def mock(monkeypatch):
    seen = []

    def install(handler):
        def wrapped(request):
            seen.append(request)
            return handler(request)

        client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        monkeypatch.setattr(_http_module, "client", lambda base_url="": client)
        return seen

    return install


def collect_tools(provider, messages=MSGS):
    async def go():
        return [item async for item in provider.stream_tools(messages, tools=TOOLS)]

    return asyncio.run(go())


def test_openai_compatible_accumulates_multiple_streamed_calls(mock):
    seen = mock(
        lambda r: sse(
            [
                {"choices": [{"delta": {"content": "Voy."}}]},
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_a",
                                        "function": {"name": "list_files", "arguments": '{"path":'},
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {"index": 0, "function": {"arguments": '"."}'}},
                                    {
                                        "index": 1,
                                        "id": "call_b",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": '{"path":"nota.txt"}',
                                        },
                                    },
                                ]
                            }
                        }
                    ]
                },
            ]
        )
    )
    provider = OpenAICompatibleProvider("m", "k", "http://test/v1")
    items = collect_tools(provider)
    assert items[0] == "Voy."
    calls = [item for item in items if isinstance(item, ToolCall)]
    assert [(c.id, c.name, c.arguments) for c in calls] == [
        ("call_a", "list_files", {"path": "."}),
        ("call_b", "read_file", {"path": "nota.txt"}),
    ]
    body = json.loads(seen[0].content)
    assert body["tools"][0]["function"]["name"] == TOOLS[0].name
    assert body["tool_choice"] == "auto"


def test_openai_compatible_reports_malformed_arguments_without_executing(mock):
    mock(
        lambda r: sse(
            [
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_bad",
                                        "function": {"name": "read_file", "arguments": '{"path":'},
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        )
    )
    provider = OpenAICompatibleProvider("m", "k", "http://test/v1")
    call = next(item for item in collect_tools(provider) if isinstance(item, ToolCall))
    assert call.id == "call_bad" and call.arguments == {}
    assert "JSON" in call.error


def test_anthropic_streams_tool_use_blocks_with_ids(mock):
    seen = mock(
        lambda r: sse(
            [
                {"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "tool_use", "id": "toolu_1", "name": "list_files", "input": {}},
                },
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": '{"path":"."}'},
                },
                {"type": "content_block_stop", "index": 0},
                {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {"type": "tool_use", "id": "toolu_2", "name": "read_file", "input": {}},
                },
                {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {"type": "input_json_delta", "partial_json": '{"path":"a.txt"}'},
                },
                {"type": "content_block_stop", "index": 1},
                {"type": "message_delta", "usage": {"output_tokens": 4}},
                {"type": "message_stop"},
            ]
        )
    )
    provider = AnthropicProvider("claude", "k", "http://test")
    calls = [item for item in collect_tools(provider) if isinstance(item, ToolCall)]
    assert [(c.id, c.name, c.arguments) for c in calls] == [
        ("toolu_1", "list_files", {"path": "."}),
        ("toolu_2", "read_file", {"path": "a.txt"}),
    ]
    body = json.loads(seen[0].content)
    assert body["tools"][0]["name"] == TOOLS[0].name
    assert body["tools"][0]["input_schema"]["type"] == "object"


def test_gemini_streams_function_calls(mock):
    seen = mock(
        lambda r: sse(
            [
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "Voy."},
                                    {"functionCall": {"name": "list_files", "args": {"path": "."}}},
                                ]
                            }
                        }
                    ]
                }
            ]
        )
    )
    provider = GeminiProvider("gemini-3.1-flash", "g", "http://test")
    items = collect_tools(provider)
    assert items[0] == "Voy."
    calls = [item for item in items if isinstance(item, ToolCall)]
    assert len(calls) == 1 and calls[0].name == "list_files" and calls[0].arguments == {"path": "."}
    body = json.loads(seen[0].content)
    assert body["tools"][0]["functionDeclarations"][0]["name"] == TOOLS[0].name


def test_openai_responses_streams_function_call_arguments(mock):
    seen = mock(
        lambda r: sse(
            [
                {
                    "type": "response.output_item.added",
                    "item": {
                        "type": "function_call",
                        "id": "item_1",
                        "call_id": "call_1",
                        "name": "list_files",
                        "arguments": "",
                    },
                },
                {"type": "response.function_call_arguments.delta", "item_id": "item_1", "delta": '{"path":'},
                {"type": "response.function_call_arguments.delta", "item_id": "item_1", "delta": '"."}'},
                {"type": "response.completed", "response": {"usage": {"input_tokens": 2, "output_tokens": 1}}},
            ],
            done=False,
        )
    )
    provider = OpenAIResponses("gpt", api_key="k", base_url="http://test/v1")
    calls = [item for item in collect_tools(provider) if isinstance(item, ToolCall)]
    assert [(c.id, c.name, c.arguments) for c in calls] == [("call_1", "list_files", {"path": "."})]
    body = json.loads(seen[0].content)
    assert body["tools"][0]["name"] == TOOLS[0].name and body["tool_choice"] == "auto"


def test_native_agent_executes_multiple_calls_and_returns_results_to_the_model(tmp_path):
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "nota.txt").write_text("hola", encoding="utf-8")
    model = FakeProvider(
        script=["", "", json.dumps({"action": "verdict", "status": "verified", "evidence": "archivo leído"}) + "\n"],
        tool_scripts=[
            [
                {"id": "call_1", "name": "list_files", "arguments": {"path": "."}},
                {"id": "call_2", "name": "read_file", "arguments": {"path": "nota.txt"}},
            ],
            [{"id": "call_done", "name": "done", "arguments": {"summary": "revisado"}}],
        ],
    )

    async def window(_message):
        return {"ok": True, "elements": []}

    agent = Agent(model, window, tmp_path / "history.jsonl", workspace=Workspace(tmp_path / "ws"))
    assert asyncio.run(agent.run("revisa los archivos del proyecto")) == ("Completado y verificado", "archivo leído")
    second = model.calls[1]["messages"]
    assert any(m.role == "assistant" and [c.id for c in m.tool_calls] == ["call_1", "call_2"] for m in second)
    results = [m for m in second if m.role == "tool"]
    assert [m.tool_call_id for m in results] == ["call_1", "call_2"]
    assert "nota.txt" in results[0].content and "hola" in results[1].content


def test_native_tool_refusal_falls_back_to_text_actions(tmp_path):
    class Refusing(FakeProvider):
        def __init__(self):
            super().__init__(script=['{"action":"reply","text":"texto funciona"}\n'])
            self.supports_tools = True

        async def stream_tools(self, *args, **kwargs):
            raise RuntimeError("tools unsupported")
            yield  # pragma: no cover

    async def window(_message):
        return {"ok": True, "elements": []}

    agent = Agent(Refusing(), window, tmp_path / "history.jsonl")
    assert asyncio.run(agent.run("responde algo")) == ("Respuesta", "texto funciona")
    assert agent.native_enabled is False


def test_native_prose_without_a_call_falls_back_to_text_actions(tmp_path):
    class ProseOnly(FakeProvider):
        def __init__(self):
            super().__init__(script=['{"action":"reply","text":"texto funciona"}\n'])
            self.supports_tools = True

        async def stream_tools(self, *args, **kwargs):
            yield "No voy a usar herramientas."

    async def window(_message):
        return {"ok": True, "elements": []}

    agent = Agent(ProseOnly(), window, tmp_path / "history.jsonl")
    assert asyncio.run(agent.run("responde algo")) == ("Respuesta", "texto funciona")
    assert agent.native_enabled is False


def test_auto_verification_runs_when_every_plan_step_is_done(tmp_path):
    plan = Plan(tmp_path / "tasks.json")
    plan.begin("prepara el informe")
    plan.set("a||crear el informe", "prepara el informe", "el informe existe")
    plan.update("a", "done", "creado", True)
    model = FakeProvider(
        script=["", json.dumps({"action": "verdict", "status": "verified", "evidence": "el archivo existe"}) + "\n"]
    )

    async def window(_message):
        return {"ok": True, "elements": []}

    agent = Agent(model, window, tmp_path / "history.jsonl", plan=plan)
    assert asyncio.run(agent.run("prepara el informe")) == ("Completado y verificado", "el archivo existe")


def test_partial_verification_adds_a_continuation_step_then_can_finish(tmp_path):
    plan = Plan(tmp_path / "tasks.json")
    plan.begin("prepara el informe")
    plan.set("a||crear el informe", "prepara el informe", "el informe existe")
    plan.update("a", "done", "creado", True)
    model = FakeProvider(
        script=[
            "",
            json.dumps({"action": "verdict", "status": "partial", "evidence": "falta guardar el informe"}) + "\n",
            json.dumps(
                [
                    {"action": "write_file", "path": "informe.txt", "content": "hola"},
                    {"action": "step", "id": "fix1", "status": "done", "evidence": "informe.txt escrito"},
                ]
            )
            + "\n",
            json.dumps({"action": "verdict", "status": "verified", "evidence": "informe.txt existe"}) + "\n",
        ]
    )

    async def window(_message):
        return {"ok": True, "elements": []}

    agent = Agent(model, window, tmp_path / "history.jsonl", plan=plan, workspace=Workspace(tmp_path))
    status, evidence = asyncio.run(agent.run("prepara el informe"))
    assert status == "Completado y verificado"
    assert "archivo verificado" in evidence and "informe.txt" in evidence
    assert "fix1" in plan.data["steps"] and plan.data["steps"]["fix1"]["status"] == "done"


def test_plan_continuation_is_bounded_and_visible():
    plan = Plan()
    plan.begin("objetivo")
    plan.set("a||hacer", "objetivo")
    plan.update("a", "done", "hecho", True)
    assert plan.pending() == []
    plan.continuation("falta comprobar la salida")
    assert "fix1" in plan.render()
    assert plan.pending() == ["fix1"]
    plan.set("a||hacer", "objetivo")
    assert "fix1" in plan.pending(), "a rewritten plan must keep the verification continuation"


def test_malformed_native_arguments_are_reported_without_executing(tmp_path):
    model = FakeProvider(
        script=["", ""],
        tool_scripts=[
            [{"id": "call_bad", "name": "read_file", "arguments": '{"path":'}],
            [{"id": "call_reply", "name": "reply", "arguments": {"text": "corregido"}}],
        ],
    )

    async def window(_message):
        return {"ok": True, "elements": []}

    agent = Agent(model, window, tmp_path / "history.jsonl", workspace=Workspace(tmp_path))
    assert asyncio.run(agent.run("lee el archivo")) == ("Respuesta", "corregido")
    second = model.calls[1]["messages"]
    result = next(m for m in second if m.role == "tool")
    assert result.tool_call_id == "call_bad" and "argumentos inválidos" in result.content


def test_providers_merge_consecutive_tool_results():
    calls = [
        ToolCall("call_a", "list_files", {"path": "."}),
        ToolCall("call_b", "read_file", {"path": "README.md"}),
    ]
    history = [
        Message("user", "revisa"),
        Message("assistant", "", tool_calls=calls),
        Message("tool", "a", tool_call_id="call_a", name="list_files"),
        Message("tool", "b", tool_call_id="call_b", name="read_file"),
    ]
    anthropic = anthropic_payload("claude", history, [], 100, TOOLS)
    assert len(anthropic["messages"]) == 3
    assert [block["type"] for block in anthropic["messages"][2]["content"]] == ["tool_result", "tool_result"]
    gemini = gemini_payload(history, [], 100, None, TOOLS)
    assert len(gemini["contents"]) == 3
    assert [part["functionResponse"]["name"] for part in gemini["contents"][2]["parts"]] == [
        "list_files",
        "read_file",
    ]
