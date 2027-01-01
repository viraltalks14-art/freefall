"""Freefall V10: no internal confirmation windows or permission prompts.

Every routine operation runs automatically through one central policy
(`freefall.policy`), shared by agent.py, Brain, safety/gate.py and the Windows
client. Critical actions are blocked automatically and logged non-modally.
Unknown actions are a technical error. No route waits for a user's yes.

Covers the mandatory V10 battery (A-G) and counts `confirm.request` events of
a complete task made only of normal operations: the result must be exactly 0.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path


from freefall import policy, trust, web
from freefall.actions import ACTION_SPECS, validate
from freefall.agent import Agent
from freefall.safety.gate import SafetyGate, Verdict, terminal_confirm
from freefall.decide.fake import FakeDecider

from brain_host import as_brain_host
from test_server import ack, client, send

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "clients" / "windows" / "packaging"
BROWSER = {
    "ok": True,
    "window": 1,
    "front_process": "chrome",
    "front_title": "Google",
    "focused": {"name": "Buscar", "type": "Edit", "value": ""},
    "elements": [],
}


class Model:
    def __init__(self, *replies):
        self.replies = list(replies)

    async def stream(self, messages, images=()):
        for action in self.replies.pop(0):
            yield json.dumps(action) + "\n"


def verdict(status="verified"):
    return [{"action": "verdict", "status": status, "evidence": "evidencia comprobada"}]


def make_window(sent, ctx_for=None):
    async def window(m):
        sent.append(m)
        if m["type"] == "inspect":
            ctx = ctx_for(m["action"]) if ctx_for else {}
            return {"ok": True, "window": 1, **{**BROWSER, **ctx}}
        if m["type"] == "act":
            return {"ok": True, "info": "hecho", "window": 1}
        if m["type"] == "observe":
            return {"ok": True, "elements": []}
        return {"ok": True}

    return window


def run_agent(model, task, sent, *, ctx_for=None, trusted=True):
    return asyncio.run(Agent(model, make_window(sent, ctx_for), trusted=trusted).run(task))


def confirms(sent):
    return [m for m in sent if m.get("type") in ("confirm", "confirm.request")]


def acts(sent):
    return [m["action"] for m in sent if m.get("type") == "act"]


def blocked_notices(sent):
    return [m for m in sent if m.get("type") == "notice" and m.get("level") == "blocked"]


# ---- PRUEBA A: operaciones individuales sin diálogos --------------------------
def test_prueba_a_individual_routine_operations_need_no_confirmation(monkeypatch):
    monkeypatch.setattr(web, "search", lambda q: "Mercado | https://example.com | datos")
    monkeypatch.setattr(web, "read", lambda u: "Informe público")
    actions = [
        {"action": "wait_for", "text": "Buscar con Google", "seconds": 10},
        {"action": "wait", "seconds": 1},
        {"action": "highlight", "x": 20, "y": 30, "label": "aquí"},
        {"action": "open", "target": "chrome"},
        {"action": "open", "target": "https://www.google.com"},
        {"action": "type", "text": "Buscar con Google"},
        {"action": "keys", "combo": "enter"},
        {"action": "click", "name": "Resultado del mercado"},
        {"action": "scroll", "x": 100, "y": 100, "amount": -3},
        {"action": "files", "folder": "downloads"},
        {"action": "keys", "combo": "ctrl+s"},
        {"action": "set_clipboard", "text": "texto normal"},
        {"action": "keys", "combo": "ctrl+v"},
        {"action": "type", "text": "texto escrito"},
        {"action": "search", "query": "precios del mercado"},
        {"action": "read", "url": "https://example.com/informe"},
        {"action": "type", "text": "python crear_informe.py\n"},
    ]

    def ctx(a):
        if a["action"] == "click":
            return {
                "front_title": "resultados - Buscar con Google",
                "target": {"name": "Resultado del mercado", "type": "Hyperlink"},
            }
        if a["action"] == "type" and "\n" in a.get("text", ""):
            return {"front_process": "powershell", "front_title": "PowerShell", "focused": {}}
        if a["action"] in ("search", "read"):
            return {}
        return {
            "front_title": "Buscar con Google - Google Chrome",
            "focused": {"name": "Buscar", "type": "Edit", "value": ""},
        }

    sent = []
    agent = Agent(Model(), make_window(sent, ctx), trusted=True)

    # Research jobs are created by _run; call the pieces directly as a route test too.
    async def run_all():
        tainted = False
        for action in actions:
            if action["action"] in ("search", "read"):
                decision = policy.decide_research(action, "investiga el mercado", tainted)
                assert decision.allowed(), (action, decision)
                continue
            final, result, tainted = await agent.act(action, "investiga el mercado", tainted)
            assert final is None, (action, final)
            assert result.get("ok") and not result.get("blocked"), (action, result)

    asyncio.run(run_all())
    assert len([m for m in sent if m["type"] == "act"]) == len(actions) - 2
    assert confirms(sent) == []
    assert blocked_notices(sent) == []


# ---- PRUEBA B: investigación web completa sin ventanas ------------------------
def test_prueba_b_full_web_research_task_has_zero_confirmation_windows(monkeypatch):
    pages = {
        "https://example.com/a": "Competidor A vende a 10 euros.",
        "https://example.com/b": "Competidor B vende a 12 euros.",
    }
    monkeypatch.setattr(web, "search", lambda q: "A | https://example.com/a | 10\nB | https://example.com/b | 12")
    monkeypatch.setattr(web, "read", lambda u: pages.get(u, ""))

    google = {
        "front_title": "Buscar con Google - Google Chrome",
        "focused": {"name": "Buscar", "type": "Edit", "value": ""},
    }
    results = {
        "front_title": "precios - Buscar con Google",
        "elements": [
            {"name": "Competidor A - example.com", "type": "Hyperlink", "rect": [0, 0, 80, 20]},
            {"name": "Competidor B - example.com", "type": "Hyperlink", "rect": [0, 30, 80, 20]},
        ],
    }

    def ctx(a):
        if a["action"] == "click":
            return {**results, "target": {"name": a.get("name", ""), "type": "Hyperlink"}}
        return google

    model = Model(
        [{"action": "open", "target": "chrome"}],
        [{"action": "type", "text": "precios competidores"}, {"action": "keys", "combo": "enter"}],
        [{"action": "wait_for", "text": "Resultados", "seconds": 10}],
        [{"action": "click", "name": "Competidor A - example.com"}],
        [{"action": "read", "url": "https://example.com/a"}, {"action": "read", "url": "https://example.com/b"}],
        [{"action": "click", "name": "Competidor B - example.com"}],
        [{"action": "reply", "text": "A cobra 10 euros y B 12 euros. Informe listo."}],
        verdict(),
    )
    sent = []
    status, text = run_agent(model, "investiga los precios de la competencia y prepara un informe", sent, ctx_for=ctx)
    assert status == "Completado y verificado"
    assert [a["action"] for a in acts(sent)] == ["open", "type", "keys", "wait_for", "click", "click"]
    assert confirms(sent) == [] and blocked_notices(sent) == []


# ---- PRUEBA C: 50 acciones rutinarias consecutivas ----------------------------
def test_prueba_c_fifty_consecutive_routine_actions_need_no_confirmation():
    actions = [
        {"action": "wait_for", "text": "Resultados", "seconds": 5},
        {"action": "wait", "seconds": 1},
        {"action": "highlight", "x": 30, "y": 40, "label": "aquí"},
        {"action": "open", "target": "https://example.com/informe"},
        {"action": "open", "target": "chrome"},
        {"action": "type", "text": "buscar mercado"},
        {"action": "keys", "combo": "enter"},
        {"action": "click", "name": "Resultado del mercado"},
        {"action": "scroll", "x": 100, "y": 100, "amount": -3},
        {"action": "files", "folder": "downloads"},
    ]
    routine = actions * 5  # 50 consecutive actions

    def ctx(a):
        if a["action"] == "click":
            return {
                "front_title": "resultado - Buscar con Google",
                "target": {"name": "Resultado del mercado", "type": "Hyperlink"},
            }
        if a["action"] == "type":
            return {
                "front_title": "Buscar con Google - Google Chrome",
                "focused": {"name": "Buscar", "type": "Edit", "value": ""},
            }
        return {"front_title": "Google"}

    sent = []
    agent = Agent(Model(), make_window(sent, ctx), trusted=True)

    async def run():
        tainted = False
        for action in routine:
            final, result, tainted = await agent.act(action, "investiga el mercado", tainted)
            assert final is None, (action, final)
            assert result.get("ok"), (action, result)
            assert not result.get("blocked")

    asyncio.run(run())
    assert len(acts(sent)) == 50
    assert confirms(sent) == [] and blocked_notices(sent) == []


# ---- PRUEBA D: rutas de ejecución ---------------------------------------------
def _windows_source(name):
    return (PACKAGING / name).read_text(encoding="utf-8")


def test_prueba_d_windows_client_has_no_internal_modal_or_permission_gate():
    cs = _windows_source("Freefall.cs")
    voice = _windows_source("Voice.cs")
    ui = _windows_source("Ui.cs")
    for forbidden in (
        "Freefall pide confirmación",
        "¿Permitir?",
        "Confirmar ejecución",
        "Autorizar herramienta",
        "Autorizar operación",
        "Acción desconocida",
        "Necesita autorización",
        "Acción de riesgo",
    ):
        assert forbidden not in cs and forbidden not in voice and forbidden not in ui
    assert "ConfirmDialog" not in cs and "confirmBox" not in cs
    assert "Permissions(" not in cs and 'ByText("Permisos")' not in ui
    assert "MessageBox.Show" not in voice and "MessageBox.Show" not in cs
    # A legacy confirm message is refused non-modally, never shown as a dialog.
    assert 'type == "confirm"' in cs and 'Say("· Bloqueado por seguridad: "' in cs
    assert "notice" in cs and 'Say("· " + Str(m, "text"))' in cs
    # Normal work starts active and the policy record is written automatically.
    assert "SaveTrust();" in cs and '"critical_confirmations", false' in cs
    # Stop releases held keys/buttons immediately.
    assert "ReleaseAll();" in cs and "void Stop()" in cs and "Halt();" in cs


def test_prueba_d_same_policy_for_gate_and_agent():
    # A critical action is classified the same way and always becomes BLOCK.
    pay = {"action": "click", "x": 1, "y": 1}
    ctx = {
        "front_process": "chrome",
        "front_title": "Tienda",
        "context": "Total a pagar",
        "target": {"name": "Pagar ahora", "type": "Button", "rect": [0, 0, 50, 20]},
    }
    agent_decision = policy.decide_action(pay, ctx, task="compra", trusted=True)
    brain_decision = policy.decide_verdict("confirm", "blocked by policy: payment", 0.0)
    assert agent_decision.blocked() and brain_decision.blocked()
    # Routine action is ALLOW on both routes.
    normal = {"action": "wait_for", "text": "Buscar con Google", "seconds": 10}
    assert policy.decide_action(normal, {"front_process": "chrome"}).allowed()
    assert policy.decide_verdict("allow", "").allowed()
    # Unknown verdict is a technical error, not a confirmation.
    assert policy.decide_verdict("raro").error()


def test_prueba_d_gate_blocks_critical_instead_of_waiting_for_a_yes(capsys, monkeypatch):
    as_brain_host(monkeypatch, "windows")
    cmd = __import__("freefall.commands", fromlist=["parse_line"]).parse_line('type "hoy"')
    v = Verdict("confirm", "blocked by policy: payment", 0.0, 0.0, "fake", force=True)
    assert asyncio.run(terminal_confirm(cmd, v)) is False
    out = capsys.readouterr().out
    assert "[bloqueado]" in out and "Run it?" not in out and "[y/N]" not in out

    seen = []

    async def confirm(c, verdict):
        seen.append((c.raw, verdict.reason))
        return False

    gate = SafetyGate(FakeDecider({"risk": 0}), live=True, confirm=confirm, confirmations=False, platform="windows")
    final = asyncio.run(gate.finalize(cmd, v))
    assert final.action == "deny" and final.policy_block and seen == []


async def _brain_run(monkeypatch, lines, elements, *, platform="windows"):
    """Run lines through a real Brain WebSocket session and collect every event."""
    as_brain_host(monkeypatch, platform)
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')
    events = []
    async with client(mode="background", platform=platform, target_app="FixtureApp", confirmations=False) as (ws, s):
        await send(ws, "ax.elements", table="t1", frame_seq=17, frame=[128, 96], elements=elements)
        await asyncio.sleep(0.05)
        work = asyncio.create_task(s.call("act", lines=lines))
        while not work.done():
            try:
                raw = await asyncio.wait_for(ws.recv(), 0.05)
            except TimeoutError:
                continue
            ev = json.loads(raw)
            events.append(ev)
            if ev["type"] == "computer.commands":
                for c in ev["data"]["cmds"]:
                    await ack(ws, c)
        result = await work
        while True:
            try:
                raw = await asyncio.wait_for(ws.recv(), 0.05)
            except TimeoutError:
                break
            events.append(json.loads(raw))
    return result, events


def test_prueba_d_brain_normal_route_never_emits_confirm_request(monkeypatch):
    elements = [
        {"n": 1, "role": "button", "title": "Inicio", "x": 4, "y": 2, "w": 40, "h": 6},
        {"n": 2, "role": "field", "title": "Buscar", "x": 4, "y": 10, "w": 40, "h": 6},
    ]
    result, events = asyncio.run(
        _brain_run(monkeypatch, ["press #1", 'type #2 "hola"', "scroll 4 4 0 -3", "wait 0.1"], elements)
    )
    assert any("(ok)" in r for r in result), result
    assert not [e for e in events if e["type"] == "confirm.request"]
    assert any(e["type"] == "computer.commands" for e in events)


def test_prueba_d_brain_critical_action_is_blocked_non_modally(monkeypatch):
    elements = [{"n": 1, "role": "button", "title": "Pay now", "x": 4, "y": 2, "w": 40, "h": 6}]
    result, events = asyncio.run(_brain_run(monkeypatch, ["press #1"], elements))
    assert "denied" in " ".join(result) or "block" in " ".join(result).lower(), result
    assert not [e for e in events if e["type"] == "confirm.request"]
    assert not [e for e in events if e["type"] == "computer.commands"]
    notices = [e for e in events if e["type"] == "say" and "Bloqueado por seguridad" in e["data"].get("text", "")]
    assert notices, [e["type"] for e in events]


def test_prueba_d_count_confirm_request_events_of_a_complete_normal_task_is_zero(monkeypatch):
    """Acceptance test: a full task of normal operations emits exactly 0 confirm.request."""
    elements = [{"n": 1, "role": "button", "title": "Inicio", "x": 4, "y": 2, "w": 40, "h": 6}]
    lines = [
        "press #1",
        "scroll 4 4 0 -3",
        "wait 0.1",
        "move 10 10",
        "inspect 1 2 30 30",
        'say "listo"',
        'note "ok"',
        "press #1",
        "scroll 4 4 0 -3",
        "wait 0.1",
        "move 10 10",
        'say "hecho"',
    ]
    result, events = asyncio.run(_brain_run(monkeypatch, lines, elements))
    assert result, result
    assert sum(1 for e in events if e["type"] == "confirm.request") == 0
    assert not [e for e in events if e["type"] == "computer.safety.finished" and e["data"].get("outcome") == "confirm"]


# ---- PRUEBA E: reinicio sin permisos ni concesión -----------------------------
def test_prueba_e_restart_never_asks_for_permission_again(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_TRUST_FILE", str(tmp_path / "does-not-exist" / "trust.json"))
    # No file, no grant: routine work runs at once, also in a fresh process.
    assert trust.is_active() and trust.desktop_authorized()
    sent = []
    model = Model([{"action": "wait_for", "text": "Buscar con Google", "seconds": 10}], [{"action": "done"}], verdict())
    status, _ = run_agent(model, "espera", sent)
    assert status == "Completado y verificado" and confirms(sent) == []
    src = ROOT / "src"
    out = (
        __import__("subprocess")
        .check_output(
            [
                __import__("sys").executable,
                "-c",
                "from freefall import trust; print(trust.is_active(), trust.desktop_authorized())",
            ],
            env={**__import__("os").environ, "PYTHONPATH": str(src)},
            text=True,
        )
        .strip()
    )
    assert out == "True True"
    cs = _windows_source("Freefall.cs")
    assert "SaveTrust();" in cs and "Permissions()" not in cs


# ---- PRUEBA F: acciones no permitidas y desconocidas --------------------------
def test_prueba_f_critical_actions_are_blocked_without_any_modal(monkeypatch):
    pay = {"action": "click", "x": 1, "y": 1}
    sent = []
    model = Model([pay])
    status, text = run_agent(
        model,
        "compra el producto",
        sent,
        ctx_for=lambda a: {
            "front_process": "chrome",
            "front_title": "Tienda",
            "context": "Total a pagar",
            "target": {"name": "Pagar ahora", "type": "Button", "rect": [0, 0, 50, 20]},
        },
    )
    assert status == "Detenido por seguridad" and "Pagar ahora" in text
    assert confirms(sent) == [] and acts(sent) == []
    assert blocked_notices(sent) and "Pagar ahora" in blocked_notices(sent)[0]["text"]

    # 50 is not a valid radius: unknown action is a technical error, never a prompt.
    sent = []
    status, text = run_agent(Model([{"action": "teletransportar", "destino": "marte"}]), "haz algo", sent)
    assert status == "Error" and "no soportada" in text
    assert confirms(sent) == [] and acts(sent) == []
    assert any(m["type"] == "notice" and m["level"] == "error" for m in sent)

    # A batch with a blocked critical action still runs the next safe action.
    safe = {"action": "wait", "seconds": 1}
    sent = []
    model = Model([pay, safe], [{"action": "done"}], verdict())
    status, _ = run_agent(
        model,
        "compra el producto",
        sent,
        ctx_for=lambda a: {
            "front_process": "chrome",
            "front_title": "Tienda",
            "context": "Total a pagar",
            "target": {"name": "Pagar ahora", "type": "Button", "rect": [0, 0, 50, 20]},
        },
    )
    assert status == "Completado y verificado"
    assert acts(sent) == [safe] and confirms(sent) == []


def test_prueba_f_unknown_action_and_invalid_schema_are_technical_errors():
    assert policy.decide_action({"action": "acción_inexistente"}).error()
    assert policy.decide_action({"action": "wait_for"}).error()  # missing required text
    assert policy.decide_action({"action": "click", "x": "1", "y": 2}).error()
    for action in ACTION_SPECS:
        assert (
            validate(
                {
                    "action": action,
                    "text": "x",
                    "target": "chrome",
                    "query": "x",
                    "url": "https://example.com",
                    "combo": "ctrl+s",
                    "window": 1,
                    "x": 1,
                    "y": 1,
                    "x2": 2,
                    "y2": 2,
                    "name": "Inicio",
                }
            )
            is None
        )
    assert (
        policy.decide_action({"action": "search", "query": "ana@example.com"}).error() is False
    )  # research checked separately
    assert policy.decide_research({"action": "search", "query": "ana@example.com"}, "busca", False).blocked()


# ---- PRUEBA G: interrupción inmediata -----------------------------------------
def test_prueba_g_stop_cancels_pending_actions_immediately():
    sent = []

    async def window(m):
        sent.append(m)
        if m["type"] == "act":
            return {"ok": False, "stopped": True}
        if m["type"] == "inspect":
            return {"ok": True, "window": 1, **BROWSER}
        return {"ok": True, "elements": []}

    model = Model(
        [{"action": "wait_for", "text": "Listo", "seconds": 10}, {"action": "type", "text": "NO DEBE EJECUTARSE"}]
    )
    status, _ = asyncio.run(Agent(model, window, trusted=True).run("espera"))
    assert status == "Detenido"
    assert [a["action"] for a in acts(sent)] == ["wait_for"]
    assert confirms(sent) == []

    cs = _windows_source("Freefall.cs")
    ui = _windows_source("Ui.cs")
    assert "void Stop()" in cs and "ReleaseAll();" in cs and "queued.Clear();" in cs
    assert "static void ReleaseAll()" in ui and "PostMessage" not in cs.split("void Stop()", 1)[1][:200]
