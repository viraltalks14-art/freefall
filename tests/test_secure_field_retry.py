"""V10: protected credential fields are blocked without a prompt or retry.

These regression tests preserve the important security guarantees from the old
interactive retry flow: no secret is typed into a protected field, no secret is
written to logs, typed-line state is restored, and dependent actions do not run.
"""

import asyncio
import io
import json
from contextlib import asynccontextmanager

import pytest

from freefall import typed_text
from freefall.act.executor import ExecResult, Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain.loop import Brain, BrainConfig, Printer
from freefall.capture.ring import FrameRing
from freefall.clock import ActionTiming, SessionClock
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.server import Hub
from freefall.telemetry import Telemetry
from freefall.types import Frame

from brain_host import as_brain_host
from test_server import ack, frame, send, until
from ws_test_server import socket_dir, ws_connection

PLATFORMS = ("macos", "windows", "linux")
_runner: asyncio.Runner | None = None


@pytest.fixture(autouse=True)
def _one_loop_per_test():
    global _runner
    with asyncio.Runner() as _runner:
        yield
    _runner = None


def run(coro):
    return _runner.run(coro)


@asynccontextmanager
async def _client(platform: str, monkeypatch):
    as_brain_host(monkeypatch, platform)
    hub = Hub(Config(provider="fake", decider="fake", stt="fake:search", confirmations=False))
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(
                ws,
                "session.create",
                mode="background",
                modes=["dry-run", "background", "drive"],
                target_app="FixtureApp",
                platform=platform,
                confirmations=False,
            )
            await until(ws, "session.created")
            await ws.send(frame())
            await send(ws, "media.frame.meta", seq=17, display=7)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            yield ws, s


async def _quiet(ws, seen: list[dict], wait: float = 0.15) -> None:
    while True:
        try:
            raw = await asyncio.wait_for(ws.recv(), wait)
        except TimeoutError:
            return
        seen.append(json.loads(raw))


def _commands(events: list[dict]) -> list[dict]:
    return [c for event in events if event["type"] == "computer.commands" for c in event["data"]["cmds"]]


def _assert_no_confirmation(events: list[dict]) -> None:
    assert not [e for e in events if e["type"] in ("confirm.request", "confirm.reply")]


@pytest.mark.parametrize("platform", PLATFORMS)
def test_secure_field_blocks_without_prompt_retry_or_secret_leak(monkeypatch, platform):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')

    async def go():
        async with _client(platform, monkeypatch) as (ws, session):
            secret = "hunter2"
            session.typed_line.text = "previous text"
            seen: list[dict] = []
            work = asyncio.create_task(session.call("act", lines=[f'type "{secret}"', "press return"]))
            first = (await until(ws, "computer.commands"))["cmds"][0]
            seen.append({"type": "computer.commands", "data": {"cmds": [first]}})
            assert first["line"] == f'type "{secret}"'
            assert "confirmed" not in first
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=first["cmd_id"], at=1, ok=False, error="secure_field")],
            )
            result = await work
            await _quiet(ws, seen)
            assert result
            assert len(_commands(seen)) == 1, _commands(seen)
            _assert_no_confirmation(seen)
            assert session.typed_line.text == "previous text"
            assert secret not in session.typed_line.text

    run(go())


def test_element_type_secure_field_does_not_create_retry_preview(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')

    async def go():
        async with _client("macos", monkeypatch) as (ws, session):
            session.typed_line.text = "previous text"
            await send(
                ws,
                "ax.elements",
                table="t1",
                frame_seq=17,
                frame=[128, 96],
                elements=[dict(n=1, role="AXTextField", title="Notes", x=4, y=10, w=80, h=16)],
            )
            await asyncio.sleep(0.05)
            seen: list[dict] = []
            work = asyncio.create_task(session.call("act", lines=['type #1 "hunter2"']))
            first = (await until(ws, "computer.commands"))["cmds"][0]
            seen.append({"type": "computer.commands", "data": {"cmds": [first]}})
            assert first.get("target") is not None
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=first["cmd_id"], at=1, ok=False, error="secure_field")],
            )
            result = await work
            await _quiet(ws, seen)
            assert result
            assert len(_commands(seen)) == 1
            _assert_no_confirmation(seen)
            assert session.typed_line.text == "previous text"

    run(go())


