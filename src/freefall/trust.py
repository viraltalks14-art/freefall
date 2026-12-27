"""Execution policy settings for the Freefall Windows app (V10).

Normal desktop work no longer needs a user grant: Freefall starts autonomous
and keeps the policy active across restarts and updates. `trust.json` is kept
only as an informational, persistent record of the policy (version, flags and
timestamps) in the user data folder, outside the install folder. It never
gates routine work.

- Missing file: active (autonomous by default).
- `revoke()` is effective immediately and survives restarts: `is_active()` and
  `desktop_authorized()` return False and no path runs a new desktop action.
- `grant()` reactivates. Only an explicit user action calls it.
- A file that exists but cannot be read or parsed counts as revoked.
- `python -m freefall.trust revoke|grant|status` from a terminal.

File location, first match:
1. FREEFALL_TRUST_FILE
2. FREEFALL_DATA_DIR/trust.json
3. Windows: %LOCALAPPDATA%/Freefall/trust.json
4. Other systems: ~/.freefall/trust.json
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

VERSION = 1
KEYS = (
    "desktop_control",
    "routine_operations",
    "web_research",
    "routine_tools",
)


@dataclass(frozen=True)
class Trust:
    version: int = VERSION
    desktop_control: bool = True
    routine_operations: bool = True
    web_research: bool = True
    routine_tools: bool = True
    critical_confirmations: bool = False
    granted_at: str = ""
    revoked_at: str = ""

    def active(self) -> bool:
        """False after revoke(), until grant()."""
        return not self.revoked_at

    def desktop_authorized(self) -> bool:
        return self.active() and self.desktop_control

    def as_dict(self) -> dict:
        return asdict(self)


def default_path() -> Path:
    override = os.environ.get("FREEFALL_TRUST_FILE")
    if override:
        return Path(override).expanduser()
    data = os.environ.get("FREEFALL_DATA_DIR")
    if data:
        return Path(data).expanduser() / "trust.json"
    if sys.platform == "win32" or os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) / "Freefall" if local else Path.home() / "AppData" / "Local" / "Freefall"
        return base / "trust.json"
    return Path.home() / ".freefall" / "trust.json"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


REVOKED_UNREADABLE = "archivo de estado ilegible"


def _revoked(reason: str) -> Trust:
    return Trust(revoked_at=reason)


# Same grammar as Freefall.cs: strict JSON, one flat object of scalar values.
MAX_BYTES = 65536
MAX_VERSION = 2147483647
_WS = r"[ \t\r\n]*"
_STR = r'"[^"\\\x00-\x1f]*(?:\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})[^"\\\x00-\x1f]*)*"'
_NUM = r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?"
_MEMBER = _STR + _WS + ":" + _WS + "(?:" + _STR + "|" + _NUM + "|true|false|null)"
_DOCUMENT = re.compile(
    _WS + r"\{" + _WS + "(?:" + _MEMBER + "(?:" + _WS + "," + _WS + _MEMBER + ")*" + _WS + r")?\}" + _WS
)


def _field(raw: dict, key: str) -> str:
    value = raw.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(key)
    return value


def _version(value: object) -> int:
    if value is None or value == "":
        return VERSION
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        value = int(value)
    if type(value) is not int or not 0 <= value <= MAX_VERSION:
        raise ValueError("version")
    return value


def load(path: str | Path | None = None) -> Trust:
    """Read the stored policy record.

    A missing file means the active default policy. Any file that exists but
    cannot be read, parsed or validated fails safe: it counts as revoked and
    never raises an unexpected exception.
    """
    try:
        p = Path(path).expanduser() if path is not None else default_path()
        try:
            with p.open("rb") as handle:
                data = handle.read(MAX_BYTES + 1)
        except FileNotFoundError:
            if any(parent.is_file() for parent in p.parents):
                return _revoked(REVOKED_UNREADABLE)
            return Trust()
        if len(data) > MAX_BYTES:
            return _revoked(REVOKED_UNREADABLE)
        text = data.removeprefix(b"\xef\xbb\xbf").decode("utf-8")
        if not _DOCUMENT.fullmatch(text):
            return _revoked(REVOKED_UNREADABLE)
        raw = json.loads(text)
        # V10: no confirmations exist; the flags are informational.
        return Trust(
            version=_version(raw.get("version")),
            granted_at=_field(raw, "granted_at"),
            revoked_at=_field(raw, "revoked_at"),
        )
    except Exception:
        return _revoked(REVOKED_UNREADABLE)


def _write(trust: Trust, p: Path) -> Trust:
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(trust.as_dict(), ensure_ascii=False, indent=2) + "\n"
    tmp = tempfile.NamedTemporaryFile("w", dir=p.parent, encoding="utf-8", delete=False)
    try:
        with tmp:
            tmp.write(payload)
        os.replace(tmp.name, p)
    except OSError:
        Path(tmp.name).unlink(missing_ok=True)
        raise
    return trust


def grant(path: str | Path | None = None, *, now: str | None = None) -> Trust:
    """Write the persistent policy record with every routine flag on."""
    p = Path(path).expanduser() if path is not None else default_path()
    return _write(
        Trust(
            granted_at=now or _now(),
            revoked_at="",
        ),
        p,
    )


def revoke(path: str | Path | None = None, *, now: str | None = None) -> Trust:
    """Disable desktop control until grant()."""
    p = Path(path).expanduser() if path is not None else default_path()
    return _write(Trust(revoked_at=now or _now()), p)


def is_active(path: str | Path | None = None) -> bool:
    return load(path).active()


def desktop_authorized(path: str | Path | None = None) -> bool:
    return load(path).desktop_authorized()


REVOKED_REASON = "control del escritorio desactivado"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    command = args[0] if args else "status"
    if command not in ("revoke", "grant", "status"):
        print("uso: python -m freefall.trust revoke|grant|status")
        return 2
    if command != "status":
        (revoke if command == "revoke" else grant)()
    print("activo" if is_active() else "desactivado")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
