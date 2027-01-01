"""Persistent autonomous objective jobs: lifecycle, recovery and evidence."""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from freefall.actions import validate
from freefall.job_runner import (
    CANCELLED,
    COMPLETED,
    EXECUTED,
    FAILED,
    INTERRUPTED,
    ObjectiveRunner,
    RUNNING,
)
from freefall import policy


class FakeExecutor:
    def __init__(self, result=("Completado y verificado", "el archivo existe"), delay=0.0, on_run=None):
        self.result = result
        self.delay = delay
        self.on_run = on_run
        self.on_progress = None
        self.calls = []

    async def run(self, objective, *, task_id="", retry=False):
        self.calls.append({"objective": objective, "task_id": task_id, "retry": retry})
        if self.on_progress:
            self.on_progress(
                {
                    "kind": "tool",
                    "action": '{"action": "write_file", "path": "nota.txt"}',
                    "outcome": "ok",
                    "detail": "nota.txt escrito",
                    "phase": "executed",
                }
            )
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.on_run:
            return await self.on_run()
        return self.result


def runner_for(path, executor):
    return ObjectiveRunner(path, lambda _job: executor, poll=0.01)


def test_an_objective_runs_in_the_background_and_completes_with_evidence(tmp_path):
    executor = FakeExecutor()
    runner = runner_for(tmp_path / "objectives.json", executor)

    async def go():
        job = await runner.start("libera espacio sin borrar documentos", "limpieza")
        assert job.status == RUNNING
        text = await runner.wait(job.id, 5)
        return job, text

    job, text = asyncio.run(go())
    assert job.status == COMPLETED
    assert "completado y verificado" in text
    assert job.evidence == "el archivo existe"
    assert job.checkpoints and job.checkpoints[0]["detail"] == "nota.txt escrito"
    assert executor.calls[0]["task_id"] == job.task_id
    assert json.loads((tmp_path / "objectives.json").read_text())["jobs"][0]["status"] == COMPLETED


def test_a_broken_plan_cannot_leave_an_objective_running(tmp_path):
    class BrokenPlan(FakeExecutor):
        @property
        def steps(self):
            raise RuntimeError("plan corrupto")

    runner = runner_for(tmp_path / "objectives.json", BrokenPlan())

    async def go():
        job = await runner.start("prepara el informe")
        await runner.wait(job.id, 5)
        return job

    job = asyncio.run(go())
    assert job.status == COMPLETED
    assert not runner.running()


def test_retry_checkpoints_keep_their_attempt_label(tmp_path):
    runner = runner_for(tmp_path / "objectives.json", FakeExecutor(result=("Error", "fallo simulado")))

    async def go():
        job = await runner.start("prepara el informe")
        await runner.wait(job.id, 5)
        assert job.status == FAILED
        job = await runner.retry(job.id)
        await runner.wait(job.id, 5)
        return job

    job = asyncio.run(go())
    assert job.attempt == 2
    assert {entry["attempt"] for entry in job.checkpoints} == {1, 2}
    assert "[i2 " in runner.output(job.id)


def test_a_completed_objective_survives_a_reload(tmp_path):
    path = tmp_path / "objectives.json"
    runner = runner_for(path, FakeExecutor())

    async def go():
        job = await runner.start("prepara el informe")
        await runner.wait(job.id, 5)
        return job

    job = asyncio.run(go())
    loaded = ObjectiveRunner(path, lambda _job: FakeExecutor())
    assert loaded.get(job.id).status == COMPLETED
    assert loaded.get(job.id).evidence == "el archivo existe"


