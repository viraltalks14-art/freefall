import asyncio
import json

from freefall.agent import Agent
from freefall.recovery_planner import RecoveryContext, RecoveryPlanner, signature
from freefall.workspace import Workspace


class Script:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    async def stream(self, messages, images=(), **_kwargs):
        self.seen.append(messages)
        for action in self.replies.pop(0):
            yield json.dumps(action) + "\n"


class Main:
    def __init__(self, *replies):
        self.replies = list(replies)

    async def stream(self, messages, images=()):
        for action in self.replies.pop(0):
            yield json.dumps(action) + "\n"


async def window(_message):
    return {"ok": True, "elements": [], "info": "hecho"}


def test_the_deterministic_planner_uses_the_objective_and_blocks_the_repeated_call():
    repeated = {"action": "files", "folder": "documents"}
    ctx = RecoveryContext(
        task="libera espacio en el disco y encuentra los archivos más grandes",
        recent_actions=(repeated,),
        repeated_tools=("files",),
        repeated_signatures=(signature(repeated),),
        native=True,
    )
    decision = asyncio.run(RecoveryPlanner().propose(ctx, forbidden={signature(repeated)}))
    assert decision.source == "deterministic"
    assert decision.actions
    assert decision.actions[0]["action"] == "run"
    assert "Get-PSDrive" in decision.actions[0]["command"]
    assert all(signature(action) != signature(repeated) for action in decision.actions)


def test_a_blocked_plan_step_is_reopened_by_recovery():
    ctx = RecoveryContext(
        task="repara el proyecto",
        plan="[blocked] fix1: corregir la prueba fallida",
        pending=("fix1",),
    )
    decision = asyncio.run(RecoveryPlanner().propose(ctx))
    assert decision.actions[0]["action"] == "step"
    assert decision.actions[0]["id"] == "fix1"
    assert decision.actions[0]["status"] == "pending"


def test_a_repeated_job_probe_can_use_the_real_job_id():
    ctx = RecoveryContext(
        task="espera el build",
        repeated_tools=("job_status",),
        jobs="j1a2b3c4d en ejecución",
    )
    decision = asyncio.run(RecoveryPlanner().propose(ctx))
    assert {"action": "job_status", "id": "j1a2b3c4d"} in decision.actions


def test_a_running_job_wins_over_an_older_finished_job():
    ctx = RecoveryContext(
        task="espera el build",
        repeated_tools=("job_status",),
        jobs="j11111111 [en ejecución 3s de 30s] build\nj22222222 [terminado, código 0] anterior",
        recent=("j22222222 [terminado, código 0] anterior",),
    )
    decision = asyncio.run(RecoveryPlanner().propose(ctx))
    assert {"action": "job_status", "id": "j11111111"} in decision.actions
    assert decision.actions[0]["id"] == "j11111111"


def test_a_recovery_model_can_choose_a_different_capability():
    provider = Script([{"action": "list_files", "path": "."}])
    ctx = RecoveryContext(task="revisa el proyecto", repeated_tools=("files",))
    decision = asyncio.run(RecoveryPlanner(provider).propose(ctx))
    assert decision.source == "model"
    assert decision.actions == [{"action": "list_files", "path": "."}]


def test_a_forbidden_model_answer_falls_back_to_a_different_action():
    provider = Script([{"action": "files", "folder": "documents"}])
    repeated = {"action": "files", "folder": "documents"}
    ctx = RecoveryContext(
        task="ordena los archivos de documentos",
        recent_actions=(repeated,),
        repeated_tools=("files",),
    )
    decision = asyncio.run(RecoveryPlanner(provider).propose(ctx, forbidden={signature(repeated)}))
    assert decision.source == "deterministic"
    assert decision.actions and decision.actions[0]["action"] != "files"


def test_recovery_actions_run_without_asking_the_main_model_to_obey(tmp_path):
    main = Main(*([[{"action": "files", "folder": "documents"}]] * 8), [{"action": "reply", "text": "listo"}])
    recovery = Script([{"action": "write_file", "path": "recovered.txt", "content": "hecho"}])
    agent = Agent(
        main,
        window,
        workspace=Workspace(tmp_path / "ws", engine=[]),
        recovery_provider=recovery,
        active=lambda: True,
    )
    status, text = asyncio.run(agent.run("crea un archivo de recuperación"))
    assert status == "Completado y verificado"
    assert "recovered.txt" in text
    assert (tmp_path / "ws" / "recovered.txt").read_text("utf-8") == "hecho"
    assert recovery.seen
