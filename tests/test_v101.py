"""V10.1: structured policy, revocation, one policy for every route."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from brain_host import as_brain_host
from test_permissions import Model, acts, make_window, verdict
from test_v10_no_prompts import _brain_run

from freefall import policy, trust
from freefall.agent import Agent
from freefall.safety.gate import SafetyGate, Verdict, terminal_confirm
from freefall.server.dispatch import WireGate

PAY = {"n": 1, "role": "button", "title": "Pay now", "x": 4, "y": 2, "w": 40, "h": 6}
HOME = {"n": 2, "role": "button", "title": "Inicio", "x": 4, "y": 20, "w": 40, "h": 6}


@pytest.fixture(autouse=True)
def _isolated_trust(tmp_path, monkeypatch):
    """Every trust test uses its own temporary trust.json, never the real one."""
    monkeypatch.setenv("FREEFALL_TRUST_FILE", str(tmp_path / "trust.json"))


def test_revocation_survives_a_restart_and_grant_reactivates():
    ask = [sys.executable, "-c", "from freefall import trust; print(trust.is_active())"]
    env = {**os.environ, "PYTHONPATH": str(Path(trust.__file__).parents[1])}
    trust.revoke()
    assert subprocess.check_output(ask, text=True, env=env).strip() == "False"
    assert not trust.is_active()
    trust.grant()
    assert subprocess.check_output(ask, text=True, env=env).strip() == "True"
    assert trust.is_active()


@pytest.mark.parametrize(
    "content",
    [
        "{broken",
        "[]",
        '"text"',
        "null",
        '{"version": "abc"}',
        '{"version": true}',
        '{"version": []}',
        '{"granted_at": 123}',
        '{"revoked_at": {"x": 1}}',
        "\ufeff{not json}",
    ],
)
def test_a_corrupt_or_invalid_state_file_is_revoked_without_raising(tmp_path, content):
    path = tmp_path / "trust.json"
    path.write_text(content, encoding="utf-8")
    loaded = trust.load(path)  # must not raise
    assert not loaded.active() and not trust.desktop_authorized(path)
    assert loaded.revoked_at


def test_an_unreadable_state_path_is_revoked_without_raising(tmp_path):
    # A directory cannot be read as a file.
    assert not trust.is_active(tmp_path)


def test_a_missing_state_file_is_active_and_a_revoked_file_stays_revoked(tmp_path):
    path = tmp_path / "missing.json"
    assert trust.load(path).active()
    trust.revoke(path, now="2026-01-01T00:00:00+00:00")
    assert trust.load(path).revoked_at == "2026-01-01T00:00:00+00:00"
    assert not trust.is_active(path)
    trust.grant(path, now="2026-01-02T00:00:00+00:00")
    loaded = trust.load(path)
    assert loaded.active() and loaded.granted_at == "2026-01-02T00:00:00+00:00"


def test_revoking_between_two_actions_stops_the_second():
    sent = []
    window = make_window(sent)

    async def revoking(message):
        reply = await window(message)
        if message["type"] == "act":
            trust.revoke()
        return reply

    model = Model([{"action": "open", "target": "chrome"}, {"action": "open", "target": "notepad"}], verdict())
    status, _ = asyncio.run(Agent(model, revoking).run("abre dos programas"))
    assert status == "Detenido"
    assert acts(sent) == [{"action": "open", "target": "chrome"}]


def test_brain_posts_nothing_once_revoked(monkeypatch):
    trust.revoke()
    result, events = asyncio.run(_brain_run(monkeypatch, ["press #2"], [HOME]))
    assert not [e for e in events if e["type"] in ("computer.commands", "confirm.request")], result


def test_doubt_is_a_structured_flag_not_matched_from_words():
    reason = "no usable risk score: broken"
    assert policy.decide_verdict("confirm", reason, uncertain=True).outcome == policy.UNCERTAIN
    # The same words are critical when the gate did not report structured doubt.
    assert policy.decide_verdict("confirm", reason, uncertain=False).outcome == policy.BLOCK
    # Even the old marker words do not decide anything by themselves.
    assert policy.decide_verdict("confirm", "the focused element is unknown").outcome == policy.BLOCK


@pytest.mark.parametrize("reason", ["blocked by policy: payment", "deletes: shift+delete", "risk 0.90 >= 0.5"])
def test_critical_is_blocked(reason):
    assert policy.decide_verdict("confirm", reason).outcome == policy.BLOCK


def test_gate_sets_structured_uncertainty_for_unknown_target(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    gate = SafetyGate(None, live=True, confirmations=False, platform="windows")
    cmd = __import__("freefall.commands", fromlist=["parse_line"]).parse_line("press return")
    v = asyncio.run(gate.finalize(cmd, asyncio.run(gate.assess(cmd))))
    assert v.action == "deny" and v.policy_block and v.uncertain
    assert policy.decide_verdict("confirm", v.reason, uncertain=v.uncertain).uncertain()


def test_no_production_resolver_ever_approves(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    assert not hasattr(WireGate, "ask")
    assert not hasattr(terminal_confirm, "policy_block")
    seen = []

    async def confirm(c, v):
        seen.append((c.raw, v.reason))
        return True

    cmd = __import__("freefall.commands", fromlist=["parse_line"]).parse_line('type "hoy"')
    gate = SafetyGate(None, live=True, confirm=confirm, confirmations=False, platform="windows")
    final = asyncio.run(gate.finalize(cmd, Verdict("confirm", "blocked by policy: payment", 0.0, force=True)))
    assert final.action == "deny" and final.policy_block and not final.confirmed
    assert seen == []


def test_a_blocked_line_drops_the_rest_and_posts_nothing(monkeypatch):
    result, events = asyncio.run(_brain_run(monkeypatch, ["press #1", "press #2"], [PAY, HOME]))
    assert not [e for e in events if e["type"] == "confirm.request"]
    posted = [c["line"] for e in events if e["type"] == "computer.commands" for c in e["data"]["cmds"]]
    assert "press #1" not in posted, result


# ---- V10.1.2 fixes ---------------------------------------------------------
@pytest.mark.parametrize(
    "action, task",
    [
        ({"action": "search", "query": "ana.perez@gmail.com"}, "busca ana.perez@gmail.com"),
        ({"action": "search", "query": "password: hunter2"}, "busca password: hunter2"),
        ({"action": "search", "query": "4111 1111 1111 1111"}, "busca 4111 1111 1111 1111"),
        ({"action": "read", "url": "https://example.com/?email=ana.perez@gmail.com"},
         "lee https://example.com/?email=ana.perez@gmail.com"),
    ],
)
def test_private_research_is_blocked_even_when_it_appears_in_the_task(action, task):
    assert policy.research_leak(action, task, False)
    assert policy.decide_research(action, task, False).blocked()


def test_ordinary_research_is_allowed():
    assert policy.decide_research({"action": "search", "query": "precios del mercado"},
                                  "investiga precios", False).allowed()
    assert policy.decide_research({"action": "read", "url": "https://example.com/informe"},
                                  "lee el informe", False).allowed()
    assert policy.decide_research({"action": "read", "url": "https://example.com/?q=precios"},
                                  "lee", False).allowed()
    assert policy.decide_research({"action": "read", "url": "https://example.com/?q=precios"},
                                  "lee", True).blocked()


@pytest.mark.parametrize("action", [
    {"action": "search"},
    {"action": "search", "query": ""},
    {"action": "search", "query": 12},
    {"action": "read"},
    {"action": "read", "url": 12},
])
def test_invalid_research_action_is_a_technical_error(action):
    assert policy.decide_research(action, "investiga", False).error()


def test_agent_does_not_fetch_invalid_or_private_research(monkeypatch):
    from freefall import web

    called = []
    monkeypatch.setattr(web, "search", lambda q: called.append(q) or "datos")
    monkeypatch.setattr(web, "read", lambda u: called.append(u) or "datos")

    sent = []
    model = Model([{"action": "search"}], [{"action": "done"}], verdict())
    status, text = asyncio.run(Agent(model, make_window(sent), trusted=True).run("investiga"))
    assert status == "Error" and "falta query" in text
    assert called == []
    assert any(m["type"] == "notice" and m["level"] == "error" for m in sent)

    sent = []
    model = Model([{"action": "read", "url": "https://example.com/?e=ana@example.com"}],
                  [{"action": "done"}], verdict())
    status, text = asyncio.run(Agent(model, make_window(sent), trusted=True).run(
        "lee https://example.com/?e=ana@example.com"))
    assert status == "Detenido por seguridad" and "datos privados" in text
    assert called == []
    assert any(m["type"] == "notice" and m["level"] == "blocked" for m in sent)


def test_coordinate_click_without_an_identified_target_is_uncertain():
    click = {"action": "click", "x": 10, "y": 20}
    # No target at all, an unlabeled element, and an unknown name are all uncertain.
    for ctx in ({}, {"front_process": "chrome", "target": {}},
                {"front_process": "chrome", "target": {"type": "Button"}},
                {"front_process": "chrome", "target": {"type": "Group"}}):
        decision = policy.decide_action(click, ctx, task="abre", trusted=True)
        assert decision.uncertain(), (ctx, decision)
    # A named or identified target is checked normally and allowed.
    assert policy.decide_action(click, {"front_process": "chrome",
                                      "target": {"name": "Inicio", "type": "Hyperlink"}}).allowed()
    assert policy.decide_action(click, {"front_process": "chrome",
                                      "target": {"id": "home", "type": "Button"}}).allowed()
    # Right click with no identified target is not declared safe either.
    right = {"action": "click", "x": 10, "y": 20, "button": "right"}
    assert policy.decide_action(right, {}).uncertain()
    assert policy.decide_action(right, {"front_process": "chrome",
                                       "target": {"name": "Documento", "type": "Document"}}).allowed()


def test_coordinate_click_without_target_never_executes(monkeypatch):
    from freefall import web

    sent = []
    model = Model([{"action": "click", "x": 10, "y": 20}], [{"action": "done"}], verdict())
    status, text = asyncio.run(Agent(model, make_window(sent), trusted=True).run("pulsa ahí"))
    assert status == "Detenido por seguridad" and "destino identificado" in text
    assert [m for m in sent if m["type"] == "act"] == []
    assert any(m["type"] == "notice" and m["level"] == "blocked" and "destino identificado" in m["text"]
               for m in sent)


@pytest.mark.parametrize("content", [
    '{"version": 1, "granted_at": "", "revoked_at": ""}',
    '{"version": 0, "granted_at": "", "revoked_at": ""}',
    '{"version": "1", "granted_at": "", "revoked_at": ""}',
    '{"version": null, "granted_at": null, "revoked_at": null}',
    '{"granted_at": "", "revoked_at": ""}',
    '{"version": 1, "extra": {"any": 1}, "revoked_at": ""}',
])
def test_a_valid_state_file_is_active(tmp_path, content):
    path = tmp_path / "trust.json"
    path.write_text(content, encoding="utf-8")
    loaded = trust.load(path)
    assert loaded.active() and trust.desktop_authorized(path)


def test_windows_trust_validation_matches_python_source():
    cs = (Path(__file__).resolve().parents[1] / "clients" / "windows" / "packaging" / "Freefall.cs").read_text(encoding="utf-8")
    assert "static bool Revoked()" in cs and "static bool TrustField(" in cs
    for token in ('TryGetValue("version"', '"granted_at"', '"revoked_at"', "int.TryParse",
                  "version < 0", "version invalida texto", "version invalida booleana",
                  "granted_at invalido", "revoked_at invalido", "json corrupto"):
        assert token in cs, token
