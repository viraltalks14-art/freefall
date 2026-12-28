import asyncio
import os
import time
from pathlib import Path
from unittest import mock

import pytest

from freefall import policy
from freefall.actions import validate
from freefall.workspace import Workspace
from freefall.agent import Agent


def test_clean_generated_removes_only_known_generated_folders_and_keeps_source(tmp_path):
    ws = Workspace(tmp_path / "projects", engine=[])
    project = ws.root / "web"
    (project / "src").mkdir(parents=True)
    (project / "src" / "app.py").write_text("print('keep')", encoding="utf-8")
    (project / "node_modules" / "pkg").mkdir(parents=True)
    (project / "node_modules" / "pkg" / "index.js").write_text("generated", encoding="utf-8")
    (project / "src" / "__pycache__").mkdir()
    (project / "src" / "__pycache__" / "app.pyc").write_bytes(b"bytecode")
    (project / ".git").mkdir()
    (project / ".git" / "config").write_text("keep git")

    report = ws.clean_generated("web")

    assert "2 carpetas" in report
    assert not (project / "node_modules").exists()
    assert not (project / "src" / "__pycache__").exists()
    assert (project / "src" / "app.py").exists()
    assert (project / ".git" / "config").exists()


def test_clean_generated_does_not_follow_symlink_outside_workspace(tmp_path):
    ws = Workspace(tmp_path / "projects", engine=[])
    project = ws.root / "web"
    project.mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "important").mkdir(parents=True)
    (outside / "important" / "keep.txt").write_text("keep")
    try:
        (project / "node_modules").symlink_to(outside / "important", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable")

    report = ws.clean_generated("web")

    assert "0 carpetas" in report
    assert (outside / "important" / "keep.txt").read_text() == "keep"
    assert (project / "node_modules").is_symlink()


def test_clean_generated_cannot_target_workspace_root_or_outside(tmp_path):
    ws = Workspace(tmp_path / "projects", engine=[])
    (ws.root / "web").mkdir(parents=True)
    with pytest.raises(ValueError):
        ws.clean_generated(".")
    with pytest.raises(ValueError):
        ws.clean_generated("../outside")


def test_clean_temp_only_removes_stale_known_temp_extensions(tmp_path):
    ws = Workspace(tmp_path / "projects", engine=[])
    temp_root = tmp_path / "Temp"
    temp_root.mkdir()
    old_tmp = temp_root / "old.tmp"
    old_tmp.write_bytes(b"x" * 1024)
    old_doc = temp_root / "notes.docx"
    old_doc.write_bytes(b"keep")
    old_exe = temp_root / "setup.exe"
    old_exe.write_bytes(b"keep")
    recent = temp_root / "recent.tmp"
    recent.write_bytes(b"keep")
    old = time.time() - 30 * 86400
    os.utime(old_tmp, (old, old))
    os.utime(old_doc, (old, old))
    os.utime(old_exe, (old, old))
    with mock.patch("freefall.workspace.tempfile.gettempdir", return_value=str(temp_root)):
        report = ws.clean_temp(14)

    assert "1 elementos" in report
    assert not old_tmp.exists()
    assert old_doc.exists() and old_exe.exists() and recent.exists()


def test_cleanup_actions_are_schema_valid_and_automatic_local_tools():
    assert validate({"action": "clean_generated", "folder": "web"}) is None
    assert validate({"action": "clean_temp"}) is None
    assert validate({"action": "clean_temp", "older_than_days": 2})
    assert policy.decide_local({"action": "clean_temp"}).outcome == policy.ALLOW
    assert policy.decide_local({"action": "clean_temp"}, tainted=True).outcome == policy.BLOCK


def test_project_code_runs_automatically_only_when_isolated_engine_is_available():
    action = {"action": "run", "command": "python -m pytest", "folder": "web"}
    assert policy.decide_local(action, run_allowed=True).outcome == policy.ALLOW
    assert policy.decide_local(action, run_allowed=False).outcome == policy.BLOCK


def test_agent_executes_clean_tools_as_automatic_local_actions(tmp_path):
    class Model:
        async def stream(self, messages, images=()):
            yield ""

    async def window(message):
        return {"ok": True}

    ws = Workspace(tmp_path / "projects", engine=[])
    project = ws.root / "app"
    (project / "build").mkdir(parents=True)
    (project / "build" / "artifact.bin").write_bytes(b"x" * 10)
    agent = Agent(Model(), window, workspace=ws, active=lambda: True)

    outcome, result = asyncio.run(agent.local({"action": "clean_generated", "folder": "app"}, False, "limpia cachés"))

    assert outcome == policy.ALLOW
    assert "1 carpetas" in result
    assert not (project / "build").exists()
