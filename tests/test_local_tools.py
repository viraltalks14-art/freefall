"""Memory, project workspace and the agent's local tools. Plain unittest."""

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freefall import policy
from freefall.actions import DESKTOP_ACTIONS, LOCAL_ACTIONS
from freefall.agent import Agent
from freefall.memory import Memory
from freefall.plan import Plan
from freefall.workspace import TAINT, Workspace


class Model:
    def __init__(self, *turns):
        self.turns, self.prompts = list(turns), []

    async def stream(self, messages, images=()):
        self.prompts.append(messages[-1].content)
        yield "".join(json.dumps(a) for a in self.turns.pop(0))


async def window(message):
    return {"ok": True}


# Stand-in for Docker: logs its arguments and runs the inner command on the host.
# It proves the command line and the control flow, NOT the isolation.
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


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.engine = self.tmp / "engine.py"
        self.engine.write_text(ENGINE)
        self.ws = Workspace(self.tmp / "ws", [sys.executable, str(self.engine)])
        self.memory = Memory(self.tmp / "memory.json")

    def agent(self, model):
        return Agent(model, window, memory=self.memory, workspace=self.ws, active=lambda: True)


class MemoryTests(Base):
    def test_persist_update_delete(self):
        self.memory.remember("tienda", "usa SQLite")
        self.memory.remember("tienda", "usa Postgres")
        self.assertIn("Postgres", Memory(self.memory.path).recall("tienda"))
        self.assertNotIn("SQLite", self.memory.recall("tienda"))
        self.memory.forget("tienda")
        self.assertEqual(self.memory.recall("tienda"), "(vacía)")

    def test_secrets_refused(self):
        for text in ("la contraseña es hunter2", "tarjeta 4111 1111 1111 1111"):
            with self.assertRaises(ValueError):
                self.memory.remember("x", text)

    def test_damaged_file_kept(self):
        self.memory.path.write_text("{roto", "utf-8")
        self.assertEqual(self.memory.recall(), "(vacía)")
        self.assertTrue(list(self.tmp.glob("memory.json.corrupt-*")))


class WorkspaceTests(Base):
    def test_confined_and_secrets(self):
        for bad in ("../x", str(self.tmp / "x"), ".env", "a/.git/config", "k.pem", TAINT, "a:b"):
            with self.assertRaises(ValueError, msg=bad):
                self.ws.write_file(bad, "x")

    def test_overwrite_keeps_backup(self):
        self.ws.write_file("a.txt", "uno")
        self.ws.write_file("a.txt", "dos")
        backups = list((self.ws.root / ".freefall-backup").rglob("a.txt"))
        self.assertEqual([b.read_text() for b in backups], ["uno"])

    def test_container_is_locked_down(self):
        self.ws.write_file("p/a.py", "")
        line = " ".join(self.ws.container("python a.py", "p", "n"))
        for flag in ("--network none", "--cap-drop ALL", "--read-only", "no-new-privileges", "--pids-limit"):
            self.assertIn(flag, line)
        self.assertEqual(line.count("--mount"), 1)
        install = self.ws.container("npm install left-pad --ignore-scripts=false", "p", "n")
        self.assertIn("bridge", install)
        self.assertEqual(install[-1], "--ignore-scripts")

    def test_refused_commands(self):
        self.ws.write_file("p/a.py", "")
        for bad in (
            "rm -rf x",
            "powershell -c x",
            "git push",
            "git commit -m x",
            "git add .",
            "npm publish",
            "pip install https://x.test/a.whl",
        ):
            with self.assertRaises(ValueError, msg=bad):
                self.ws.container(bad, "p", "n")
        with self.assertRaises(ValueError):
            self.ws.container("python a.py", ".", "n")  # never the whole projects folder

    def test_no_engine_no_execution(self):
        self.ws.write_file("p/a.py", "")
        self.ws.engine = None
        with self.assertRaisesRegex(ValueError, "Docker"):
            self.ws.run("python a.py", "p")

    def test_timeout_and_revocation_kill_the_container(self):
        self.ws.write_file("p/s.py", "import time;time.sleep(3)")
        self.assertIn("tiempo agotado", self.ws.run("python s.py", "p", timeout=0.5)[1])
        self.assertIn("detenido", self.ws.run("python s.py", "p", active=lambda: False)[1])
        self.assertIn('["kill", "freefall-', Path(str(self.engine) + ".log").read_text())

    def test_command_output_is_bounded_in_memory(self):
        self.ws.write_file("p/flood.py", "import sys; sys.stdout.write('x' * 3_000_000)")
        ok, output = self.ws.run("python flood.py", "p", timeout=10)
        self.assertFalse(ok)
        self.assertIn("salida demasiado grande", output)
        self.assertLess(len(output), 7000)

    def test_command_output_keeps_the_beginning_and_the_end(self):
        self.ws.write_file("p/lines.py", "for i in range(4000):\n    print(f'linea {i:05d}')")
        ok, output = self.ws.run("python lines.py", "p")
        self.assertTrue(ok)
        self.assertIn("linea 00000", output)
        self.assertIn("linea 03999", output)
        self.assertIn("omitidos", output)

    def test_taint_stops_commands(self):
        self.ws.taint()
        with self.assertRaisesRegex(ValueError, "hostil"):
            self.ws.run("python -V", "p")