def test_a_running_objective_is_interrupted_after_a_restart_and_can_resume(tmp_path):
    path = tmp_path / "objectives.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "jobs": [
                    {
                        "id": "ointerrupted",
                        "objective": "termina la instalación",
                        "name": "instalación",
                        "status": "running",
                        "created": time.time() - 60,
                        "started": time.time() - 30,
                        "task_id": "task-1",
                        "attempt": 1,
                        "max_attempts": 3,
                        "checkpoints": [
                            {
                                "at": time.time() - 20,
                                "kind": "tool",
                                "action": "run",
                                "outcome": "ok",
                                "phase": "executed",
                                "detail": "mitad",
                            }
                        ],
                    }
                ],
            }
        )
    )
    executor = FakeExecutor()
    runner = runner_for(path, executor)
    job = runner.get("ointerrupted")
    assert job.status == INTERRUPTED
    assert "reinició" in job.note
    assert job.checkpoints[0]["detail"] == "mitad"

    async def go():
        resumed = await runner.retry(job.id)
        assert resumed.attempt == 2
        await runner.wait(job.id, 5)
        return runner.get(job.id)

    resumed = asyncio.run(go())
    assert resumed.status == COMPLETED
    assert resumed.evidence == "el archivo existe"
    assert executor.calls[0]["retry"] is True


def test_an_unverified_result_is_executed_not_completed(tmp_path):
    executor = FakeExecutor(("Completado parcialmente", "falta comprobar el archivo"))
    runner = runner_for(tmp_path / "objectives.json", executor)

    async def go():
        job = await runner.start("prepara el informe")
        await runner.wait(job.id, 5)
        return job

    job = asyncio.run(go())
    assert job.status == EXECUTED
    assert job.evidence == ""
    assert "sin verificación" in job.note


def test_a_failed_objective_is_retryable_with_a_bound(tmp_path):
    executor = FakeExecutor(("Error", "proveedor sin conexión"))
    runner = runner_for(tmp_path / "objectives.json", executor)

    async def go():
        job = await runner.start("investiga el disco", max_attempts=2)
        await runner.wait(job.id, 5)
        assert job.status == FAILED
        await runner.retry(job.id)
        await runner.wait(job.id, 5)
        assert runner.get(job.id).status == FAILED
        with pytest.raises(ValueError, match="alcanzó 2 intentos"):
            await runner.retry(job.id)
        return runner.get(job.id)

    job = asyncio.run(go())
    assert job.attempt == 2


def test_cancelling_an_objective_stops_its_task(tmp_path):
    executor = FakeExecutor(delay=30)
    runner = runner_for(tmp_path / "objectives.json", executor)

    async def go():
        job = await runner.start("escanea el disco")
        await asyncio.sleep(0.05)
        text = await runner.cancel(job.id, seconds=2)
        return job, text

    job, text = asyncio.run(go())
    assert job.status == CANCELLED
    assert "cancelado" in text


def test_multiple_objectives_run_concurrently(tmp_path):
    executors = []

    def factory(job):
        executor = FakeExecutor(delay=0.15)
        executors.append(executor)
        return executor

    runner = ObjectiveRunner(tmp_path / "objectives.json", factory, poll=0.01)

    async def go():
        first = await runner.start("primero")
        second = await runner.start("segundo")
        assert len(runner.running()) == 2
        await runner.wait(first.id, 5)
        await runner.wait(second.id, 5)
        return first, second

    first, second = asyncio.run(go())
    assert first.status == COMPLETED and second.status == COMPLETED
    assert len(executors) == 2


def test_objective_actions_validate_and_respect_the_hostile_content_rule():
    assert validate({"action": "objective_start", "objective": "limpia el disco"}) is None
    assert validate({"action": "objective_start", "objective": ""})
    assert validate({"action": "objective_start", "objective": "x", "max_attempts": 4})
    assert validate({"action": "objective_wait", "id": "o1", "seconds": 61})
    assert validate({"action": "objective_status", "id": "../x"})
    allowed = {"action": "objective_start", "objective": "limpia el disco"}
    assert policy.decide_local(allowed).outcome == policy.ALLOW
    assert policy.decide_local(allowed, tainted=True).outcome == policy.BLOCK


