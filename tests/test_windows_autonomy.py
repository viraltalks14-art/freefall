"""Real Windows execution through the autonomous objective runner.

The planner is scripted so this test is deterministic, but every tool call is
real: the file is written on NTFS, PowerShell runs as the current user, and the
completion verdict comes from the file on disk, not from the model.
"""

from __future__ import annotations

import asyncio
import json
import sys

import pytest

from freefall.agent import Agent
from freefall.job_runner import COMPLETED, ObjectiveRunner
from freefall.jobs import JobRunner
from freefall.journal import Journal
from freefall.plan import Plan
from freefall.workspace import Workspace

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="runs native PowerShell on Windows")


class ScriptedPlanner:
    def __init__(self):
        self.calls = 0

    async def stream(self, messages, images=()):
        self.calls += 1
        if self.calls > 1:
            yield json.dumps({"action": "reply", "text": "hecho"}) + "\n"
            return
        yield json.dumps({"action": "write_file", "path": "proyecto/nota.txt", "content": "hola"}) + "\n"
        yield (
            json.dumps(
                {
                    "action": "run",
                    "command": "Get-Content -Raw -LiteralPath 'nota.txt'",
                    "folder": "proyecto",
                }
            )
            + "\n"
        )
        yield json.dumps({"action": "done", "summary": "nota creada"}) + "\n"


def test_native_powershell_and_an_objective_verify_real_files(tmp_path):
    workspace = Workspace(tmp_path / "ws", native=True)
    ok, output = workspace.run("Write-Output 'hola desde powershell'", timeout=30)
    assert ok, output
    assert "hola desde powershell" in output

    runner = None

    def factory(job):
        folder = runner.job_dir(job.id)
        return Agent(
            ScriptedPlanner(),
            _window,
            folder / "history.jsonl",
            workspace=workspace,
            plan=Plan(folder / "tasks.json"),
            jobs=JobRunner(workspace, folder / "jobs.json", poll=0.01),
            journal=Journal(folder / "journal.json"),
            active=lambda: runner.active(job),
        )

    runner = ObjectiveRunner(tmp_path / "objectives.json", factory, poll=0.01)

    async def go():
        job = await runner.start("crea `proyecto/nota.txt` con el texto hola y compruébalo")
        await runner.wait(job.id, 10)
        return job

    job = asyncio.run(go())
    assert job.status == COMPLETED, (job.status, job.error, job.note)
    assert job.evidence
    assert "nota.txt" in job.evidence
    assert (workspace.root / "proyecto/nota.txt").read_text("utf-8") == "hola"
    assert any('"action": "run"' in entry["action"] for entry in job.checkpoints)


async def _window(_message):
    return {"ok": True, "elements": []}
