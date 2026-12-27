"""V10 secure-field policy: dependent Return/Space actions never ask or type."""

from types import SimpleNamespace

import pytest

from freefall.brain.loop import Brain
from freefall.commands import parse_line
from freefall.safety.gate import Verdict


@pytest.mark.parametrize("line", ["press return", "press enter", "press space"])
def test_secure_focus_blocks_followup_focus_key_without_confirmation(line):
    brain = SimpleNamespace(_secure_focus=True)
    command = parse_line(line)
    assert command is not None

    verdict = Brain._secure_focus_asks(brain, command, Verdict("allow", "routine"))

    assert verdict.action == "deny"
    assert verdict.policy_block is True
    assert verdict.critical is True
    assert verdict.confirmed is False
    assert "credential field" in verdict.reason


def test_secure_focus_does_not_change_unrelated_non_focus_command():
    brain = SimpleNamespace(_secure_focus=True)
    command = parse_line("wait 10")
    assert command is not None

    original = Verdict("allow", "routine")
    assert Brain._secure_focus_asks(brain, command, original) is original

