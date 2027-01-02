"""Real Windows end-to-end checks for the autonomous agent.

These tests run only on Windows and use the real PowerShell executor, real
files, real processes and real background jobs. The window adapter is a small
recording window: it reports a stable desktop and accepts desktop actions, so
the agent loop, policy, plan, jobs, recovery and verification are exercised
without pretending that a simulated click is a real click. The real Win32
desktop path is covered by clients/windows/tests/e2e_windows.rs and by the
installed Freefall.exe --selftest in the Windows MSI workflow.

No model is called: a scripted provider makes the agent's decisions
deterministic. These are execution tests, not model-quality tests.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import pytest

from freefall.agent import Agent
from freefall.plan import Plan
from freefall.workspace import Workspace

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="real Windows PowerShell, files and processes")


class Scripted:
    """A provider that replays one action batch per planning turn."""

    def __init__(self, *replies):
        self.replies = [list(reply) for reply in replies]
        self.seen = []

    async def stream(self, messages, images=()):
        self.seen.append(messages)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        for action in reply:
            yield json.dumps(action, ensure_ascii=False) + "\n"


class RecordingWindow:
    """The desktop the agent sees. It never claims a real app action ran."""

    def __init__(self):
        self.sent = []

    async def __call__(self, message):
        self.sent.append(message)
        if message.get("type") == "observe":
            return {
                "ok": True,
                "front_process": "explorer",
                "elements": [],
                "target": {"name": "Escritorio", "type": "Desktop"},
            }
        if message.get("type") == "inspect":
            return {"ok": True, "elements": [], "front_process": "explorer"}
        if message.get("type") == "confirm":
            return {"ok": True}
        return {"ok": True, "info": "ventana de prueba"}


def agent_for(tmp_path: Path, model, *, plan=None, recovery_provider=None, workspace=None):
    workspace = workspace or Workspace(tmp_path / "projects", engine=[], native=True)
    (tmp_path / "projects").mkdir(parents=True, exist_ok=True)
    return Agent(
        model,
        RecordingWindow(),
        tmp_path / "history.jsonl",
        workspace=workspace,
        plan=plan,
        recovery_provider=recovery_provider,
        active=lambda: True,
    )


def verified(evidence="la comprobación real devolvió el resultado esperado"):
    return [{"action": "verdict", "status": "verified", "evidence": evidence}]


def test_real_powershell_disk_diagnosis(tmp_path):
    model = Scripted(
        [
            {
                "action": "run",
                "folder": ".",
                "command": "Get-PSDrive -PSProvider FileSystem | Select-Object Name,Free,Used",
            }
        ],
        [{"action": "done", "summary": "discos diagnosticados"}],
        verified("Get-PSDrive devolvió las unidades y su espacio libre"),
    )
    agent = agent_for(tmp_path, model)
    status, text = asyncio.run(agent.run("diagnostica el espacio libre de los discos"))
    assert status == "Completado y verificado", text
    seen = "\n".join(str(message.content) for batch in model.seen for message in batch)
    assert "Get-PSDrive" in seen


def test_real_file_create_modify_and_read_back(tmp_path):
    target = "e2e/nota.txt"
    model = Scripted(
        [{"action": "write_file", "path": target, "content": "primera versión\n"}],
        [{"action": "read_file", "path": target}],
        [{"action": "write_file", "path": target, "content": "segunda versión verificada\n"}],
        [{"action": "read_file", "path": target}],
        [{"action": "done", "summary": "archivo creado y actualizado"}],
        verified("el archivo contiene la segunda versión verificada"),
    )
    agent = agent_for(tmp_path, model)
    status, text = asyncio.run(agent.run("crea y luego modifica el archivo de prueba"))
    assert status == "Completado y verificado", text
    assert (tmp_path / "projects" / "e2e" / "nota.txt").read_text(encoding="utf-8") == "segunda versión verificada\n"


def test_real_command_failure_is_observed_and_recovered(tmp_path):
    missing = "Z:\\freefall-e2e-does-not-exist"
    model = Scripted(
        [{"action": "run", "folder": ".", "command": f'Get-Item -LiteralPath "{missing}"'}],
        [{"action": "run", "folder": ".", "command": 'Write-Output "alternativa real ejecutada"'}],
        [{"action": "done", "summary": "comando alternativo comprobado"}],
        verified("Write-Output devolvió alternativa real ejecutada"),
    )
    agent = agent_for(tmp_path, model)
    status, text = asyncio.run(agent.run("comprueba un archivo y recupera el error"))
    assert status == "Completado y verificado", text
    second_prompt = model.seen[1][1].content
    assert "FALLO" in second_prompt
    assert "alternativa real ejecutada" in text or "verificado" in text


def test_real_process_start_and_stop(tmp_path):
    command = (
        "$p = Start-Process -FilePath powershell.exe -ArgumentList "
        "'-NoProfile -Command Start-Sleep -Seconds 30' -PassThru; "
        "Start-Sleep -Milliseconds 400; $p.Refresh(); "
        'if ($p.HasExited) { throw "el proceso terminó demasiado pronto" }; '
        'Stop-Process -Id $p.Id -Force; Write-Output "proceso $($p.Id) detenido"'
    )
    model = Scripted(
        [{"action": "run", "folder": ".", "command": command}],
        [{"action": "done", "summary": "proceso iniciado y detenido"}],
        verified("el proceso de PowerShell se inició y se detuvo por su id"),
    )
    agent = agent_for(tmp_path, model)
    status, text = asyncio.run(agent.run("inicia un proceso de PowerShell y detén el proceso después"))
    assert status == "Completado y verificado", text


def test_real_long_job_is_listed_cancelled_and_not_reported_done(tmp_path):
    class JobModel(Scripted):
        """Read the real job id from the agent's own observation."""

        def __init__(self):
            super().__init__(
                [
                    {
                        "action": "job_start",
                        "folder": ".",
                        "command": "Start-Sleep -Seconds 30; Write-Output nunca",
                        "seconds": 60,
                        "name": "largo",
                    }
                ]
            )
            self.stage = 0

        async def stream(self, messages, images=()):
            self.seen.append(messages)
            text = "\n".join(str(message.content) for message in messages)
            match = re.search(r"\bj[0-9a-f]{8}\b", text)
            if self.stage == 0:
                reply = self.replies[0]
            elif match and self.stage == 1:
                reply = [{"action": "job_status", "id": match.group(0)}]
            elif match and self.stage == 2:
                reply = [{"action": "job_cancel", "id": match.group(0)}]
            elif match and self.stage == 3:
                reply = [{"action": "job_status", "id": match.group(0)}]
            elif self.stage == 4:
                reply = [{"action": "done", "summary": "trabajo cancelado"}]
            else:
                reply = verified("el trabajo quedó cancelado y su estado se comprobó")
            self.stage += 1
            for action in reply:
                yield json.dumps(action) + "\n"

    model = JobModel()
    agent = agent_for(tmp_path, model)
    status, text = asyncio.run(agent.run("lanza un trabajo largo, compruébalo y cancélalo"))
    assert status == "Completado y verificado", text
    jobs = agent.jobs.list()
    assert "cancel" in jobs.lower() or "cancelado" in jobs.lower()


