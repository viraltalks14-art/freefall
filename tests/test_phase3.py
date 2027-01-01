import http.server
import os
import threading
from pathlib import Path

import pytest

from freefall import claims
from freefall.browser import Browser, find_browser
from freefall.memory import Memory
from freefall.plan import Plan
from freefall import web
from freefall.policy import BLOCK, decide_local
from freefall.workspace import Workspace


def test_blocked_step_recovers_with_limits(tmp_path):
    plan = Plan(tmp_path / "p.json")
    plan.set("a||x", "g")
    for turn in range(3):
        for _ in range(3):
            plan.update("a", "failed", "e", False)
        with pytest.raises(ValueError):
            plan.update("a", "done", "ok", True)
        if turn < 2:
            assert plan.update("a", "pending", f"otro {turn}", False) == "a: pending"
    with pytest.raises(ValueError):
        plan.update("a", "pending", "otro más", False)
    assert plan.unblock() == []  # the explicit retry cannot reset an exhausted recovery budget
    assert Plan(tmp_path / "p.json").data["steps"]["a"]["status"] == "blocked"


def test_new_goal_does_not_reuse_completed_steps(tmp_path):
    plan = Plan(tmp_path / "p.json")
    plan.set("a||crear el proyecto", "primer objetivo")
    plan.update("a", "done", "proyecto creado", True)
    plan.set("a||crear el proyecto", "segundo objetivo")
    assert plan.pending() == ["a"]
    assert plan.data["sources"] == []


def test_browser_snapshot_redacts_sensitive_values(tmp_path):
    browser = Browser.__new__(Browser)
    browser.evaluate = lambda _script: {
        "url": "https://example.test/",
        "title": "Formulario",
        "text": "",
        "elements": [
            {"ref": 1, "name": "Número de tarjeta", "type": "text", "value": "4111111111111111"},
            {"ref": 2, "name": "Correo electrónico", "type": "email", "value": "persona@example.com"},
            {"ref": 3, "name": "Buscar", "type": "text", "value": "gatos"},
        ],
    }
    page = browser.snapshot()
    values = [element["value"] for element in page["elements"]]
    assert values == ["[oculto]", "[oculto]", "gatos"]


def test_browser_submit_protects_forms_with_card_fields():
    browser = Browser.__new__(Browser)
    browser.evaluate = lambda _script: {
        "type": "submit",
        "hints": "submit",
        "label": "Enviar",
        "formText": "https://example.test/pay",
        "formFields": ["text cardNumber", "submit send"],
    }
    assert browser._element(1)["secretForm"] is True


def test_web_urls_cannot_embed_credentials():
    with pytest.raises(ValueError, match="credenciales"):
        web.check_url("https://usuario:secreto@example.com/path")


def test_figures_need_their_source():
    texts = {"https://a.es/x": "El plan cuesta 1.200 € y crece un 5 %"}
    assert not claims.unsupported("Cuesta 1200 € y crece 5% https://a.es/x.", texts)
    assert claims.unsupported("Cuesta 900 € https://a.es/x", texts)
    assert claims.unsupported("Cuesta 1200 €", texts)
    assert not claims.unsupported("1. Margen 40 % (estimación)\nDesde 2026 hay 3 rivales", texts)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_links_and_backups_are_refused(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "out").symlink_to(tmp_path / "b")
    for bad in ("a/out/f.txt", ".freefall-backup/1/f"):
        with pytest.raises(ValueError):
            ws.write_file(bad, "x")
    (tmp_path / "a" / ".git" / "hooks").mkdir(parents=True)
    assert any("/work/.git,readonly" in x for x in ws.container("git status", "a", "n"))


def test_memory_warns_about_similar_notes(tmp_path):
    memory = Memory(tmp_path / "m.json")
    memory.remember("tienda precio envío", "5 €")
    assert "contradice" in memory.remember("precio envío actual", "7 €")


def test_hostile_task_cannot_drive_forms():
    assert decide_local({"action": "browser", "op": "click", "ref": 1}, True).outcome == BLOCK


PAGE = """<form action="/send"><label>Nombre <input name=n></label>
<select name=c><option>Rojo</option><option>Azul</option></select>
<label>Clave <input type=password name=p></label></form>
<form action="/ok"><input name=q aria-label=Busca><button>Buscar</button></form><button>Pagar ahora</button>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGE if self.path == "/" else f"<p>Recibido {self.path}</p>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


def chromium():
    found = sorted(Path("/opt/pw-browsers").glob("chromium-*/chrome-linux*/chrome"))
    return str(found[-1]) if found else find_browser()


@pytest.mark.skipif(not chromium(), reason="no Chromium or Edge")
def test_real_browser_forms(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_BROWSER", chromium())
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def local_only(url):
        if not url.startswith("http://127.0.0.1"):
            raise ValueError("fuera")

    extra = ("--no-sandbox", "--no-proxy-server") if os.name != "nt" else ()
    browser = Browser(tmp_path, check=local_only, headless=True, extra=extra)
    try:
        try:
            page = browser.act("goto", f"http://127.0.0.1:{server.server_port}/")
        except ValueError as exc:
            if "ERR_BLOCKED_BY_ADMINISTRATOR" in str(exc):
                pytest.skip("una política empresarial del entorno bloquea todas las URL de Chromium")
            raise
        ref = {(e["name"] or e["type"]).split()[0]: str(e["ref"]) for e in page["elements"]}
        browser.act("fill", ref=ref["Nombre"], value="Ana")
        browser.act("select", ref=ref["Rojo"] if "Rojo" in ref else "2", value="Azul")
        for args in (("fill", "", ref["Clave"], "x"), ("click", "", ref["Pagar"], "")):
            with pytest.raises(ValueError, match="BLOQUEADO"):
                browser.act(*args)
        browser.act("fill", ref=ref["Busca"], value="gatos")
        done = browser.act("click", ref=ref["Buscar"])
        assert "Recibido /ok?q=gatos" in done["text"]
        with pytest.raises(ValueError):
            browser.act("goto", "http://10.0.0.1/")
    finally:
        browser.close()
        server.shutdown()


def test_agent_drives_browser_and_checks_report(tmp_path):
    """Fake model and fake browser: proves the wiring inside the agent, not a real page."""
    import asyncio
    import json

    from freefall.agent import Agent

    class Model:
        turns = [
            [{"action": "browser", "op": "goto", "url": "https://a.es/"}],
            [{"action": "write_file", "path": "informes/r.md", "content": "Precio 99 € https://a.es/"}],
            [{"action": "write_file", "path": "informes/r.md", "content": "Precio 45 € https://a.es/"}],
            [{"action": "done", "summary": "ok"}],
            [{"action": "verdict", "status": "verified", "evidence": "informe verificado"}],
        ]

        async def stream(self, messages, images=()):
            yield "".join(json.dumps(a) for a in self.turns.pop(0))

    class Fake:
        def act(self, op, url="", ref=0, value=""):
            return {"url": url, "title": "t", "text": "Precio 45 €", "elements": []}

    async def window(message):
        return {"ok": True}

    agent = Agent(Model(), window, workspace=Workspace(tmp_path, ["x"]), browser=Fake(), active=lambda: True)
    assert asyncio.run(agent.run("investiga el precio"))[0] == "Completado y verificado"
    assert "45" in (tmp_path / "informes" / "r.md").read_text("utf-8")
