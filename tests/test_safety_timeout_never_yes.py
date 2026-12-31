"""A safety question that runs out of time is never a yes, and no capture
setting widens what is captured.

The range checks in load_config (public #1544) refuse a risk_timeout_s that
expires at once. These pin what an expired safety question does in either
place it can expire: the risk score falls back to the offline check (never to
the late decider's answer), and a confirmation nobody answered is a denial.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from freefall.commands import parse_line
from freefall.config import ConfigError, load_config
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import SafetyGate, Verdict
from freefall.server.dispatch import WireGate

from brain_host import as_brain_host


def run(coro):
    return asyncio.run(coro)


def test_a_risk_timeout_from_the_config_never_takes_the_late_answer(tmp_path, monkeypatch):
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / "freefall.toml"
    path.write_text("risk_timeout_s = 0.05\n")
    cfg = load_config(path)
    # The decider would say "no risk", but only after the timeout: its answer
    # is not used, the offline check reads the payment and the gate asks.
    gate = SafetyGate(FakeDecider({"risk": 0}, delay_s=0.5), timeout_s=cfg.risk_timeout_s, platform="macos")
    v = run(gate.check(parse_line('type "send the payment now"')))
    assert v.backend.startswith("local (decider failed: TimeoutError")
    assert v.action == "confirm" and v.risk == 1.0


@pytest.mark.parametrize("answer", [None, False])
def test_a_confirmation_with_no_yes_is_a_denial(answer, monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def confirm(cmd, verdict):
        return answer

    gate = SafetyGate(FakeDecider({"risk": 0}), live=True, confirm=confirm, platform="macos")
    v = run(gate.finalize(parse_line('type "send the payment now"'), Verdict("confirm", "risky", 0.9, critical=True)))
    assert v.action == "deny"


def test_a_confirmation_that_times_out_is_a_denial(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def confirm(cmd, verdict):
        raise TimeoutError

    gate = SafetyGate(FakeDecider({"risk": 0}), live=True, confirm=confirm, platform="macos")
    v = run(gate.finalize(parse_line('type "send the payment now"'), Verdict("confirm", "risky", 0.9, critical=True)))
    assert v.action == "deny" and v.policy_block
    assert "bloqueado por seguridad" in v.reason


class _Session:
    """A session that records any request; V10.1 must never send one."""

    cmd_id = "c1"
    state = {"held": []}

    def __init__(self, reply):
        self.reply = reply
        self.labels = []
        self.requests = []
        self.events = []

    async def label(self, value):
        self.labels.append(value)

    async def emit(self, kind, **data):
        self.events.append((kind, data))

    async def request(self, key, kind, timeout, **data):
        self.requests.append((key, kind, data))
        return self.reply


@pytest.mark.parametrize("reply", [None, False, "yes", 1, {"ok": True}])
def test_an_unanswered_or_odd_wire_confirmation_is_no(reply):
    # V10.1 removes WireGate.ask and confirm.request: every confirmation is denied.
    assert not hasattr(WireGate, "ask")
    gate = object.__new__(WireGate)
    gate.s = _Session(reply)
    gate.held = set()
    gate._lock = asyncio.Lock()
    gate.line = SimpleNamespace(text="", overflow=False)
    gate.confirmations = True
    gate.platform = "macos"
    v = run(gate.finalize(parse_line('type "send the payment now"'), Verdict("confirm", "risky", 0.9, critical=True)))
    assert v.action == "deny" and v.policy_block
    assert gate.s.requests == []
    assert any(k == "say" and "Bloqueado" in d.get("text", "") for k, d in gate.s.events)


def test_a_refused_display_is_an_error_not_the_display_under_the_cursor(monkeypatch):
    # Refused, never coerced to 0 (whichever display the pointer is on).
    monkeypatch.setenv("FREEFALL_DISPLAY", "-1")
    with pytest.raises(ConfigError):
        load_config()


def test_a_working_directory_config_still_cannot_pick_the_display(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "freefall.toml").write_text("display = 2\n")
    monkeypatch.chdir(repo)
    cfg = load_config()
    assert cfg.display == 0
    assert "ignoring display" in capsys.readouterr().err


def test_excluded_apps_survive_a_capture_config(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / "freefall.toml"
    path.write_text(
        "fps = 2\njpeg_quality = 50\nmax_edge = 800\nchange_threshold = 0\nheartbeat_s = 0\n"
        'exclude_bundle_ids = ["com.example.bank"]\n'
    )
    cfg = load_config(path)
    assert cfg.exclude_bundle_ids == ["com.example.bank"]
    assert cfg.max_edge == 800
