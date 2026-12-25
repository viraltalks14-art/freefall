"""Real Windows checks: NTFS owners and ACLs, npm layout, and the Codex app-server.

The real-Codex test runs when FREEFALL_REAL_CODEX=1 and needs no account: it
starts the installed app-server signed out. A signed-in turn is checked by hand
with scripts/check_codex_windows.py.
"""

import asyncio
import csv
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from freefall.providers import chatgpt, win_trust
from freefall.providers.base import ProviderError

windows = pytest.mark.skipif(sys.platform != "win32", reason="needs NTFS ACLs")
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
USERS, GUESTS = "*S-1-5-32-545", "*S-1-5-32-546"


def icacls(*args):
    subprocess.run([str(SYSTEM32 / "icacls.exe"), *map(str, args)], check=True, capture_output=True)


def my_sid():
    out = subprocess.run(
        [str(SYSTEM32 / "whoami.exe"), "/user", "/fo", "csv", "/nh"], check=True, capture_output=True, text=True
    ).stdout
    return next(csv.reader([out.strip()]))[1]


@pytest.fixture
def root(tmp_path):
    """A folder only this user, Administrators and SYSTEM can write."""
    folder = tmp_path / "trust"
    folder.mkdir()
    grants = [f"*{sid}:(OI)(CI)F" for sid in (my_sid(), "S-1-5-32-544", "S-1-5-18")]
    icacls(folder, "/inheritance:r", "/grant:r", *grants)
    return folder


def make_exe(folder):
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "codex.exe"
    shutil.copyfile(SYSTEM32 / "cmd.exe", exe)
    return exe


@windows
def test_a_private_file_and_a_system_file_are_trusted(root):
    exe = make_exe(root / "a" / "b")
    assert chatgpt.trusted_executable(exe) == str(exe)
    assert win_trust.path_trusted(str(SYSTEM32 / "cmd.exe"))


@windows
@pytest.mark.parametrize("level", ["file", "folder"])
def test_others_who_can_modify_are_refused(root, level):
    exe = make_exe(root / "a" / "b")
    icacls(exe if level == "file" else exe.parent, "/grant", f"{USERS}:(M)")
    assert chatgpt.trusted_executable(exe) is None


@windows
def test_an_ancestor_may_allow_new_entries_but_not_deleting_them(root):
    exe = make_exe(root / "a" / "b")
    icacls(root, "/grant", f"{USERS}:(AD)")
    assert chatgpt.trusted_executable(exe) == str(exe)
    icacls(root, "/grant", f"{USERS}:(DC)")
    assert chatgpt.trusted_executable(exe) is None


@windows
def test_an_untrusted_owner_is_refused(root):
    exe = make_exe(root / "a")
    icacls(exe, "/setowner", GUESTS)
    assert chatgpt.trusted_executable(exe) is None


@windows
def test_junctions_network_paths_and_scripts_are_refused(root):
    make_exe(root / "real")
    link = root / "link"
    subprocess.run([str(SYSTEM32 / "cmd.exe"), "/c", "mklink", "/J", str(link), str(root / "real")], check=True)
    assert not win_trust.path_trusted(str(link / "codex.exe"))
    assert not win_trust.path_trusted(r"\\localhost\c$\Windows\System32\cmd.exe")
    shim = root / "codex.cmd"
    shim.write_text("@echo off\r\n")
    assert chatgpt.trusted_executable(shim) is None


def vendor(prefix, sub="bin"):
    openai = prefix / "node_modules" / "@openai"
    return openai / "codex" / "node_modules" / "@openai" / "codex-win32-x64" / "vendor" / "x86_64-pc-windows-msvc" / sub


@pytest.mark.parametrize("sub", ["bin", "codex"])
def test_npm_layouts_are_found(tmp_path, sub):
    folder = vendor(tmp_path / "npm [x]", sub)
    folder.mkdir(parents=True)
    (folder / "codex.exe").write_bytes(b"")
    assert chatgpt._npm_codex_dirs([str(tmp_path / "npm [x]")], "AMD64") == [str(folder)]
    assert chatgpt._npm_codex_dirs([str(tmp_path / "npm [x]")], "ARM64") == []


@windows
@pytest.mark.parametrize("where", ["appdata", "path"])
def test_find_codex_finds_the_npm_exe(root, monkeypatch, where):
    prefix = root / "Roaming" / "npm" if where == "appdata" else root / "prefix"
    exe = make_exe(vendor(prefix))
    (prefix / "codex.cmd").write_text("@echo off\r\n")
    monkeypatch.setenv("APPDATA", str(root / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(root / "Local"))
    monkeypatch.setenv("ProgramFiles", str(root / "pf"))
    env = {"PATH": str(prefix) if where == "path" else ""}
    assert chatgpt.find_codex(None, env=env, home=root) == str(exe)


@windows
@pytest.mark.skipif(os.environ.get("FREEFALL_REAL_CODEX") != "1", reason="needs `npm install -g @openai/codex`")
def test_the_installed_app_server_starts_locked_down_and_reports_signed_out(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))  # no account, no user config
    codex = chatgpt.find_codex()
    assert codex and codex.lower().endswith("codex.exe"), "the npm install was not found or not trusted"
    assert chatgpt.login_status(codex) == "signed-out"
    argv = chatgpt.launch_argv(codex)

    async def start():
        with pytest.raises(ProviderError, match="not signed in"):
            await chatgpt.shared_client(argv, str(tmp_path))

    asyncio.run(start())
