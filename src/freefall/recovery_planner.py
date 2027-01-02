"""Recovery that does not depend on the main model obeying a prompt.

The agent loop can see that a turn made no progress. This module turns that
observation into a small, bounded recovery decision:

- exact calls that already repeated or failed are forbidden;
- the objective and the real plan state decide which capability to try;
- a separate, short model turn may choose an action when a configured
  recovery provider is available;
- a deterministic fallback picks a different capability when the model
  repeats itself or cannot answer;
- every proposed action still goes through the normal action validation,
  risk policy and authorisation before it executes.

The planner never executes anything. It only proposes actions, so a recovery
can never bypass the security boundary.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Iterable

from .actions import ACTION_SPECS, LOCAL_SPECS, validate
from .recovery import classify_failure
from .toolcalls import DESCRIPTIONS, parse_actions, strip_metadata
from .types import Message

CONTROL = {"done", "ask", "reply", "fail"}
OBJECTIVE_CONTROL = {
    "objective_start",
    "objective_retry",
    "objective_cancel",
    "objective_wait",
    "objective_list",
    "objective_status",
    "objective_output",
}
NON_RECOVERY = CONTROL | OBJECTIVE_CONTROL
MAX_ACTIONS = 3

_STORAGE = re.compile(
    r"\b(disk|storage|drive|partition|space|almacenamiento|espacio|disco|volumen|"
    r"liberar|cleanup|limpieza)\b",
    re.IGNORECASE,
)
_FILES = re.compile(
    r"\b(file|files|folder|folders|directory|directories|archivo|archivos|carpeta|carpetas|"
    r"directorio|directorios)\b",
    re.IGNORECASE,
)
_PROJECT = re.compile(
    r"\b(project|projects|repo|repository|code|source|test|tests|build|compile|proyecto|"
    r"proyectos|c[oó]digo|prueba|pruebas|compilar)\b",
    re.IGNORECASE,
)
_WEB = re.compile(
    r"\b(web|internet|search|browse|research|url|page|news|busca|buscar|investiga|"
    r"investigar|p[aá]gina|noticia|noticias)\b",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s\"'<>)]+", re.IGNORECASE)
_JOB_ID = re.compile(r"\bj[0-9a-f]{8}\b")
_RUNNING = re.compile(r"\b(en ejecución|running|pendiente|queued)\b", re.IGNORECASE)

_RECOVERY_SYSTEM = """Eres el planificador de recuperación de Freefall. El modelo principal
se ha quedado sin progreso. No eres el agente principal y no puedes terminar el
objetivo: propones la siguiente acción ejecutable para obtener información que
falta o cambiar el estado real.

Reglas:
- No repitas ninguna llamada de LLAMADAS BLOQUEADAS.
- Usa el objetivo, el plan, los criterios y los resultados reales; no inventes
  rutas, identificadores ni hechos.
- Si un paso del plan está bloqueado, propone primero una acción que permita
  reabrirlo con un método distinto, o una comprobación del estado real.
- No uses done, ask, reply, fail ni acciones de objetivos anidados.
- No propongas acciones destructivas o críticas para "probar": la política de
  seguridad las bloqueará.
- Devuelve SOLO un objeto JSON de acción, o una lista JSON de como máximo tres
  acciones. Sin texto alrededor, sin explicación.