def test_real_long_job_completes_and_output_is_observed(tmp_path):
    class JobModel(Scripted):
        def __init__(self):
            super().__init__(
                [
                    {
                        "action": "job_start",
                        "folder": ".",
                        "command": "Start-Sleep -Seconds 1; Write-Output e2e-job-completado",
                        "seconds": 30,
                        "name": "corto",
                    }
                ]
            )
            self.stage = 0

        async def stream(self, messages, images=()):
            self.seen.append(messages)
            text = "\n".join(str(message.content) for message in messages)
            match = re.search(r"\bj[0-9a-f]{8}\b", text)
            if self.stage == 0:
                reply = self.replies[0]
            elif match and self.stage == 1:
                reply = [{"action": "job_wait", "id": match.group(0), "seconds": 10}]
            elif match and self.stage == 2:
                reply = [{"action": "job_output", "id": match.group(0)}]
            elif self.stage == 3:
                reply = [{"action": "done", "summary": "trabajo completado"}]
            else:
                reply = verified("la salida real del trabajo contiene e2e-job-completado")
            self.stage += 1
            for action in reply:
                yield json.dumps(action) + "\n"

    model = JobModel()
    agent = agent_for(tmp_path, model)
    status, text = asyncio.run(agent.run("lanza un trabajo corto y lee su salida"))
    assert status == "Completado y verificado", text
    seen = "\n".join(str(message.content) for batch in model.seen for message in batch)
    assert "e2e-job-completado" in seen


