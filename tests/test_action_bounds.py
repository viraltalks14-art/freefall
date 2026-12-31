import math

import pytest

from freefall.actions import validate


@pytest.mark.parametrize(
    "action",
    [
        {"action": "click", "x": math.nan, "y": 1},
        {"action": "click", "x": math.inf, "y": 1},
        {"action": "wait", "seconds": math.nan},
        {"action": "run", "command": "python -V", "seconds": math.inf},
    ],
)
def test_non_finite_numbers_are_rejected(action):
    assert "inválidos" in validate(action)


def test_coordinates_and_counts_are_bounded():
    assert validate({"action": "click", "x": 1e9, "y": 3})
    assert validate({"action": "click", "x": 1, "y": 3, "count": 100})
    assert validate({"action": "scroll", "x": 1, "y": 3, "amount": 100})


def test_browser_operations_validate_their_arguments():
    assert validate({"action": "browser", "op": "type"})
    assert validate({"action": "browser", "op": "goto"})
    assert validate({"action": "browser", "op": "click", "ref": 0})
    assert validate({"action": "browser", "op": "click", "ref": 61})
    assert validate({"action": "browser", "op": "snapshot"}) is None


def test_file_and_command_payloads_are_bounded():
    assert validate({"action": "write_file", "path": "a", "content": "x" * 200_001})
    assert validate({"action": "run", "command": "x" * 16_001})
    assert validate({"action": "read_file", "path": "a", "offset": -1})
    assert validate({"action": "read_file", "path": "a", "offset": 2.5})


def test_text_arguments_are_bounded_before_execution():
    assert validate({"action": "type", "text": "x" * 1501})
    assert validate({"action": "write_file", "path": "x" * 1025, "content": "ok"})
    assert validate({"action": "browser", "op": "fill", "ref": 1, "value": "x" * 2001})
    assert validate({"action": "remember", "key": "x", "text": "x" * 1001})


def test_native_window_handles_must_be_positive_integers():
    from freefall.actions import validate

    for action in (
        {"action": "focus", "window": 0},
        {"action": "close", "window": -1},
        {"action": "focus", "window": 1.5},
        {"action": "close", "window": float("inf")},
        {"action": "focus", "window": 2**65},
    ):
        assert validate(action) is not None
    assert validate({"action": "focus", "window": 12345}) is None