"""


@dataclass(frozen=True)
class RecoveryContext:
    task: str
    plan: str = ""
    pending: tuple[str, ...] = ()
    criteria: str = ""
    recent: tuple[str, ...] = ()
    recent_actions: tuple[dict, ...] = ()
    repeated_tools: tuple[str, ...] = ()
    repeated_signatures: tuple[str, ...] = ()
    failures: tuple[tuple[str, int], ...] = ()
    jobs: str = ""
    objectives: str = ""
    native: bool = False
    execution_available: bool = False
    workspace_root: str = ""
    last_observation: str = ""
    attempt: int = 1


@dataclass
class RecoveryDecision:
    actions: list[dict] = field(default_factory=list)
    source: str = "none"
    reason: str = ""
    missing: str = ""


def signature(action: dict) -> str:
    """Stable identity of a call, including its arguments."""
    return json.dumps(strip_metadata(action), ensure_ascii=False, sort_keys=True)[:2000]


def _catalog() -> str:
    rows = []
    for kind, spec in {**ACTION_SPECS, **LOCAL_SPECS}.items():
        if kind in NON_RECOVERY:
            continue
        required = ", ".join(spec.get("required", {})) or "sin argumentos obligatorios"
        optional = ", ".join(spec.get("optional", {}))
        args = required + (f"; opcionales: {optional}" if optional else "")
        rows.append(f"- {kind}({args}): {DESCRIPTIONS.get(kind, '')}")
    return "\n".join(rows)


_CATALOG = _catalog()


class RecoveryPlanner:
    """Choose a bounded alternative when the main loop stops making progress.

    `provider` is optional. With a provider, a short, separate planning turn
    can choose the alternative. Without one, the deterministic capability
    selector still works; it never needs a paid service.
    """

    def __init__(self, provider=None, *, max_actions: int = MAX_ACTIONS):
        self.provider = provider
        self.max_actions = max(1, min(int(max_actions), MAX_ACTIONS))
        self.last_error = ""

    async def propose(
        self,
        ctx: RecoveryContext,
        *,
        forbidden: Iterable[str] = (),
        allow_fallback: bool = True,
    ) -> RecoveryDecision:
        blocked = {str(item) for item in forbidden}
        model_actions, reason = await self._ask_model(ctx, blocked)
        valid = self._filter(model_actions, blocked)
        if valid:
            return RecoveryDecision(valid, "model", reason, _missing(ctx))
        if not allow_fallback:
            return RecoveryDecision([], "none", reason or "no hay alternativa del modelo", _missing(ctx))
        fallback = self._filter(self._fallback(ctx, blocked), blocked)
        if fallback:
            why = f"modelo sin alternativa válida ({reason})" if reason else "sin modelo de recuperación"
            return RecoveryDecision(fallback, "deterministic", why, _missing(ctx))
        return RecoveryDecision([], "none", reason or "no hay una alternativa segura conocida", _missing(ctx))

    async def _ask_model(self, ctx: RecoveryContext, blocked: set[str]) -> tuple[list[dict], str]:
        if self.provider is None:
            return [], "sin proveedor de recuperación configurado"
        user = "\n".join(
            [
                f"OBJETIVO:\n{ctx.task}",
                f"PLAN ACTUAL:\n{ctx.plan or '(sin plan)'}",
                f"PASOS PENDIENTES: {', '.join(ctx.pending) or '(ninguno)'}",
                f"CRITERIOS DE ÉXITO:\n{ctx.criteria or '(sin criterios)'}",
                "ÚLTIMOS RESULTADOS:\n" + ("\n".join(ctx.recent[-12:]) or "(sin resultados)"),
                f"LLAMADAS REPETIDAS: {', '.join(ctx.repeated_tools) or '(ninguna)'}",
                "LLAMADAS BLOQUEADAS:\n" + ("\n".join(sorted(blocked)[:12]) or "(ninguna)"),
                "FALLOS:\n"
                + (
                    "\n".join(f"- {call}: {count} vez/veces ({classify_failure(call)})" for call, count in ctx.failures)
                    or "(ninguno)"
                ),
                f"TRABAJOS:\n{ctx.jobs or '(ninguno)'}",
                f"OBJETIVOS EN SEGUNDO PLANO:\n{ctx.objectives or '(ninguno)'}",
                f"ENTORNO: ejecución nativa={'sí' if ctx.native else 'no'}; workspace={ctx.workspace_root or '(desconocido)'}",
                f"INFORMACIÓN QUE FALTA: {_missing(ctx) or '(sin datos)'}",
                "HERRAMIENTAS DISPONIBLES:\n" + _CATALOG,
            ]
        )
        messages = [Message("system", _RECOVERY_SYSTEM), Message("user", user)]
        try:
            try:
                stream = self.provider.stream(messages, max_tokens=500)
            except TypeError:
                stream = self.provider.stream(messages)

            async def collect() -> str:
                return "".join([chunk async for chunk in stream])

            async with asyncio.timeout(30.0):
                text = await collect()
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {str(exc)[:300]}"
            return [], f"proveedor de recuperación falló: {self.last_error}"
        self.last_error = ""
        return parse_actions(text), "respuesta del modelo de recuperación"

    def _filter(self, actions: Iterable[object], blocked: set[str]) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        for raw in actions:
            if not isinstance(raw, dict):
                continue
            action = strip_metadata(raw)
            kind = action.get("action")
            if not isinstance(kind, str) or kind in NON_RECOVERY:
                continue
            if validate(action):
                continue
            call = signature(action)
            if call in blocked or call in seen:
                continue
            seen.add(call)
            out.append(action)
            if len(out) >= self.max_actions:
                break
        return out

    def _fallback(self, ctx: RecoveryContext, blocked: set[str]) -> list[dict]:
        text = f"{ctx.task}\n{ctx.plan}\n{ctx.last_observation}"
        candidates: list[dict] = []
        recent_folders = [
            str(item.get("folder") or "")
            for item in reversed(ctx.recent_actions)
            if item.get("action") in {"files", "list_files"}
        ]
        folder = next((item for item in recent_folders if item), "")
        for key in _blocked_steps(ctx.plan)[:2]:
            candidates.append(
                {
                    "action": "step",
                    "id": key,
                    "status": "pending",
                    "evidence": "recovery: probar un método distinto y verificar el resultado",
                }
            )
        if _STORAGE.search(text):
            if ctx.native or ctx.execution_available:
                candidates.append(
                    {
                        "action": "run",
                        "folder": ".",
                        "command": (
                            "Get-PSDrive -PSProvider FileSystem | "
                            "Select-Object Name, @{N='UsedGB';E={[math]::Round($_.Used/1GB,1)}}, "
                            "@{N='FreeGB';E={[math]::Round($_.Free/1GB,1)}} | Format-Table -AutoSize"
                        ),
                    }
                )
                candidates.append({"action": "run", "folder": ".", "command": _large_files_command(folder)})
            else:
                candidates.append({"action": "list_files", "path": _last_path(ctx) or "."})
        if _PROJECT.search(text):
            path = _last_path(ctx) or "."
            candidates.append({"action": "project_inspect", "path": path})
            candidates.append({"action": "list_files", "path": path})
        if _FILES.search(text):
            if ctx.native:
                candidates.append({"action": "run", "folder": ".", "command": _large_files_command(folder)})
            candidates.append({"action": "list_files", "path": _last_path(ctx) or "."})
        if _WEB.search(text):
            url = _first_url(ctx.recent)
            if url:
                candidates.append({"action": "read", "url": url})
            candidates.append({"action": "search", "query": ctx.task[:240]})
        job = _first_job((ctx.jobs, *ctx.recent))
        if job and (ctx.repeated_tools or _RUNNING.search(ctx.jobs)):
            # A read-only probe is often the missing observation when the
            # repeated call belongs to a background job. It is also the safe
            # first move when a long job is still running.
            candidates.insert(0, {"action": "job_status", "id": job})
        return [action for action in candidates if signature(action) not in blocked]


def _missing(ctx: RecoveryContext) -> str:
    missing = []
    if ctx.pending:
        missing.append("cerrar los pasos pendientes: " + ", ".join(ctx.pending[:8]))
    if ctx.failures:
        missing.append("resolver o evitar los fallos: " + ", ".join(call[:80] for call, _ in ctx.failures[:4]))
    if ctx.criteria and not ctx.criteria.startswith("(sin criterios") and not ctx.pending:
        missing.append("comprobar los criterios de éxito con evidencia real")
    if ctx.jobs:
        missing.append("inspeccionar el estado de los trabajos en segundo plano")
    return "; ".join(missing) or "obtener una observación nueva que permita decidir el siguiente paso"


def _last_path(ctx: RecoveryContext) -> str:
    for item in reversed(ctx.recent_actions):
        for key in ("path", "folder"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def _first_url(text: Iterable[str]) -> str:
    for value in text:
        match = _URL.search(str(value))
        if match:
            return match.group(0).rstrip(".,;")
    return ""


def _blocked_steps(plan: str) -> list[str]:
    return [match.group(1) for match in re.finditer(r"\[blocked\]\s+([A-Za-z0-9_-]+):", plan or "")]


def _first_job(text: Iterable[str]) -> str:
    """The running job wins over an older finished one in the same evidence."""
    fallback = ""
    for value in text:
        for line in str(value).splitlines():
            match = _JOB_ID.search(line)
            if match is None:
                continue
            if _RUNNING.search(line):
                return match.group(0)
            fallback = fallback or match.group(0)
    return fallback


def _large_files_command(folder: str) -> str:
    if folder.lower() in {"documents", "documentos"}:
        path = '"$env:USERPROFILE\\Documents"'
    elif folder.lower() in {"downloads", "descargas"}:
        path = '"$env:USERPROFILE\\Downloads"'
    elif folder.lower() in {"desktop", "escritorio"}:
        path = '"$env:USERPROFILE\\Desktop"'
    elif folder:
        path = f"'{folder.replace(chr(39), chr(39) + chr(39))}'"
    else:
        path = "."
    return (
        f"Get-ChildItem -LiteralPath {path} -Force -ErrorAction SilentlyContinue | "
        "Select-Object Name,Length,LastWriteTime | Sort-Object Length -Descending | "
        "Select-Object -First 40 | Format-Table -AutoSize"
    )