class PolicyAndAgentTests(Base):
    def test_local_actions_never_reach_the_window(self):
        self.assertFalse(LOCAL_ACTIONS & DESKTOP_ACTIONS)

    def test_policy(self):
        run = {"action": "run", "command": "python -V"}
        self.assertEqual(policy.decide_local(run).outcome, policy.ERROR)
        self.assertEqual(policy.decide_local(run, False, True).outcome, policy.ALLOW)
        self.assertEqual(policy.decide_local(run, True, True).outcome, policy.BLOCK)

    def test_write_run_verify_and_remember(self):
        model = Model(
            [
                {"action": "write_file", "path": "p/a.py", "content": "print(6*7)"},
                {"action": "run", "command": "python a.py", "folder": "p"},
            ],
            [{"action": "remember", "key": "a.py", "text": "imprime 42"}, {"action": "done", "summary": "ok"}],
            [{"action": "verdict", "status": "verified", "evidence": "salida del comando: 42"}],
        )
        status, _ = asyncio.run(self.agent(model).run("crea y prueba a.py"))
        self.assertEqual(status, "Completado y verificado")
        self.assertIn("42", model.prompts[1])
        self.assertIn("imprime 42", self.memory.recall("a.py"))

    def test_run_without_any_executor_is_a_technical_error(self):
        self.ws.engine = None
        self.ws.native = False
        outcome, text = asyncio.run(
            self.agent(Model()).local({"action": "run", "command": "python -V"}, False, "ejecuta")
        )
        self.assertEqual(outcome, policy.ERROR)
        self.assertIn("ejecutor", text)

    def test_rerun_allowed_after_fixing_the_code(self):
        def write(code):
            return {"action": "write_file", "path": "p/t.py", "content": code}

        run = {"action": "run", "command": "python t.py", "folder": "p"}
        model = Model(
            [write("exit(1)"), run],
            [write("exit(2)"), run],
            [write("print('bien')"), run],
            [{"action": "done", "summary": "ok"}],
            [{"action": "verdict", "status": "verified", "evidence": "resultado correcto"}],
        )
        status, _ = asyncio.run(self.agent(model).run("arregla"))
        self.assertEqual(status, "Completado y verificado")

    def test_same_failure_not_repeated_forever(self):
        bad = [{"action": "read_file", "path": "no.txt"}]
        model = Model(bad, bad, bad)
        status, _ = asyncio.run(self.agent(model).run("lee"))
        self.assertEqual(status, "Error")


class PlanTests(Base):
    def test_dependencies_evidence_and_restart(self):
        path = self.tmp / "tasks.json"
        plan = Plan(path)
        plan.set("a||investigar\nb|a|crear", "tienda")
        for args in (("b", "done", "x", True), ("a", "done", "", True), ("a", "done", "x", False)):
            with self.assertRaises(ValueError):
                plan.update(*args)
        plan.update("a", "done", "3 fuentes", True)
        again = Plan(path)
        self.assertEqual(again.pending(), ["b"])
        again.set("a||investigar\nb|a|crear con SQLite", "tienda")
        self.assertEqual(again.pending(), ["b"])  # finished work is not redone
        with self.assertRaises(ValueError):
            again.set("a|b|x\nb|a|y", "ciclo")

    def test_blocked_steps_are_visible_with_a_recovery_hint(self):
        plan = Plan(None)
        plan.set("a||uno", "x")
        for _ in range(3):
            plan.update("a", "failed", "", True)
        rendered = plan.render()
        assert "BLOQUEADOS: a" in rendered and "método nuevo" in rendered

    def test_agent_cannot_finish_early_and_resumes_after_restart(self):
        history = self.tmp / "h.jsonl"

        def agent(model):
            return Agent(model, window, history, memory=self.memory, workspace=self.ws, active=lambda: True)

        done = {"action": "done", "summary": "ok"}
        first = Model([{"action": "plan", "steps": "a||uno\nb|a|dos"}], [done], [done], [done])
        status, _ = asyncio.run(agent(first).run("haz dos cosas"))
        self.assertEqual(status, "Completado parcialmente")

        def step(key):
            return [
                {"action": "write_file", "path": f"p/{key}", "content": key},
                {"action": "step", "id": key, "status": "done", "evidence": "escrito"},
            ]

        second = Model(
            step("a") + step("b") + [done],
            [{"action": "verdict", "status": "verified", "evidence": "ambos pasos verificados"}],
        )
        status, _ = asyncio.run(agent(second).run("continúa"))
        self.assertEqual(status, "Completado y verificado")
        self.assertIn("OBJETIVO: haz dos cosas", second.prompts[0])


class SourceTests(Base):
    def test_report_cannot_cite_unread_urls_and_research_flows_to_files(self):
        def report(url):
            return {"action": "write_file", "path": "informes/m.md", "content": f"Precio: 9 € ({url})."}

        model = Model(
            [{"action": "read", "url": "https://real.example/precios"}],
            [report("https://inventada.example")],
            [report("https://real.example/precios")],
            [{"action": "done", "summary": "ok"}],
            [{"action": "verdict", "status": "verified", "evidence": "informe verificado"}],
        )
        with mock.patch("freefall.web.read", return_value="Plan básico 9 €"):
            status, _ = asyncio.run(self.agent(model).run("analiza precios"))
        self.assertEqual(status, "Completado y verificado")
        self.assertIn("fuentes no consultadas", model.prompts[2])
        self.assertNotIn("inventada", (self.ws.root / "informes/m.md").read_text("utf-8"))

    def test_download_rules(self):
        self.assertEqual(
            policy.decide_local(
                {"action": "download", "path": "a", "url": "https://x.example/?m=ana@example.com"}
            ).outcome,
            policy.BLOCK,
        )
        with self.assertRaises(ValueError):
            self.ws.save_download("x.exe", b"")


class MemoryDuplicateTests(Base):
    def test_same_subject_is_one_note(self):
        self.memory.remember("Tienda Estado", "v1")
        self.memory.remember("tienda  estado", "v2")
        self.assertNotIn("v1", self.memory.recall("tienda"))