def test_ax_focus_fallback_stops_when_normal_focus_is_secure(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')
    secret = "Tr0ub4dor&3-horse"

    async def go():
        async with _client("macos", monkeypatch) as (ws, session):
            session.typed_line.text = "previous text"
            await send(
                ws,
                "ax.elements",
                table="t1",
                frame_seq=17,
                frame=[128, 96],
                elements=[dict(n=1, role="AXTextField", title="Search", x=4, y=10, w=80, h=16)],
            )
            await asyncio.sleep(0.05)
            seen: list[dict] = []
            work = asyncio.create_task(session.call("act", lines=[f'type #1 "{secret}"', "press return"]))
            first = (await until(ws, "computer.commands"))["cmds"][0]
            seen.append({"type": "computer.commands", "data": {"cmds": [first]}})
            assert first.get("ax_only") is True
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=first["cmd_id"], at=1, ok=False, error="ax_focus_failed")],
            )
            second = (await until(ws, "computer.commands"))["cmds"][0]
            seen.append({"type": "computer.commands", "data": {"cmds": [second]}})
            assert second["cmd_id"] != first["cmd_id"]
            assert "ax_only" not in second
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=second["cmd_id"], at=1, ok=False, error="secure_field")],
            )
            result = await work
            await _quiet(ws, seen)
            assert result
            assert len(_commands(seen)) == 2  # no retry into the credential field or Return
            _assert_no_confirmation(seen)
            assert session.typed_line.text == "previous text"
            assert secret not in session.typed_line.text

    run(go())


def test_brain_secure_field_is_blocked_once_and_secret_is_redacted(tmp_path, monkeypatch):
    as_brain_host(monkeypatch, "macos")
    typed_text.forget_all()
    secret = "P@ssw0rd-secret99"
    buf = io.StringIO()
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 128, 96, clock.now(), display=0))
    killswitch = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 1.0})
    asked: list[str] = []

    async def confirm(_cmd, verdict):
        asked.append(verdict.reason)
        return True

    class SecureOnceExecutor(Executor):
        def __init__(self):
            super().__init__(DryRunBackend(), clock)
            self.calls = 0

        async def execute(self, cmd, frame):
            self.calls += 1
            return ExecResult(cmd, error="secure_field")

    telemetry = Telemetry(tmp_path, clock, session_id="t")
    gate = SafetyGate(decider, platform="macos", live=True, confirm=confirm, confirmations=False)
    gate.typed_line = "previous text"
    executor = SecureOnceExecutor()
    brain = Brain(
        provider=FakeProvider(script='done "x"\n'),
        decider=decider,
        ring=ring,
        executor=executor,
        gate=gate,
        clock=clock,
        killswitch=killswitch,
        config=BrainConfig(max_turns=1, platform="macos", dry_run=False),
        printer=Printer(clock, buf),
        telemetry=telemetry,
    )
    brain.task = "fill the form"
    command = parse_line(f'type "{secret}"')
    frame_now = ring.newest()
    timing = ActionTiming(1, 1, command.raw, frame_now.t, frame_now.t, frame_now.t, frame_now.t, frame_now.t)
    run(brain._dispatch(command, timing, frame_now))
    telemetry.close()

    output = buf.getvalue()
    run_log = (tmp_path / "t.jsonl").read_text()
    assert executor.calls == 1
    assert asked == []  # no callback is invoked in V10
    assert gate.typed_line == "previous text"
    assert secret not in output and secret not in run_log
    assert f"[typed {len(secret)} chars: password]" in output
    assert "secure_field_blocked" in run_log
    assert "secure_field_ask" not in run_log


def test_two_sensitive_lines_stop_after_first_without_prompt(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')

    async def go():
        async with _client("macos", monkeypatch) as (ws, session):
            seen: list[dict] = []
            work = asyncio.create_task(session.call("act", lines=['type "hunter2"', 'type "hunter3"']))
            first = (await until(ws, "computer.commands"))["cmds"][0]
            seen.append({"type": "computer.commands", "data": {"cmds": [first]}})
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=first["cmd_id"], at=1, ok=False, error="secure_field")],
            )
            result = await work
            await _quiet(ws, seen)
            assert result
            assert len(_commands(seen)) == 1
            _assert_no_confirmation(seen)

    run(go())