def test_agent_starts_an_objective_and_can_inspect_its_verified_result(tmp_path):
    from freefall.agent import Agent

    executor = FakeExecutor()
    runner = runner_for(tmp_path / "objectives.json", executor)
    sent = []

    async def window(message):
        sent.append(message)
        return {"ok": True, "elements": []}

    class Model:
        async def stream(self, messages, images=()):
            return
            yield

    agent = Agent(Model(), window, objectives=runner, active=lambda: True)

    async def go():
        outcome, text = await agent.local(
            {"action": "objective_start", "objective": "libera espacio sin borrar documentos"}, False, "limpia"
        )
        assert outcome == policy.ALLOW and "iniciado" in text
        job = runner.running()[0]
        await runner.wait(job.id, 5)
        return job

    job = asyncio.run(go())
    assert job.status == COMPLETED
    assert "evidencia verificada" in runner.status(job.id)
    assert any(message.get("type") == "notice" for message in sent)


def test_objective_runner_drives_a_real_agent_and_persists_its_state(tmp_path):
    from freefall.agent import Agent
    from freefall.jobs import JobRunner
    from freefall.journal import Journal
    from freefall.plan import Plan
    from freefall.workspace import Workspace

    class Model:
        def __init__(self):
            self.turns = [
                [{"action": "write_file", "path": "nota.txt", "content": "hola"}],
                [{"action": "done", "summary": "nota escrita"}],
                [{"action": "verdict", "status": "verified", "evidence": "nota.txt existe con hola"}],
            ]

        async def stream(self, messages, images=()):
            for action in self.turns.pop(0):
                yield json.dumps(action) + "\n"

    async def window(message):
        return {"ok": True, "elements": []}

    workspace = Workspace(tmp_path / "ws")
    runner = None

    def factory(job):
        folder = runner.job_dir(job.id)
        return Agent(
            Model(),
            window,
            tmp_path / "history.jsonl",
            workspace=workspace,
            plan=Plan(folder / "tasks.json"),
            jobs=JobRunner(workspace, folder / "jobs.json", poll=0.01),
            journal=Journal(folder / "journal.json"),
            active=lambda: runner.active(job),
        )

    runner = ObjectiveRunner(tmp_path / "objectives.json", factory, poll=0.01)

    async def go():
        job = await runner.start("escribe nota.txt con hola")
        await runner.wait(job.id, 10)
        return job

    job = asyncio.run(go())
    assert job.status == COMPLETED
    assert (workspace.root / "nota.txt").read_text("utf-8") == "hola"
    assert (runner.job_dir(job.id) / "tasks.json").exists()
    assert (runner.job_dir(job.id) / "journal.json").exists()
    assert "archivo verificado" in job.evidence and "nota.txt" in job.evidence


def test_closing_freefall_interrupts_a_running_objective_and_persists_it(tmp_path):
    path = tmp_path / "objectives.json"
    executor = FakeExecutor(delay=30)
    runner = runner_for(path, executor)

    async def go():
        job = await runner.start("termina el escaneo")
        await asyncio.sleep(0.05)
        await runner.shutdown("Freefall se cerró")
        return job

    job = asyncio.run(go())
    assert job.status == INTERRUPTED
    assert "Freefall se cerró" in job.note
    loaded = ObjectiveRunner(path, lambda _job: FakeExecutor())
    assert loaded.get(job.id).status == INTERRUPTED
    assert loaded.recover()[0].id == job.id


def test_a_recovered_or_background_objective_cannot_bypass_the_safety_policy(tmp_path):
    from freefall.agent import Agent
    from freefall.jobs import JobRunner
    from freefall.journal import Journal
    from freefall.plan import Plan
    from freefall.workspace import Workspace

    class Model:
        def __init__(self):
            self.turns = [[{"action": "run", "command": r"Remove-Item C:\Windows\System32\x.dll -Force"}]]

        async def stream(self, messages, images=()):
            for action in self.turns.pop(0):
                yield json.dumps(action) + "\n"

    async def window(message):
        return {"ok": True, "elements": []}

    workspace = Workspace(tmp_path / "ws", native=True)
    runner = None

    def factory(job):
        folder = runner.job_dir(job.id)
        return Agent(
            Model(),
            window,
            tmp_path / "history.jsonl",
            workspace=workspace,
            plan=Plan(folder / "tasks.json"),
            jobs=JobRunner(workspace, folder / "jobs.json", poll=0.01),
            journal=Journal(folder / "journal.json"),
            active=lambda: runner.active(job),
        )

    runner = ObjectiveRunner(tmp_path / "objectives.json", factory, poll=0.01)

    async def go():
        job = await runner.start("limpia el disco")
        await runner.wait(job.id, 5)
        return job

    job = asyncio.run(go())
    assert job.status == CANCELLED
    assert job.evidence == ""
    assert "Bloqueado" in job.note or "bloque" in job.note.lower()


