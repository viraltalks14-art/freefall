"""Failure classification for bounded autonomous recovery.

A repeated action is not a recovery plan. This module turns the real error
text into a small set of causes, and says which kinds may be retried unchanged.
The agent still decides the concrete alternative; the classification only
stops it from treating every failure as transient.
"""

from __future__ import annotations

KINDS = ("transient", "tool", "assumption", "permission", "resource", "blocker", "unknown")

_TRANSIENT = (
    "timeout",
    "timed out",
    "temporarily",
    "temporal",
    "connection reset",
    "connection aborted",
    "connection refused",
    "network",
    "socket",
    "429",
    "502",
    "503",
    "504",
    "busy",
    "try again",
    "reintenta",
    "being used by another process",
    "está siendo usado por otro proceso",
)
_PERMISSION = (
    "permission denied",
    "access denied",
    "access is denied",
    "acceso denegado",
    "sin permiso",
    "not permitted",
    "unauthorized",
    "forbidden",
    "eperm",
    "eacces",
    "uac",
    "administrator",
    "administrador",
    "privilege",
    "winerror 5",
    "unauthorizedaccess",
)
_RESOURCE = (
    "no space",
    "disk full",
    "out of memory",
    "no hay espacio",
    "sin espacio",
    "quota",
    "too many open files",
    "resource exhausted",
    "unavailable",
)
_TOOL = (
    "unknown tool",
    "herramienta desconocida",
    "invalid action",
    "invalid json",
    "json inválido",
    "schema",
    "argument",
    "argumento",
    "unsupported",
    "no soportado",
    "bad request",
    "400",
    "not recognized as an internal or external command",
    "no se reconoce como un comando",
)
_ASSUMPTION = (
    "no such file",
    "not found",
    "no existe",
    "no encontrado",
    "does not exist",
    "404",
    "invalid path",
    "ruta inválida",
    "unknown window",
    "no encuentro",
    "wrong",
    "incorrect",
    "winerror 2",
    "system cannot find the path",
    "el sistema no puede encontrar",
)
_BLOCKER = (
    "captcha",
    "two-factor",
    "2fa",
    "verification code",
    "código de verificación",
    "login required",
    "inicia sesión",
    "sign in",
    "human",
    "blocked by",
    "blocked:",
)


def classify_failure(detail: object) -> str:
    text = str(detail or "").lower()
    if not text.strip():
        return "unknown"
    for kind, words in (
        ("permission", _PERMISSION),
        ("blocker", _BLOCKER),
        ("resource", _RESOURCE),
        ("tool", _TOOL),
        ("assumption", _ASSUMPTION),
        ("transient", _TRANSIENT),
    ):
        if any(word in text for word in words):
            return kind
    return "unknown"


def retry_unchanged(kind: str) -> bool:
    """Only a transient failure may be retried with the same action once."""
    return kind == "transient"


def advice(kind: str) -> str:
    return {
        "transient": "espera y reintenta una vez; si vuelve a fallar, cambia de método",
        "tool": "usa otra herramienta o corrige los argumentos; no repitas la misma llamada",
        "assumption": "vuelve a inspeccionar el estado real y corrige la ruta, ventana o suposición",
        "permission": "no insistas: usa una ruta o método permitido, o informa del bloqueo real",
        "resource": "comprueba el recurso disponible y usa una alternativa; no repitas la misma operación",
        "blocker": "no puedes resolverlo solo: pide al usuario solo lo imprescindible y detente",
        "unknown": "inspecciona el error real y elige una acción distinta; no repitas la misma llamada",
    }.get(kind, "inspecciona el error real y elige una acción distinta")
