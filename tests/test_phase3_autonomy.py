"""Phase 3: persistent plans, recovery, task isolation and real evidence."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from freefall import recovery
from freefall.job_runner import COMPLETED, ObjectiveRunner, plan_snapshot
from freefall.plan import Plan
from freefall.verification import verify
from freefall.workspace import Workspace


class RecordingExecutor:
    def __init__(self, name, *, delay=0.0, result=("Completado y verificado", "hecho")):
        self.name = name
        self.delay = delay
        self.result = result
        self.on_progress = None
        self.calls = []

    async def run(self, objective, *, task_id="", retry=False):
        self.calls.append({"task_id": task_id, "retry": retry})
        if self.on_progress:
            self.on_progress(
                {
                    "kind": "tool",
                    "action": f'{{"action":"run","command":"{self.name}"}}',
                    "outcome": "ok",
                    "detail": f"paso {self.name}",
                    "phase": "executed",
                }
            )
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.result


def test_plan_snapshot_keeps_pending_completed_and_current(tmp_path):
    plan = Plan(tmp_path / "tasks.json")
    plan.set("a||inspeccionar\nb|a|crear informe\nc|b|verificar", "prepara el informe")
    plan.update("a", "done", "inspección hecha", True)
    snap = plan_snapshot(plan)
    assert snap["goal"] == "prepara el informe"
    assert snap["completed"] == ["a"]
    assert snap["pending"] == ["b", "c"]
    assert snap["current"] == "b"
    assert snap["steps"][1]["evidence"] == ""


def test_objective_job_persists_its_plan_and_recovery_context(tmp_path):
    path = tmp_path / "objectives.json"
    executor = RecordingExecutor("prepare", result=("Error", "ruta no encontrada"))
    runner = ObjectiveRunner(path, lambda _job: executor, poll=0.01)

    async def go():
        job = await runner.start("prepara el informe", max_attempts=2)
        await runner.wait(job.id, 5)
        assert job.status == "failed"
        assert runner.recovery_context(job)
        await runner.retry(job.id)
        await runner.wait(job.id, 5)
        return runner.get(job.id)

    job = asyncio.run(go())
    assert job.attempt == 2
    assert job.recovery and "ruta no encontrada" in job.recovery[0]["error"]
    loaded = ObjectiveRunner(path, lambda _job: executor)
    assert loaded.get(job.id).recovery[0]["error"] == job.recovery[0]["error"]


def test_a_job_plan_snapshot_survives_a_reload(tmp_path):
    path = tmp_path / "objectives.json"

    class PlannedExecutor(RecordingExecutor):
        def __init__(self):
            super().__init__("plan")
            self.steps = Plan(tmp_path / "executor-tasks.json")
            self.steps.set("a||inspeccionar\nb|a|crear", "objetivo")
            self.steps.update("a", "done", "visto", True)

    runner = ObjectiveRunner(path, lambda _job: PlannedExecutor(), poll=0.01)

    async def go():
        job = await runner.start("objetivo")
        await runner.wait(job.id, 5)
        return job

    job = asyncio.run(go())
    assert job.plan["completed"] == ["a"]
    assert job.plan["current"] == "b"
    loaded = ObjectiveRunner(path, lambda _job: PlannedExecutor())
    assert loaded.get(job.id).plan["current"] == "b"
    assert loaded.get(job.id).plan["steps"][0]["evidence"] == "visto"


def test_events_are_kept_for_the_task_that_owns_them(tmp_path):
    executors = []

    def factory(job):
        executor = RecordingExecutor(job.id, delay=0.1)
        executors.append(executor)
        return executor

    runner = ObjectiveRunner(tmp_path / "objectives.json", factory, poll=0.01)

    async def go():
        first = await runner.start("primero", task_id="task-a")
        second = await runner.start("segundo", task_id="task-b")
        await asyncio.sleep(0.03)
        a_events = runner.poll_events(task_id="task-a")
        b_events = runner.poll_events(task_id="task-b")
        await runner.wait(first.id, 5)
        await runner.wait(second.id, 5)
        return first, second, a_events, b_events

    first, second, a_events, b_events = asyncio.run(go())
    assert first.status == COMPLETED and second.status == COMPLETED
    assert a_events and all(event["id"] == first.id for event in a_events)
    assert b_events and all(event["id"] == second.id for event in b_events)


def test_cancelling_one_job_does_not_cancel_another(tmp_path):
    executors = []

    def factory(job):
        executor = RecordingExecutor(job.id, delay=0.2)
        executors.append(executor)
        return executor

    runner = ObjectiveRunner(tmp_path / "objectives.json", factory, poll=0.01)

    async def go():
        first = await runner.start("primero")
        second = await runner.start("segundo")
        await asyncio.sleep(0.03)
        await runner.cancel(first.id, seconds=2)
        await runner.wait(second.id, 5)
        return first, second

    first, second = asyncio.run(go())
    assert first.status == "cancelled"
    assert second.status == COMPLETED


def test_failed_step_keeps_its_error_when_reopened(tmp_path):
    plan = Plan(tmp_path / "tasks.json")
    plan.set("a||copiar archivo", "objetivo")
    for _ in range(3):
        plan.update("a", "failed", "permiso denegado", False)
    assert plan.data["steps"]["a"]["status"] == "blocked"
    assert "permiso denegado" in plan.data["steps"]["a"]["error"]
    plan.unblock("permiso denegado; usar una ruta permitida")
    assert plan.data["steps"]["a"]["status"] == "pending"
    assert "ruta permitida" in plan.data["steps"]["a"]["evidence"]
    assert "permiso denegado" in plan.render()


@pytest.mark.parametrize(
    "detail,kind",
    [
        ("timed out waiting for the server", "transient"),
        ("Access is denied", "permission"),
        ("no existe la ruta", "assumption"),
        ("unknown tool foo", "tool"),
        ("captcha required", "blocker"),
        ("no space left on device", "resource"),
        ("[WinError 5] Access is denied", "permission"),
        ("The system cannot find the path specified", "assumption"),
        ("'foo' is not recognized as an internal or external command", "tool"),
    ],
)
def test_failure_is_classified_for_recovery(detail, kind):
    assert recovery.classify_failure(detail) == kind
    assert recovery.retry_unchanged(kind) == (kind == "transient")
    assert recovery.advice(kind)


def test_a_created_file_is_verified_from_disk(tmp_path):
    workspace = Workspace(tmp_path)
    workspace.write_file("informe.txt", "resultado")
    verdict = verify("crea el archivo `informe.txt`", workspace, started=time.time() - 10)
    assert verdict is not None and verdict.ok is True
    assert "informe.txt" in verdict.evidence


def test_a_missing_file_is_not_reported_as_success(tmp_path):
    workspace = Workspace(tmp_path)
    verdict = verify("crea el archivo `falta.txt`", workspace, started=time.time() - 10)
    assert verdict is not None and verdict.ok is False
    assert "no existe" in verdict.evidence


def test_storage_recovery_needs_a_real_increase(tmp_path):
    import shutil

    workspace = Workspace(tmp_path)
    after = shutil.disk_usage(workspace.root).free
    verified = verify("libera espacio en el disco", workspace, before_free=after - 2 * 1024 * 1024)
    assert verified is not None and verified.ok is True
    unproven = verify("libera espacio en el disco", workspace, before_free=after)
    assert unproven is not None and unproven.ok is None


def test_configuration_is_checked_as_json(tmp_path):
    workspace = Workspace(tmp_path)
    workspace.write_file("config.json", '{"tema": "oscuro"}')
    verdict = verify("configura `config.json` con el tema oscuro", workspace)
    assert verdict is not None and verdict.ok is True


def test_install_is_checked_against_available_apps(monkeypatch):
    import freefall.verification as verification

    monkeypatch.setattr(verification.shutil, "which", lambda name: "/usr/bin/ffmpeg" if "ffmpeg" in name else None)
    verdict = verify("instala ffmpeg para convertir vídeo", Workspace(Path("/tmp")))
    assert verdict is not None and verdict.ok is True
    assert "ffmpeg" in verdict.evidence


def test_command_job_notices_are_task_scoped(tmp_path):
    from freefall.jobs import Job, JobRunner

    runner = JobRunner(None, None)
    first = Job(id="ja", command="echo a", folder=".", task_id="task-a")
    second = Job(id="jb", command="echo b", folder=".", task_id="task-b")
    runner._event("progress", first, "aviso A")
    runner._event("progress", second, "aviso B")
    a = runner.poll_events(task_id="task-a")
    b = runner.poll_events(task_id="task-b")
    assert [event["text"] for event in a] == ["aviso A"]
    assert [event["text"] for event in b] == ["aviso B"]


def test_interrupted_jobs_are_restored_within_the_retry_bound(tmp_path):
    path = tmp_path / "objectives.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "jobs": [
                    {
                        "id": "orestore",
                        "objective": "termina el informe",
                        "status": "running",
                        "created": time.time() - 30,
                        "started": time.time() - 20,
                        "task_id": "task-r",
                        "attempt": 1,
                        "max_attempts": 2,
                        "plan": {
                            "goal": "termina el informe",
                            "steps": [{"id": "a", "what": "escribir", "status": "pending", "deps": []}],
                        },
                    }
                ],
            }
        )
    )
    executor = RecordingExecutor("restore")
    runner = ObjectiveRunner(path, lambda _job: executor, poll=0.01)

    async def go():
        resumed = await runner.resume_interrupted()
        assert len(resumed) == 1
        await runner.wait(resumed[0].id, 5)
        return runner.get("orestore")

    job = asyncio.run(go())
    assert job.status == COMPLETED
    assert job.attempt == 2
    assert job.plan["current"] == "a"


def test_nontransient_failed_actions_are_not_repeated(tmp_path):
    class Failing(RecordingExecutor):
        async def run(self, objective, *, task_id="", retry=False):
            if self.on_progress:
                self.on_progress(
                    {
                        "kind": "tool",
                        "action": '{"action":"run","command":"locked"}',
                        "outcome": "FALLO",
                        "phase": "failed",
                        "detail": "permiso denegado",
                    }
                )
            return await super().run(objective, task_id=task_id, retry=retry)

    failing = Failing("failed", result=("Error", "permiso denegado"))
    runner = ObjectiveRunner(tmp_path / "objectives.json", lambda _job: failing, poll=0.01)

    async def go():
        job = await runner.start("usa la carpeta bloqueada", max_attempts=2)
        await runner.wait(job.id, 5)
        return job

    job = asyncio.run(go())
    assert runner.failed_actions(job) == ['{"action":"run","command":"locked"}']
    assert "permiso denegado" in runner.recovery_context(job)


def test_cancellation_is_checked_before_a_tool_executes(tmp_path):
    from freefall.agent import Agent

    workspace = Workspace(tmp_path)

    async def window(_message):
        return {"ok": True}

    class Model:
        async def stream(self, messages, images=()):
            return
            yield

    agent = Agent(Model(), window, workspace=workspace, active=lambda: False)
    outcome, text = asyncio.run(agent.local({"action": "write_file", "path": "no.txt", "content": "x"}, False))
    assert outcome == "fail" and "detenido" in text
    assert not (tmp_path / "no.txt").exists()


def test_change_notifications_can_snapshot_without_deadlock(tmp_path):
    runner = ObjectiveRunner(tmp_path / "objectives.json", lambda _job: RecordingExecutor("ok"), poll=0.01)
    seen = []
    runner.on_change = lambda: seen.append(runner.snapshot())

    async def go():
        job = await runner.start("trabajo")
        await runner.wait(job.id, 5)

    asyncio.run(go())
    assert seen and any(item and item[0]["id"] for item in seen)


def test_midflight_plan_is_visible_and_survives_cancellation(tmp_path):
    path = tmp_path / "objectives.json"

    class Slow(RecordingExecutor):
        def __init__(self):
            super().__init__("slow", delay=1.0)
            self.steps = Plan(tmp_path / "mid-tasks.json")
            self.steps.set("a||inspeccionar\nb|a|actuar", "objetivo parcial")
            self.steps.update("a", "done", "parcial", True)

    runner = ObjectiveRunner(path, lambda _job: Slow(), poll=0.01)

    async def go():
        job = await runner.start("objetivo parcial")
        await asyncio.sleep(0.05)
        snap = runner.snapshot()[0]
        await runner.cancel(job.id, seconds=2)
        return job, snap

    job, snap = asyncio.run(go())
    assert snap["plan"]["completed"] == ["a"]
    assert snap["current"] == "b"
    loaded = ObjectiveRunner(path, lambda _job: Slow())
    assert loaded.get(job.id).plan["current"] == "b"


def test_completed_requires_real_evidence(tmp_path):
    runner = ObjectiveRunner(
        tmp_path / "objectives.json", lambda _job: RecordingExecutor("ok", result=("Completado y verificado", ""))
    )

    async def go():
        job = await runner.start("trabajo")
        await runner.wait(job.id, 5)
        return runner.get(job.id)

    job = asyncio.run(go())
    assert job.status != COMPLETED
    assert "evidencia" in (job.note or job.error).lower()


def test_an_absolute_path_outside_the_workspace_is_not_verified(tmp_path):
    outside = tmp_path.parent / "freefall-outside.txt"
    outside.write_text("no debe leerse", encoding="utf-8")
    workspace = Workspace(tmp_path / "workspace")
    verdict = verify(f"verifica el archivo `{outside}`", workspace, started=time.time() - 10)
    assert verdict is None or verdict.ok is not True
