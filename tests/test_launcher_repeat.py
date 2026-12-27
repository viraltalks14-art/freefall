"""The same app-search launch every turn is a repeat, even though the screen moves (public #2997).

On Windows a planner may write `press win`, type the app name and press Return.
When focus cannot be identified, V10 blocks Return as uncertain without a
confirmation prompt. The launcher batch still counts as a repeat, and the
third identical copy is skipped; no unverified Return is posted.
"""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.decide.fake import FakeDecider
from test_brain import _live, _screen_moves_after_each_action

# The local decider's step_done has no opinion: a fixed 0.5 (as in the report).
NO_OPINION = FakeDecider({"risk": 0})

LAUNCH = {
    "windows": 'press win\nwait 10\ntype "Calculator"\nwait 10\npress return\nwait 10\n',
    "macos": 'press cmd+space\nwait 10\ntype "Calculator"\nwait 10\npress return\nwait 10\n',
}


def _run(monkeypatch, platform, script, max_turns=8, task="open Calculator and work out 100+300"):
    as_brain_host(monkeypatch, platform)
    brain, provider, backend, _ = _live(script, decider=NO_OPINION, max_turns=max_turns, platform=platform)
    _screen_moves_after_each_action(brain)  # each copy opens the launcher and a new window
    asked = []  # V10 has no interactive confirmation callback.
    brain.gate.live, brain.gate.confirm = True, None
    result = asyncio.run(brain.run(task))
    returns = [e for e in backend.posted if e.kind == "key_down" and "return" in str(e)]
    _run.typed = [e.text for e in backend.posted if e.kind == "unicode"]
    return result, provider, asked, returns


@pytest.mark.parametrize("platform", ["windows", "macos"])
def test_the_same_launch_every_turn_stops_as_stuck_on_turn_three(monkeypatch, platform):
    result, provider, asked, returns = _run(monkeypatch, platform, LAUNCH[platform])
    assert result.status == "stuck" and result.turns == 3, result
    assert len(provider.calls) == 3
    # Unknown-focus Return is blocked non-modally; no prompt or Return is sent.
    assert asked == []
    assert len(returns) == 0
    assert "third attempt" in result.error
    assert "exactly the same actions" in provider.calls[2]["messages"][1].content


def test_a_skipped_launch_skips_the_rest_of_its_turn(monkeypatch):
    """Found in review: after two identical launches the third turn launches
    another app. Its `press win` is a repeat and is skipped; the typing and
    the Return after it were meant for the app search, so they never run
    into the window in front."""
    other = 'press win\nwait 10\ntype "Notepad"\nwait 10\npress return\nwait 10\n'
    result, provider, asked, returns = _run(monkeypatch, "windows", [LAUNCH["windows"]] * 2 + [other])
    assert result.status == "stuck" and result.turns == 3, result
    assert len(returns) == 0 and asked == []
    assert _run.typed == ["Calculator", "Calculator"]  # "Notepad" never went into the window in front


def test_linux_without_a_launcher_judges_the_turn_as_before(monkeypatch):
    """On i3 and the like Super opens nothing, so it is no launch: a turn that
    keeps changing the screen keeps running, as on main."""
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "i3")
    result, provider, asked, returns = _run(monkeypatch, "linux", LAUNCH["windows"], max_turns=4)
    assert result.status == "max_turns" and result.turns == 4, result


def test_launching_a_different_app_each_turn_keeps_running(monkeypatch):
    script = [LAUNCH["windows"].replace("Calculator", name) for name in ("Calculator", "Notepad", "Paint", "Mail")]
    result, provider, asked, returns = _run(monkeypatch, "windows", script, max_turns=4, task="open four apps")
    assert result.status == "max_turns" and result.turns == 4, result
    assert len(returns) == 0 and asked == []


def test_the_same_next_click_that_changes_the_screen_still_keeps_running(monkeypatch):
    """Not a launcher batch: a wizard's Next that moves the screen is progress, as before."""
    result, provider, asked, returns = _run(
        monkeypatch, "windows", "click 900 700\n", max_turns=5, task="finish the setup wizard"
    )
    assert result.status == "max_turns" and result.turns == 5, result
