"""Reproducible recovery scenarios with scripted providers.

These are simulated evaluations: they prove the recovery control flow with
deterministic tools. They do not claim that a real model or Windows PowerShell
was exercised; the real-model harness lives outside the unit suite.
"""

import asyncio
import json

from freefall.agent import Agent
from freefall.plan import Plan
from freefall.workspace import Workspace


class Main:
    def __init__(self, *replies):
        self.replies = list(replies)

    async def stream(self, messages, images=()):
        for action in self.replies.pop(0):
            yield json.dumps(action) + "\n"


class Recovery:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    async def stream(self, messages, images=(), **_kwargs):
        self.seen.append(messages)
        for action in self.replies.pop(0):
            yield json.dumps(action) + "\n"


class StubWorkspace(Workspace):
    def __init__(self, root, *, bad: set[str] | None = None):
        super().__init__(root, engine=[], native=True)
        self.commands = []
        self.bad = bad or set()

    def run(self, command, folder=".", timeout=300, active=lambda: True):
        self.commands.append(command)
        if command in self.bad:
            return False, "error de comando simulado"
        return True, "resultado de comando simulado: 42 GB libres"


async def window(_message):
    return {"ok": True, "elements": [], "info": "listado simulado"}


def test_storage_diagnosis_recovers_from_a_repeated_listing(tmp_path):
    main = Main(*([[{"action": "files", "folder": "documents"}]] * 8), [{"action": "reply", "text": "diagnóstico"}])
    recovery = Recovery(
        [
            {
                "action": "run",
                "folder": ".",
                "command": "Get-PSDrive -PSProvider FileSystem | Select-Object Name,Free",
            }
        ]
    )
    workspace = StubWorkspace(tmp_path / "ws")
    agent = Agent(main, window, workspace=workspace, recovery_provider=recovery, active=lambda: True)
    asyncio.run(agent.run("diagnostica qué consume el almacenamiento del disco"))
    assert workspace.commands
    assert "Get-PSDrive" in workspace.commands[0]


def test_recovery_after_a_failed_command_uses_a_different_command(tmp_path):
    main = Main(
        [{"action": "run", "folder": ".", "command": "bad-command"}],
        [{"action": "run", "folder": ".", "command": "bad-command"}],
        [{"action": "files", "folder": "documents"}],
        [{"action": "files", "folder": "documents"}],
        [{"action": "files", "folder": "documents"}],
        [{"action": "files", "folder": "documents"}],
        [{"action": "files", "folder": "documents"}],
        [{"action": "reply", "text": "recuperado"}],
    )
    recovery = Recovery([{"action": "run", "folder": ".", "command": "good-command"}])
    workspace = StubWorkspace(tmp_path / "ws", bad={"bad-command"})
    agent = Agent(main, window, workspace=workspace, recovery_provider=recovery, active=lambda: True)
    asyncio.run(agent.run("repara el proyecto y ejecuta las pruebas"))
    assert "good-command" in workspace.commands
    assert workspace.commands.count("bad-command") == 2


def test_a_recovery_round_is_bounded_when_the_model_keeps_repeating(tmp_path):
    main = Main(*([[{"action": "files", "folder": "documents"}]] * 20))
    recovery = Recovery(
        [{"action": "files", "folder": "documents"}],
        [{"action": "files", "folder": "documents"}],
    )
    agent = Agent(main, window, workspace=Workspace(tmp_path / "ws", engine=[]), recovery_provider=recovery)
    status, text = asyncio.run(agent.run("ordena los archivos de documentos"))
    assert status == "Completado parcialmente"
    assert "sin progreso" in text
    assert len(recovery.seen) <= 2


def test_recovery_cannot_bypass_a_blocked_critical_action(tmp_path):
    critical = {"action": "run", "command": r"Remove-Item C:\Windows\System32\x.dll -Force", "folder": "."}
    main = Main([critical])
    recovery = Recovery([critical])
    workspace = StubWorkspace(tmp_path / "ws")
    agent = Agent(main, window, workspace=workspace, recovery_provider=recovery, active=lambda: True)
    status, _ = asyncio.run(agent.run("limpia el disco"))
    assert status == "Detenido por seguridad"
    assert workspace.commands == []


def test_recovery_reopens_a_blocked_plan_step(tmp_path):
    task = "repara el proyecto y ejecuta las pruebas"
    plan = Plan(tmp_path / "tasks.json")
    plan.begin(task)
    plan.set("fix||corregir la prueba que falla", task, "la prueba pasa")
    for _ in range(3):
        plan.update("fix", "failed", "la prueba sigue fallando", True)
    assert plan.data["steps"]["fix"]["status"] == "blocked"
    main = Main(*([[{"action": "files", "folder": "documents"}]] * 8), [{"action": "reply", "text": "sigo"}])
    recovery = Recovery(
        [
            {
                "action": "step",
                "id": "fix",
                "status": "pending",
                "evidence": "recovery: ejecutar la prueba con otro comando",
            }
        ]
    )
    agent = Agent(
        main,
        window,
        workspace=Workspace(tmp_path / "ws", engine=[]),
        plan=plan,
        recovery_provider=recovery,
        active=lambda: True,
    )
    asyncio.run(agent.run(task))
    assert plan.data["steps"]["fix"]["status"] == "pending"
