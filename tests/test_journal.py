import asyncio
import json

from freefall.agent import Agent
from freefall.journal import Journal
from freefall.workspace import Workspace


def test_journal_persists_the_current_objective_and_recovers_interrupted_state(tmp_path):
    path = tmp_path / "journal.json"
    journal = Journal(path)
    assert journal.begin("limpia el disco", "task-1") == "new"
    journal.record("tool", '{"action": "run"}', "ok", "se liberaron 2 GB", evidence=True)
    journal.finish("completed", "2 GB liberados")

    loaded = Journal(path)
    assert loaded.data["status"] == "completed"
    assert loaded.data["objective"] == "limpia el disco"
    assert "2 GB" in loaded.evidence()
    assert "2 GB" in loaded.render()


def test_an_unfinished_journal_is_interrupted_after_restart(tmp_path):
    path = tmp_path / "journal.json"
    journal = Journal(path)
    journal.begin("instala la aplicación", "task-1")
    journal.record("tool", '{"action": "run"}', "ok", "instalando")

    loaded = Journal(path)
    assert loaded.interrupted()
    assert "interrupted" in loaded.render()


def test_a_new_objective_archives_the_previous_records(tmp_path):
    path = tmp_path / "journal.json"
    journal = Journal(path)
    journal.begin("instala la aplicación", "task-1")
    journal.record("tool", '{"action": "run"}', "ok", "salida vieja", evidence=True)
    journal.finish("partial", "a medias")
    assert journal.begin("busca vuelos", "task-2") == "new"

    assert journal.data["objective"] == "busca vuelos"
    assert journal.data["records"] == []
    assert journal.data["previous"]["objective"] == "instala la aplicación"
    assert journal.data["previous"]["records"][0]["detail"] == "salida vieja"


def test_journal_redacts_credentials_and_typed_values(tmp_path):
    journal = Journal(tmp_path / "journal.json")
    journal.begin("prueba", "task-1")
    journal.record("tool", '{"action": "run"}', "FALLO", "key sk-abcdefghijklmnop")
    text = journal.render()
    assert "sk-abcdefghijklmnop" not in text
    assert "[redacted]" in text


def test_agent_resumes_an_interrupted_objective_with_a_recovery_note(tmp_path):
    path = tmp_path / "journal.json"
    first = Journal(path)
    first.begin("termina la instalación", "task-1")
    first.record("tool", '{"action": "run"}', "ok", "instalador iniciado")

    class Model:
        def __init__(self):
            self.replies = [[{"action": "reply", "text": "sigo"}]]
            self.seen = []

        async def stream(self, messages, images=()):
            self.seen.append(messages)
            for action in self.replies.pop(0):
                yield json.dumps(action) + "\n"

    async def window(_message):
        return {"ok": True, "elements": []}

    model = Model()
    agent = Agent(model, window, tmp_path / "history.jsonl", journal=Journal(path))
    assert asyncio.run(agent.run("termina la instalación")) == ("Respuesta", "sigo")
    assert "quedó interrumpido" in model.seen[0][1].content
    assert agent.task_id == "task-1"  # interrupted jobs stay visible to the recovery run


def test_agent_records_actions_and_closes_the_journal(tmp_path):
    journal = Journal(tmp_path / "journal.json")

    class Model:
        def __init__(self):
            self.replies = [
                [{"action": "list_files", "path": "."}],
                [{"action": "reply", "text": "vale"}],
            ]

        async def stream(self, messages, images=()):
            for action in self.replies.pop(0):
                yield json.dumps(action) + "\n"

    async def window(_message):
        return {"ok": True, "elements": []}

    (tmp_path / "projects").mkdir()
    agent = Agent(
        Model(),
        window,
        tmp_path / "history.jsonl",
        workspace=Workspace(tmp_path / "projects"),
        journal=journal,
    )
    assert asyncio.run(agent.run("recuerda el estado")) == ("Respuesta", "vale")
    assert journal.data["status"] == "completed"
    assert journal.data["objective"] == "recuerda el estado"
    assert any('"action": "list_files"' in row["action"] for row in journal.data["records"])
    phases = [row["phase"] for row in journal.data["records"] if '"action": "list_files"' in row["action"]]
    assert "attempted" in phases and "executed" in phases


def test_journal_keeps_attempted_executed_and_verified_evidence_separate(tmp_path):
    path = tmp_path / "journal.json"
    journal = Journal(path)
    journal.begin("libera espacio", "task-1")
    journal.record("tool", '{"action": "run"}', "intentado", "voy a medir", phase="attempted")
    journal.record("tool", '{"action": "run"}', "ok", "se liberaron 2 GB", phase="executed")
    journal.record("objective", "verify", "verified", "2 GB libres confirmados", evidence=True, phase="verified")
    journal.finish("completed", "2 GB liberados")

    loaded = Journal(path)
    phases = [row["phase"] for row in loaded.data["records"]]
    assert phases == ["attempted", "executed", "verified"]
    assert "[attempted/intentado]" in loaded.render()
    assert "[verified/verified]" in loaded.render()
    assert "2 GB libres confirmados" in loaded.evidence()


def test_a_malformed_phase_does_not_quarantine_the_journal(tmp_path):
    path = tmp_path / "journal.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "id": "x",
                "objective": "prueba",
                "task_id": "task-1",
                "status": "completed",
                "created": "2026-01-01T00:00:00+00:00",
                "updated": "2026-01-01T00:00:00+00:00",
                "summary": "",
                "records": [
                    {"at": "", "kind": "tool", "action": "run", "outcome": "ok", "detail": "hecho", "phase": ["bad"]}
                ],
                "previous": None,
            }
        )
    )
    loaded = Journal(path)
    assert loaded.data["records"][0]["phase"] == "executed"
    assert not list(tmp_path.glob("journal.json.corrupt-*"))
