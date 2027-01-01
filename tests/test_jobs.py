"""Background jobs: start, observe, stop, persist and recover.

Every job here runs a real process through Workspace. The "engine" is a
stand-in for Docker that logs its arguments and runs the inner command on the
host: it proves the control flow and the process lifecycle, not the isolation.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

from freefall.actions import validate
from freefall.agent import Agent, clip
from freefall.jobs import Job, JobRunner
from freefall import policy
from freefall.workspace import Workspace

ENGINE = """
import json, subprocess, sys
args = sys.argv[1:]
with open(__file__ + ".log", "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[0] == "run":
    folder = args[args.index("--mount") + 1].split("source=")[1].split(",")[0]
    at = args.index("--entrypoint")
    sys.exit(subprocess.run([sys.executable, *args[at + 3:]], cwd=folder).returncode)
"""

SLEEPER = "import time\nprint('uno', flush=True)\ntime.sleep(0.6)\nprint('dos', flush=True)\n"


@pytest.fixture
def base(tmp_path):
    engine = tmp_path / "engine.py"
    engine.write_text(ENGINE)
    ws = Workspace(tmp_path / "ws", [sys.executable, str(engine)])
    ws.write_file("p/s.py", SLEEPER)
    return ws, engine


def wait_until(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_a_background_job_does_not_block_and_reports_completion(base):
    ws, _ = base
    runner = JobRunner(ws, None, poll=0.01)
    began = time.monotonic()
    job = runner.start("python s.py", "p", 10, "prueba")
    assert time.monotonic() - began < 1.0  # start returns while the command still runs
    assert job.status == "running"
    text = runner.wait(job.id, 5)
    assert "terminado, código 0" in text
    assert "uno" in text and "dos" in text
    assert runner.running() == []
    assert not runner._readers  # the watcher joined and forgot the reader
    kinds = [event["kind"] for event in runner.poll_events()]
    assert kinds[0] == "started" and "done" in kinds


def test_cancel_terminates_the_process_tree(base):
    ws, engine = base
    ws.write_file("p/long.py", "import time\nprint('x', flush=True)\ntime.sleep(30)\n")
    runner = JobRunner(ws, None, poll=0.01)
    job = runner.start("python long.py", "p", 30)
    assert wait_until(lambda: job.output_bytes > 0)
    cancelled = runner.cancel(job.id)
    assert "cancelado" in cancelled and "proceso terminado" in cancelled
    assert job.status == "cancelled"
    assert wait_until(lambda: job.exit_code is not None)
    assert '"kill"' in Path(str(engine) + ".log").read_text()
    assert "x" in job.output  # partial output survives the cancellation


def test_deadline_and_revocation_stop_a_job(base):
    ws, _ = base
    ws.write_file("p/long.py", "import time\ntime.sleep(30)\n")
    runner = JobRunner(ws, None, poll=0.01)
    timed = runner.start("python long.py", "p", 1)
    assert wait_until(lambda: timed.status == "timeout", timeout=4)
    assert "tiempo agotado" in timed.note

    active = [True]
    watched = JobRunner(ws, None, active=lambda: active[0], poll=0.01)
    job = watched.start("python long.py", "p", 30)
    active[0] = False
    assert wait_until(lambda: job.status == "stopped")
    assert "control del escritorio desactivado" in job.note


def test_a_restarted_agent_marks_a_running_job_interrupted_and_keeps_its_output(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "jobs": [
                    {
                        "id": "jdeadbeef",
                        "command": "python build.py",
                        "folder": "p",
                        "name": "build",
                        "started": time.time() - 30,
                        "status": "running",
                        "output": "mitad del trabajo\n",
                        "output_bytes": 18,
                        "limit": 1800,
                        "task_id": "oldtask",
                    }
                ],
            }
        )
    )
    runner = JobRunner(None, path)
    assert runner.running() == []
    text = runner.status("jdeadbeef")
    assert "interrumpido" in text and "mitad del trabajo" in text
    assert "comprueba el estado real" in text
    assert any(event["kind"] == "interrupted" for event in runner.poll_events())
    assert json.loads(path.read_text())["jobs"][0]["status"] == "interrupted"
    assert "jdeadbeef" in runner.render(task_id="newtask")


def test_job_output_is_bounded_and_masked(base):
    ws, _ = base
    ws.write_file("p/flood.py", "import sys\nsys.stdout.write('password: hunter2\\n' + 'x' * 250000)\n")
    runner = JobRunner(ws, None, poll=0.01)
    job = runner.start("python flood.py", "p", 10)
    assert runner.wait(job.id, 10)
    assert len(job.output) < 210_000
    assert "hunter2" not in job.output
    assert "caracteres intermedios omitidos" in job.output


def test_a_secret_on_a_long_line_is_masked_even_across_reads(base):
    ws, _ = base
    ws.write_file("p/longsecret.py", "import sys\nsys.stdout.write('password: hunter2 ' + 'x' * 70000 + '\\n')\n")
    runner = JobRunner(ws, None, poll=0.01)
    job = runner.start("python longsecret.py", "p", 10)
    assert runner.wait(job.id, 10)
    assert "hunter2" not in job.output
    assert "posible secreto" in job.output


def test_runaway_output_is_stopped(base):
    ws, _ = base
    ws.write_file("p/flood.py", "import sys\nwhile True:\n    sys.stdout.write('x' * 65536)\n")
    runner = JobRunner(ws, None, poll=0.01)
    job = runner.start("python flood.py", "p", 10)
    assert wait_until(lambda: job.status != "running", timeout=15)
    assert job.status == "failed" and "salida demasiado grande" in job.note


def test_output_without_offset_shows_the_latest_lines(base):
    ws, _ = base
    ws.write_file("p/many.py", "for i in range(4000):\n    print(f'linea {i:05d}')\n")
    runner = JobRunner(ws, None, poll=0.01)
    job = runner.start("python many.py", "p", 20)
    assert runner.wait(job.id, 10)
    recent = runner.output(job.id)
    assert "linea 03999" in recent and "linea 00000" not in recent
    start = runner.output(job.id, 0)
    assert "linea 00000" in start and "linea 03999" not in start
    assert "offset=" in start


def test_damaged_or_foreign_job_state_never_blocks_startup(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "jobs": [
                    {
                        "id": "jok",
                        "command": "x",
                        "folder": ".",
                        "status": "running",
                        "started": 1,
                        "output_bytes": "muchos",
                        "limit": "nunca",
                    },
                    {"id": "../bad", "command": "x", "folder": "."},
                    {"id": "jlist", "command": "x", "folder": ".", "status": ["done"], "started": 2},
                    {"id": "jbool", "command": "x", "folder": ".", "status": "done", "started": True},
                    "no es un trabajo",
                ],
            }
        )
    )
    runner = JobRunner(None, path)
    assert [job.id for job in runner.running()] == []
    assert "interrumpido" in runner.status("jok")
    assert "jlist" not in runner.list() and "jbool" not in runner.list()

    path.write_text("{roto")
    JobRunner(None, path)
    assert list(tmp_path.glob("jobs.json.corrupt-*"))


def test_job_tools_validate_and_use_the_shell_policy():
    assert validate({"action": "job_start", "command": "Get-Process"}) is None
    assert validate({"action": "job_start", "command": "x", "seconds": 0})
    assert validate({"action": "job_start", "command": "x", "seconds": 3601})
    assert validate({"action": "job_wait", "id": "j1", "seconds": 61})
    assert validate({"action": "job_status", "id": "../x"})
    assert validate({"action": "job_output", "id": "j1", "offset": -1})
    assert validate({"action": "job_list"}) is None

    action = {"action": "job_start", "command": "Get-Process"}
    assert policy.decide_local(action, run_allowed=False).outcome == policy.ERROR
    assert policy.decide_local(action, tainted=True, run_allowed=True).outcome == policy.BLOCK
    allowed = {"action": "job_start", "command": "Get-Process"}
    assert (
        policy.decide_local(allowed, run_allowed=True, native_execution=True, task="mira los procesos").outcome
        == policy.ALLOW
    )
    critical = {"action": "job_start", "command": r"Remove-Item C:\Windows\System32\x.dll -Force"}
    assert (
        policy.decide_local(critical, run_allowed=True, native_execution=True, task="limpia el disco").outcome
        == policy.BLOCK
    )


def test_clip_keeps_the_start_and_the_error_at_the_end():
    text = "INICIO " + "x" * 5000 + " ERROR FINAL"
    out = clip(text, 500, head=100)
    assert out.startswith("INICIO")
    assert out.endswith("ERROR FINAL")
    assert "caracteres omitidos" in out


class Model:
    def __init__(self, *turns):
        self.turns, self.prompts = list(turns), []

    async def stream(self, messages, images=()):
        self.prompts.append(messages[-1].content)
        for action in self.turns.pop(0):
            yield json.dumps(action)


def agent_for(model, ws, sent=None):
    sent = sent if sent is not None else []

    async def window(message):
        sent.append(message)
        return {"ok": True, "front_process": "notepad", "elements": []}

    return Agent(model, window, workspace=ws, active=lambda: True)


def test_the_agent_cannot_finish_while_a_job_is_running(base):
    ws, _ = base
    model = Model([{"action": "done"}], [{"action": "done"}], [{"action": "done"}])
    agent = agent_for(model, ws)
    job = agent.jobs.start("python s.py", "p", 10, "prueba")
    try:
        status, text = asyncio.run(agent.run("lanza la prueba y termina"))
        # The task ended, so the job must not be left running unsupervised.
        assert job.status == "stopped"
    finally:
        agent.jobs.stop_all("fin del test")
    assert status == "Completado parcialmente"
    assert job.id in text
    assert "TRABAJOS EN SEGUNDO PLANO" in model.prompts[0]
    assert job.id in model.prompts[0]


def test_job_wait_streams_progress_while_it_waits(base, monkeypatch):
    ws, _ = base
    monkeypatch.setattr("freefall.jobs.PROGRESS_EVERY", 0.1)
    ws.write_file("p/long.py", "import time\nprint('avanzando', flush=True)\ntime.sleep(0.5)\n")
    model = Model(
        [{"action": "job_wait", "id": "PLACEHOLDER", "seconds": 5}],
        [{"action": "done"}],
        [{"action": "verdict", "status": "verified", "evidence": "el trabajo terminó"}],
    )
    sent = []
    agent = agent_for(model, ws, sent)
    job = agent.jobs.start("python long.py", "p", 10)
    model.turns[0][0]["id"] = job.id
    status, _ = asyncio.run(agent.run("espera el trabajo"))
    assert status == "Completado y verificado"
    assert any(m.get("type") == "notice" and m.get("level") == "progress" for m in sent)


def test_an_unconfirmed_cancellation_is_reported_as_failed():
    runner = JobRunner(None, None)
    job = Job(id="junkillable", command="x", folder=".", status="running")
    runner._jobs[job.id] = job

    class FakeSpawned:
        class proc:
            @staticmethod
            def poll():
                return None

        @staticmethod
        def terminate():
            return False

    runner._spawned[job.id] = FakeSpawned()
    text = runner.cancel(job.id)
    assert "no confirmó" in text
    assert job.status == "failed"


def test_a_finished_job_is_observed_and_the_objective_verified(base):
    ws, _ = base
    model = Model(
        [{"action": "job_wait", "id": "PLACEHOLDER", "seconds": 10}],
        [{"action": "done"}],
        [{"action": "verdict", "status": "verified", "evidence": "terminó con código 0"}],
    )
    agent = agent_for(model, ws)
    agent.jobs = JobRunner(ws, None, poll=0.01)
    job = agent.jobs.start("python s.py", "p", 10, "prueba")
    model.turns[0][0]["id"] = job.id
    status, _ = asyncio.run(agent.run("lanza y espera la prueba"))
    assert status == "Completado y verificado"
    assert "TRABAJOS:" in model.prompts[0]
    assert job.id in model.prompts[0]
    # The verifier sees the job's real output, not just "exit code 0".
    assert "TRABAJOS:" in model.prompts[-1]
    assert "uno" in model.prompts[-1] and "dos" in model.prompts[-1]


def test_agent_verification_excludes_jobs_from_a_previous_objective(base):
    ws, _ = base
    model = Model([{"action": "done"}], [{"action": "verdict", "status": "verified", "evidence": "nada que hacer"}])
    agent = agent_for(model, ws)
    old = agent.jobs.start("python s.py", "p", 10, "objetivo viejo", task_id="oldtask")
    assert agent.jobs.wait(old.id, 5)
    status, _ = asyncio.run(agent.run("mira la pantalla"))
    assert status == "Completado y verificado"
    assert "objetivo viejo" not in model.prompts[-1]
    assert "objetivo viejo" not in model.prompts[0]


def test_a_provider_failure_ends_the_turn_not_the_task(base):
    ws, _ = base

    class Flaky:
        def __init__(self):
            self.calls = 0

        async def stream(self, messages, images=()):
            self.calls += 1
            if self.calls <= 2:
                raise RuntimeError("sin red")
            yield json.dumps({"action": "reply", "text": "vale"})

    model = Flaky()
    status, _ = asyncio.run(agent_for(model, ws).run("responde vale"))
    assert status == "Respuesta"
    assert model.calls == 3


def test_a_loop_without_progress_stops_instead_of_waiting_forever(base):
    ws, _ = base
    model = Model(*([[{"action": "job_list"}]] * 8))
    status, text = asyncio.run(agent_for(model, ws).run("mira"))
    assert status == "Completado parcialmente"
    assert "sin progreso" in text
    assert len(model.prompts) == 8


def test_a_write_is_verified_before_it_is_reported(base):
    ws, _ = base
    assert "verificado" in ws.write_file("p/nota.txt", "hola")
    assert (ws.root / "p/nota.txt").read_text("utf-8") == "hola"


def test_a_lost_observation_is_retried_before_the_task_aborts(base):
    ws, _ = base
    seen = []

    async def window(message):
        if message["type"] == "observe" and not seen:
            seen.append(message)
            raise OSError("frame perdido")
        return {"ok": True, "front_process": "notepad", "elements": []}

    model = Model(
        [{"action": "done"}],
        [{"action": "verdict", "status": "verified", "evidence": "nada que hacer"}],
    )
    status, _ = asyncio.run(Agent(model, window, workspace=ws, active=lambda: True).run("mira la pantalla"))
    assert status == "Completado y verificado"
    assert seen  # the first observation really failed


def test_a_crash_stops_the_jobs_before_the_error_escapes(base):
    ws, _ = base

    async def window(message):
        raise RuntimeError("ventana rota")

    agent = Agent(Model([{"action": "done"}]), window, workspace=ws, active=lambda: True)
    job = agent.jobs.start("python s.py", "p", 10, "prueba")
    with pytest.raises(RuntimeError):
        asyncio.run(agent.run("termina"))
    assert job.status == "stopped"


def test_a_silent_job_does_not_reset_the_no_progress_limit(base):
    ws, _ = base
    ws.write_file("p/silent.py", "import time\ntime.sleep(30)\n")
    model = Model(*([[{"action": "job_list"}]] * 9))
    agent = agent_for(model, ws)
    job = agent.jobs.start("python silent.py", "p", 30, "silencioso")
    status, text = asyncio.run(agent.run("mira el trabajo"))
    assert status == "Completado parcialmente"
    assert "sin progreso" in text
    assert job.status == "stopped"


def test_an_empty_model_turn_does_not_kill_a_running_job(base):
    ws, _ = base
    ws.write_file("p/slow.py", "import time\ntime.sleep(1.5)\nprint('listo', flush=True)\n")
    model = Model(
        [],
        [],
        [{"action": "job_wait", "id": "PLACEHOLDER", "seconds": 10}],
        [{"action": "done"}],
        [{"action": "verdict", "status": "verified", "evidence": "el trabajo terminó"}],
    )
    agent = agent_for(model, ws)
    job = agent.jobs.start("python slow.py", "p", 10, "lento")
    model.turns[2][0]["id"] = job.id
    status, _ = asyncio.run(agent.run("lanza el trabajo y espera"))
    assert status == "Completado y verificado"
    assert job.status == "done"


def test_a_supervisor_failure_never_leaves_a_job_running():
    runner = JobRunner(None, None)
    job = Job(id="jtest", command="x", folder=".")
    runner._jobs[job.id] = job

    class Broken:
        class proc:
            @staticmethod
            def poll():
                raise RuntimeError("boom")

        terminated = closed = False

        def terminate(self):
            self.terminated = True

        def close(self):
            self.closed = True

    spawned = Broken()
    runner._watch(job, spawned)
    assert job.status == "failed" and "supervisor" in job.note
    assert spawned.terminated and spawned.closed
    assert runner.running() == []


def test_evidence_is_scoped_to_the_current_objective():
    runner = JobRunner(None, None)
    old = Job(id="jold", command="x", folder=".", task_id="old", status="done", body="salida vieja")
    new = Job(id="jnew", command="x", folder=".", task_id="new", status="done", body="salida nueva")
    runner._jobs = {old.id: old, new.id: new}
    evidence = runner.evidence("new")
    assert "salida nueva" in evidence and "salida vieja" not in evidence
    assert "jold" not in runner.render(task_id="new") and "jnew" in runner.render(task_id="new")


def test_evidence_includes_real_output_not_only_the_exit_code(base):
    ws, _ = base
    runner = JobRunner(ws, None, poll=0.01)
    job = runner.start("python s.py", "p", 10, "prueba")
    assert runner.wait(job.id, 5)
    evidence = runner.evidence()
    assert job.id in evidence
    assert "terminado, código 0" in evidence
    assert "uno" in evidence and "dos" in evidence
    assert len(evidence) < 20_000


def test_a_silent_job_reports_a_stall_instead_of_waiting_forever(base, monkeypatch):
    ws, _ = base
    monkeypatch.setattr("freefall.jobs.STALL_SECONDS", 0.1)
    ws.write_file("p/silent.py", "import time\ntime.sleep(1.0)\n")
    runner = JobRunner(ws, None, poll=0.01)
    job = runner.start("python silent.py", "p", 10)
    assert runner.wait(job.id, 5)
    events = runner.poll_events()
    assert any(event["kind"] == "stalled" for event in events)


def test_a_running_job_reports_progress(base, monkeypatch):
    ws, _ = base
    monkeypatch.setattr("freefall.jobs.PROGRESS_EVERY", 0.1)
    ws.write_file("p/long.py", "import time\nprint('avanzando', flush=True)\ntime.sleep(0.5)\n")
    runner = JobRunner(ws, None, poll=0.01)
    job = runner.start("python long.py", "p", 10)
    assert runner.wait(job.id, 5)
    progress = [event for event in runner.poll_events() if event["kind"] == "progress"]
    assert progress and "sigue en ejecución" in progress[0]["text"]


def test_a_job_with_nonfinite_or_invalid_state_is_ignored(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "jobs": [
                    {"id": "jnan", "command": "x", "folder": ".", "status": "done", "started": float("nan")},
                    {
                        "id": "jbool",
                        "command": "x",
                        "folder": ".",
                        "status": "done",
                        "started": 1,
                        "exit_code": True,
                        "output_bytes": -4,
                        "limit": 10**9,
                    },
                ],
            }
        )
    )
    runner = JobRunner(None, path)
    assert "jnan" not in runner.list()
    text = runner.status("jbool")
    assert "código" not in text and "salida: 0 bytes" in text


def test_a_failed_job_can_be_retried_with_attempt_lineage(base):
    ws, _ = base
    ws.write_file(
        "p/flaky.py",
        "import pathlib, sys\n"
        "mark = pathlib.Path('count.txt')\n"
        "n = int(mark.read_text()) + 1 if mark.exists() else 1\n"
        "mark.write_text(str(n))\n"
        "print('intento', n, flush=True)\n"
        "sys.exit(3 if n == 1 else 0)\n",
    )
    runner = JobRunner(ws, None, poll=0.01)
    first = runner.start("python flaky.py", "p", 10, "flaky")
    assert runner.wait(first.id, 5)
    assert first.status == "failed"
    second = runner.retry(first.id)
    assert second.attempt == 2 and second.parent_id == first.id
    assert runner.wait(second.id, 5)
    assert second.status == "done" and "intento 2" in second.output
    assert "intento 2" in runner.status(second.id)
    with pytest.raises(ValueError, match="no se puede reintentar"):
        runner.retry(second.id)


def test_retry_is_bounded_and_requires_an_interrupted_or_failed_job():
    runner = JobRunner(None, None)
    done = Job(id="jdone", command="x", folder=".", status="done")
    running = Job(id="jrun", command="x", folder=".", status="running")
    runner._jobs = {done.id: done, running.id: running}
    with pytest.raises(ValueError, match="no se puede reintentar"):
        runner.retry(done.id)
    with pytest.raises(ValueError, match="no se puede reintentar"):
        runner.retry(running.id)
    exhausted = Job(id="jmax", command="x", folder=".", status="failed", attempt=3)
    runner._jobs[exhausted.id] = exhausted
    with pytest.raises(ValueError, match="alcanzó 3 intentos"):
        runner.retry(exhausted.id)


def test_job_events_and_last_output_survive_a_restart(tmp_path, base):
    ws, _ = base
    path = tmp_path / "jobs.json"
    runner = JobRunner(ws, path, poll=0.01)
    job = runner.start("python s.py", "p", 10, "prueba")
    assert runner.wait(job.id, 5)
    saved = json.loads(path.read_text())["jobs"][0]
    assert saved["attempt"] == 1 and saved["last_output_at"] > 0
    assert any(event["kind"] == "done" for event in saved["events"])
    restarted = JobRunner(ws, path, poll=0.01)
    assert any(event["kind"] == "done" for event in restarted._get(job.id).events)
    assert "última salida" in restarted.status(job.id)


def test_job_retry_is_a_local_tool_and_keeps_shell_policy():
    assert validate({"action": "job_retry", "id": "j1"}) is None
    assert validate({"action": "job_retry", "id": "../x"})
    assert validate({"action": "job_retry", "id": "j1", "seconds": 0})
    assert validate({"action": "job_retry", "id": "j1", "seconds": 3601})
    allowed = {"action": "job_retry", "id": "j1", "command": "Get-Process"}
    assert (
        policy.decide_local(allowed, run_allowed=True, native_execution=True, task="mira los procesos").outcome
        == policy.ALLOW
    )
    critical = {"action": "job_retry", "id": "j1", "command": r"Remove-Item C:\Windows\System32\x.dll -Force"}
    assert (
        policy.decide_local(critical, run_allowed=True, native_execution=True, task="limpia el disco").outcome
        == policy.BLOCK
    )


def test_the_agent_retries_a_failed_job_with_its_stored_command(base):
    ws, _ = base
    agent = agent_for(Model([]), ws)
    job = agent.jobs.start("python s.py", "p", 10, "prueba")
    assert agent.jobs.wait(job.id, 5)
    assert job.status == "done"
    # A finished job is not retryable; the tool reports the real reason.
    outcome, text = asyncio.run(agent.local({"action": "job_retry", "id": job.id}, False, "reintenta"))
    assert outcome == "fail" and "no se puede reintentar" in text
    failed = agent.jobs.start("python missing.py", "p", 10, "roto")
    assert agent.jobs.wait(failed.id, 5)
    assert failed.status == "failed"
    outcome, text = asyncio.run(agent.local({"action": "job_retry", "id": failed.id}, False, "reintenta"))
    assert outcome == policy.ALLOW and "intento 2" in text
    retried = next(item for item in agent.jobs._jobs.values() if item.parent_id == failed.id)
    assert agent.jobs.wait(retried.id, 5)
    assert retried.status == "failed"


def test_an_interrupted_job_can_be_resumed_after_restart(tmp_path, base):
    ws, _ = base
    path = tmp_path / "jobs.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "jobs": [
                    {
                        "id": "jrestart",
                        "command": "python s.py",
                        "folder": "p",
                        "name": "prueba",
                        "started": time.time() - 30,
                        "status": "running",
                        "limit": 10,
                        "task_id": "task-1",
                    }
                ],
            }
        )
    )
    runner = JobRunner(ws, path, poll=0.01)
    interrupted = runner._get("jrestart")
    assert interrupted.status == "interrupted"
    resumed = runner.retry("jrestart")
    assert resumed.attempt == 2 and resumed.parent_id == "jrestart"
    assert runner.wait(resumed.id, 5)
    assert resumed.status == "done"
    assert resumed.task_id == "task-1"
