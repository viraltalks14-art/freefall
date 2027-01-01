"""Deterministic checks for results the agent claims to have produced.

The model's verdict is useful for desktop work, but it must not be the only
proof for a file, a configuration or a freed disk. This module checks the real
filesystem when the objective names a verifiable artifact. When it cannot
decide, it returns None and the existing evidence-based model verifier runs.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

FILE_WORDS = re.compile(
    r"(?i)\b(?:archivo|fichero|informe|reporte|documento|file|document|report|"
    r"crea|crear|crear|escribe|escribir|guarda|guardar|genera|generar|"
    r"modifica|modificar|actualiza|actualizar|edita|editar|write|create|save|update)\b"
)
MODIFY_WORDS = re.compile(r"(?i)\b(?:modifica|modificar|actualiza|actualizar|edita|editar|update|modify)\b")
STORAGE_WORDS = re.compile(r"(?i)\b(?:disco|almacenamiento|espacio|storage|disk|cleanup|limpia|liberar)\b")
INSTALL_WORDS = re.compile(r"(?i)\b(?:instala|instalar|install|instalación|installation)\b")
CONFIG_WORDS = re.compile(r"(?i)\b(?:configura|configurar|ajusta|ajustar|establece|config|settings)\b")
PATH_TOKEN = re.compile(r"`([^`\n]{1,200})`|\"([^\"\n]{1,200})\"|'([^'\n]{1,200})'")
BARE_PATH = re.compile(
    r"(?<![\w:/])(?:[\w.-]+[/\\])+[\w .-]+|(?<![\w:])[\w.-]+\.(?:txt|md|json|csv|ya?ml|ini|toml|log|html?|pdf|docx?|xlsx?|png|jpe?g|ps1|py|js|ts|zip)\b",
    re.I,
)
APP_WORD = re.compile(
    r"(?i)\b(?:instala(?:r)?|install)\s+(?:el|la|los|las|the|a|an)?\s*([\w .+-]{2,40}?)(?:\s+(?:en|from|with|desde|con|para|for)\b|$)"
)
MIN_FREE_DELTA = 1024 * 1024


@dataclass(frozen=True)
class Verdict:
    ok: bool | None
    kind: str
    evidence: str = ""
    decisive: bool = True

    @classmethod
    def unknown(cls, kind: str = "general", evidence: str = "") -> "Verdict":
        return cls(None, kind, evidence, False)


def _clean(text: object, limit: int = 500) -> str:
    return " ".join(str(text or "").split())[:limit]


def _paths(objective: str) -> list[str]:
    found: list[str] = []
    for match in PATH_TOKEN.finditer(objective):
        token = next((item for item in match.groups() if item), "")
        if token:
            found.append(token)
    for match in BARE_PATH.finditer(objective):
        token = match.group(0).strip()
        if token and not token.lower().startswith(("http:", "https:", "www.")):
            found.append(token)
    unique: list[str] = []
    for item in found:
        item = item.strip().rstrip(".,;:)")
        if item and item not in unique:
            unique.append(item)
    return unique[:8]


def _safe_target(workspace, value: str) -> Path | None:
    try:
        root = Path(workspace.root).resolve()
        candidate = Path(value)
        if candidate.is_absolute():
            resolved = candidate.resolve()
            if resolved != root and root not in resolved.parents:
                return None
            return workspace.path(str(resolved.relative_to(root)))
        return workspace.path(value)
    except (AttributeError, OSError, ValueError, TypeError):
        return None


def _write_targets(workspace, details: str) -> list[tuple[str, Path]]:
    targets = []
    for match in re.finditer(r"(?i)escrito\s+([^\s(]+)", details):
        value = match.group(1)
        target = _safe_target(workspace, value)
        if target is not None:
            targets.append((value, target))
    return targets


def _same_name(target: Path, value: str) -> bool:
    try:
        return Path(value).name.lower() == target.name.lower()
    except (TypeError, ValueError):
        return False


def _file_verdict(objective: str, workspace, started: float, details: str) -> Verdict | None:
    paths = _paths(objective)
    writes = _write_targets(workspace, details)
    if not paths:
        # A successful write result names the real target, even if the user
        # described the artifact more loosely ("the report").
        paths.extend(value for value, _target in writes)
    targets = [(value, _safe_target(workspace, value)) for value in paths]
    if targets:
        resolved = []
        for value, target in targets:
            if target is not None and target.exists():
                resolved.append((value, target))
                continue
            # A relative name in the request may have been written inside the
            # project folder; accept the real write only when the basename matches.
            match = next((item for item in writes if _same_name(item[1], value)), None)
            resolved.append(match if match is not None else (value, target))
        targets = resolved
    targets = [(value, target) for value, target in targets if target is not None]
    if not targets:
        return None
    if not FILE_WORDS.search(objective) and not re.search(r"(?i)escrito\s+", details):
        return None
    checked = []
    modifying = bool(MODIFY_WORDS.search(objective))
    for value, target in targets:
        if not target.exists():
            return Verdict(False, "file", f"no existe {value}", True)
        if not target.is_file():
            continue
        try:
            stat = target.stat()
        except OSError:
            continue
        if stat.st_size <= 0:
            return Verdict(False, "file", f"{value} existe pero está vacío", True)
        if started and stat.st_mtime + 2 < started:
            if modifying:
                return Verdict(False, "file", f"{value} no cambió después de empezar", True)
            return Verdict(None, "file", f"{value} ya existía antes de empezar", False)
        checked.append(f"{value} ({stat.st_size} bytes)")
    if not checked:
        return None
    return Verdict(True, "file", "archivo verificado: " + ", ".join(checked), True)


def _storage_verdict(objective: str, before_free: int | float | None, after_free: int | float | None) -> Verdict | None:
    if not STORAGE_WORDS.search(objective) or before_free is None or after_free is None:
        return None
    try:
        before, after = int(before_free), int(after_free)
    except (TypeError, ValueError):
        return None
    gained = after - before
    if gained >= MIN_FREE_DELTA:
        return Verdict(True, "storage", f"espacio libre: {before} -> {after} bytes (+{gained})", True)
    # A model can still verify a cleanup that moved files without changing
    # free space; do not turn that into a false success or a hard failure.
    return Verdict(None, "storage", f"espacio libre: {before} -> {after} bytes (sin aumento comprobable)", False)


def _install_verdict(objective: str, details: str) -> Verdict | None:
    if not INSTALL_WORDS.search(objective):
        return None
    names = []
    for match in APP_WORD.finditer(objective):
        name = _clean(match.group(1), 60).strip(" .,:;")
        if name and name.lower() not in ("software", "programa", "program", "app", "aplicación", "aplicacion"):
            names.append(name)
    for name in names:
        for candidate in (name, name.replace(" ", "-"), name.replace(" ", "")):
            if shutil.which(candidate) or shutil.which(candidate + ".exe"):
                return Verdict(True, "install", f"aplicación disponible: {candidate}", True)
    return None


def _config_verdict(objective: str, workspace, started: float) -> Verdict | None:
    if not CONFIG_WORDS.search(objective):
        return None
    for value in _paths(objective):
        target = _safe_target(workspace, value)
        if target is None or not target.exists() or not target.is_file():
            continue
        try:
            size = target.stat().st_size
        except OSError:
            continue
        if target.suffix.lower() == ".json":
            if size > 2 * 1024 * 1024:
                return Verdict(None, "config", f"{value} es demasiado grande para comprobarlo", False)
            try:
                parsed = json.loads(target.read_text("utf-8"))
            except (OSError, ValueError, UnicodeError):
                return Verdict(False, "config", f"{value} no es JSON válido", True)
            return Verdict(True, "config", f"configuración verificada: {value} ({type(parsed).__name__})", True)
        if size > 0:
            return Verdict(True, "config", f"configuración verificada: {value}", True)
    return None


def verify(
    objective: str,
    workspace,
    *,
    started: float = 0.0,
    before_free: int | float | None = None,
    details: str = "",
) -> Verdict | None:
    """Check the real artifact or resource named by the objective.

    None means no deterministic strategy applies; the caller must use the
    model verifier and must still supply evidence.
    """
    if not isinstance(objective, str):
        return None
    try:
        after_free = shutil.disk_usage(getattr(workspace, "root", ".")).free
    except (AttributeError, OSError):
        after_free = None
    for verdict in (
        _file_verdict(objective, workspace, started, details),
        _config_verdict(objective, workspace, started),
        _storage_verdict(objective, before_free, after_free),
        _install_verdict(objective, details),
    ):
        if verdict is not None:
            return verdict
    return Verdict.unknown()
