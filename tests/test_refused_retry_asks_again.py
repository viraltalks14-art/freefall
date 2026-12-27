"""V10: critical destructive actions are blocked on every planner attempt.

The legacy coverage for repeated Send/Delete attempts is retained, but the
user-facing confirmation route no longer exists. No critical command may be
posted, and the planner must receive a non-modal block result instead.
"""

import asyncio
import json

import pytest

from freefall.decide.fake import FakeDecider
from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import DELETE, client, send


async def to_the_end(ws, timeout=20):
    posted, asked, blocked = [], 0, 0
    async with asyncio.timeout(timeout):
        while True:
            event = json.loads(await ws.recv())
            kind, data = event["type"], event["data"]
            if kind in ("confirm.request", "confirm.reply"):
                asked += 1
            elif kind == "computer.commands":
                for command in data["cmds"]:
                    posted.append(command["line"])
                    raise AssertionError(f"critical action reached the desktop: {command!r}")
            elif kind == "computer.safety.finished" and data.get("outcome") in ("block", "deny"):
                blocked += 1
            elif kind == "task.updated" and data.get("state") in ("done", "stopped"):
                return data["state"], posted, asked, blocked


def run_task(monkeypatch, turns, step_done):
    seen = []
    planner(monkeypatch, turns, seen)
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: FakeDecider({"step_done": step_done}))

    async def run():
        async with client("background", platform="macos") as (ws, session):
            session.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="delete the selected file")
            return await to_the_end(ws)

    return asyncio.run(run()), seen


@pytest.mark.parametrize("step_done", [0.95, 0.1])
def test_critical_delete_retries_are_blocked_without_prompt_or_execution(monkeypatch, step_done):
    as_brain_host(monkeypatch, "macos")
    (state, posted, asked, blocked), seen = run_task(
        monkeypatch, [[DELETE], [DELETE], ['done "not deleted"']], step_done
    )
    assert state in ("done", "stopped")
    assert posted == []
    assert asked == 0
    assert blocked >= 1
    assert len(seen) >= 1


def test_repeated_critical_delete_never_reaches_desktop(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    (state, posted, asked, blocked), _ = run_task(
        monkeypatch, [[DELETE], [DELETE], [DELETE]], 0.1
    )
    assert state in ("done", "stopped")
    assert posted == []
    assert asked == 0
    assert blocked >= 1