def test_parent_agent_cannot_finish_while_an_objective_is_still_running(tmp_path):
    from freefall.agent import Agent

    executor = FakeExecutor(delay=0.4)
    runner = runner_for(tmp_path / "objectives.json", executor)

    class Model:
        def __init__(self):
            self.turns = 0

        async def stream(self, messages, images=()):
            self.turns += 1
            if self.turns == 1:
                yield json.dumps({"action": "done", "summary": "creo que ya está"}) + "\n"
            elif self.turns == 2:
                await asyncio.sleep(0.5)
                yield json.dumps({"action": "done", "summary": "objetivo comprobado"}) + "\n"
            else:
                yield (
                    json.dumps(
                        {"action": "verdict", "status": "verified", "evidence": "el objetivo terminó con evidencia"}
                    )
                    + "\n"
                )

    async def window(message):
        return {"ok": True, "elements": []}

    model = Model()
    agent = Agent(model, window, objectives=runner, active=lambda: True)

    async def go():
        await runner.start("prepara el informe", task_id="task-parent")
        return await agent.run("prepara el informe", task_id="task-parent")

    status, text = asyncio.run(go())
    assert status == "Completado y verificado"
    assert model.turns >= 3  # the first "done" was rejected while the objective ran
    assert "el objetivo terminó con evidencia" in text


def test_objectives_are_scoped_to_their_own_task(tmp_path):
    executor = FakeExecutor(delay=0.3)
    runner = runner_for(tmp_path / "objectives.json", executor)

    async def go():
        first = await runner.start("revisa el disco", task_id="task-a")
        second = await runner.start("prepara el informe", task_id="task-b")
        assert [job.id for job in runner.running(task_id="task-a")] == [first.id]
        assert [job.id for job in runner.running(task_id="task-b")] == [second.id]
        await runner.wait(first.id, 5)
        await runner.wait(second.id, 5)
        return first, second

    first, second = asyncio.run(go())
    assert first.status == COMPLETED and second.status == COMPLETED
    assert [job.id for job in runner.running(task_id="task-a")] == []


def test_a_completion_claim_without_evidence_is_not_reported_as_completed(tmp_path):
    runner = runner_for(tmp_path / "objectives.json", FakeExecutor(result=("Completado y verificado", "")))

    async def go():
        job = await runner.start("comprueba el archivo")
        await runner.wait(job.id, 5)
        return job

    job = asyncio.run(go())
    assert job.status == EXECUTED
    assert "evidencia" in job.note


def test_waiting_for_an_objective_reports_its_checkpoints(tmp_path):
    from freefall.agent import Agent

    class ProgressExecutor(FakeExecutor):
        async def run(self, objective, *, task_id="", retry=False):
            if self.on_progress:
                self.on_progress(
                    {
                        "kind": "tool",
                        "action": '{"action": "run"}',
                        "outcome": "ok",
                        "detail": "mitad del trabajo",
                        "phase": "verified",
                    }
                )
            await asyncio.sleep(0.2)
            return "Completado y verificado", "el resultado existe"

    runner = runner_for(tmp_path / "objectives.json", ProgressExecutor())
    notices = []

    async def window(message):
        if message.get("type") == "notice":
            notices.append(message)
        return {"ok": True, "elements": []}

    async def go():
        job = await runner.start("trabajo largo", task_id="task-wait")
        agent = Agent(object(), window, objectives=runner, active=lambda: True)
        agent.task_id = "task-wait"
        return job, await agent._wait_objective({"id": job.id, "seconds": 1})

    job, text = asyncio.run(go())
    assert job.status == COMPLETED
    assert "completado y verificado" in text
    assert any("mitad del trabajo" in notice["text"] for notice in notices)