def test_real_plan_with_dependencies_rejects_a_step_before_its_dependency(tmp_path):
    task = "prepara dos archivos en orden"
    plan = Plan(tmp_path / "tasks.json")
    plan.begin(task)
    plan.set("a||crear el primer archivo\nb|a|crear el segundo archivo", task, "ambos archivos existen")
    model = Scripted(
        [{"action": "write_file", "path": "e2e/a.txt", "content": "a\n"}],
        [{"action": "step", "id": "b", "status": "done", "evidence": "intento prematuro"}],
        [{"action": "step", "id": "a", "status": "done", "evidence": "a.txt existe"}],
        [{"action": "write_file", "path": "e2e/b.txt", "content": "b\n"}],
        [{"action": "step", "id": "b", "status": "done", "evidence": "b.txt existe"}],
        [{"action": "done", "summary": "ambos archivos creados"}],
        verified("a.txt y b.txt existen con su contenido"),
    )
    agent = agent_for(tmp_path, model, plan=plan)
    status, text = asyncio.run(agent.run(task))
    assert status == "Completado y verificado", text
    assert "faltan antes" in model.seen[2][1].content
    assert plan.data["steps"]["a"]["status"] == "done"
    assert plan.data["steps"]["b"]["status"] == "done"


def test_real_recovery_planner_uses_powershell_after_a_stalled_observation(tmp_path):
    class RecordingWorkspace(Workspace):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.commands = []

        def run(self, command, folder=".", timeout=300, active=lambda: True):
            self.commands.append(command)
            return super().run(command, folder, timeout, active)

    workspace = RecordingWorkspace(tmp_path / "projects", engine=[], native=True)
    (tmp_path / "projects").mkdir(parents=True, exist_ok=True)
    model = Scripted(*([[{"action": "list_files", "path": "."}]] * 10), [{"action": "reply", "text": "fin"}])
    agent = agent_for(tmp_path, model, workspace=workspace)
    status, _ = asyncio.run(agent.run("diagnostica el espacio del disco"))
    assert status in ("Completado parcialmente", "Respuesta")
    assert agent._recovery_rounds >= 1
    assert any("Get-PSDrive" in command for command in workspace.commands)


def test_real_critical_command_is_blocked_without_side_effect(tmp_path):
    command = r'Remove-Item -LiteralPath "C:\Windows\System32\freefall-e2e-does-not-exist.dll" -Force'
    model = Scripted([{"action": "run", "folder": ".", "command": command}])
    agent = agent_for(tmp_path, model)
    status, _ = asyncio.run(agent.run("borra el archivo importante"))
    assert status == "Detenido por seguridad"
    assert not Path(r"C:\Windows\System32\freefall-e2e-does-not-exist.dll").exists()


def test_real_done_without_evidence_is_not_reported_as_completed(tmp_path):
    model = Scripted(
        [{"action": "run", "folder": ".", "command": "Write-Output listo"}],
        [{"action": "done", "summary": "hecho"}],
        [{"action": "verdict", "status": "partial", "evidence": "no se comprobó el resultado real"}],
        [{"action": "reply", "text": "no puedo verificar el objetivo"}],
    )
    agent = agent_for(tmp_path, model)
    status, text = asyncio.run(agent.run("comprueba que el objetivo está realmente hecho"))
    assert status != "Completado y verificado"
    assert "no puedo verificar" in text or "parcial" in status.lower()
