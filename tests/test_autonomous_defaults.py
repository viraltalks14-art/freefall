"""Autonomous no-prompt defaults for Freefall's shared safety policy."""

import asyncio

import brain_host
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import SafetyGate, Verdict


def test_configuration_defaults_to_autonomous_mode():
    assert Config().confirmations is False


def test_safety_gate_defaults_to_no_internal_confirmations():
    assert SafetyGate().confirmations is False


def test_conservative_noncritical_verdict_runs_without_prompt_by_default(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "windows")
    gate = SafetyGate(live=True, platform="windows")
    command = parse_line("press a")
    verdict = Verdict("confirm", "model risk threshold reached", 0.9)
    result = asyncio.run(gate.finalize(command, verdict))
    assert result.action == "allow"
    assert "confirmations off" in result.reason


def test_critical_action_is_blocked_without_prompt(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "windows")
    gate = SafetyGate(live=True, platform="windows")
    command = parse_line("press shift+delete")
    verdict = asyncio.run(gate.finalize(command, gate.rule_check(command)))
    assert verdict.action == "deny"
    assert verdict.policy_block is True


def test_uncertain_action_is_blocked_without_prompt(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "windows")
    gate = SafetyGate(live=True, platform="windows")
    command = parse_line("click 120 140")
    verdict = Verdict("confirm", "unknown target", 0.2, uncertain=True)
    result = asyncio.run(gate.finalize(command, verdict))
    assert result.action == "deny"
    assert result.policy_block is True
    assert result.uncertain is True


def test_remote_client_cannot_reenable_internal_confirmations(monkeypatch):
    import freefall.server.session as session_module

    monkeypatch.setattr(session_module, "load_task_modules", lambda: None)
    session = session_module.Session(Config())

    async def no_op_emit(*args, **kwargs):
        return None

    session.emit = no_op_emit
    asyncio.run(session.create({"modes": ["dry-run"], "confirmations": True}))
    assert session.confirmations is False


def test_stale_config_and_environment_cannot_reenable_internal_prompts(tmp_path, monkeypatch):
    from freefall.config import load_config

    config = tmp_path / "legacy.toml"
    config.write_text("confirmations = true\n", encoding="utf-8")
    monkeypatch.setenv("FREEFALL_CONFIRMATIONS", "true")
    loaded = load_config(config)
    assert loaded.confirmations is False
    assert "confirmations" not in loaded.named


def test_even_a_legacy_true_session_config_uses_autonomous_policy(monkeypatch):
    import freefall.server.session as session_module

    monkeypatch.setattr(session_module, "load_task_modules", lambda: None)
    session = session_module.Session(Config(confirmations=True))

    async def no_op_emit(*args, **kwargs):
        return None

    session.emit = no_op_emit
    asyncio.run(session.create({"modes": ["dry-run"], "confirmations": True}))
    assert session.confirmations is False
