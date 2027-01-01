"""Tool catalog for the Windows desktop agent (agent.py).

Every supported action has a known identifier, an argument schema and an
executor in Freefall.cs (Act). The risk policy lives in risk.py; every action
here is classified explicitly there. `validate()` rejects an unknown action or
missing/ill-typed arguments as a technical error before anything runs: an
unknown action is never confirmed and never executed arbitrarily.
"""

from __future__ import annotations

import math
import re
from typing import Any

ACTION_SPECS: dict[str, dict[str, Any]] = {
    "open": {"required": {"target": "text"}, "optional": {}},
    "focus": {"required": {"window": "number"}, "optional": {}},
    "close": {"required": {"window": "number"}, "optional": {}},
    "click": {
        "required": {},
        "optional": {"x": "number", "y": "number", "name": "text", "button": "text", "count": "number"},
        "either": (("x", "y"), ("name",)),
    },
    "drag": {"required": {"x": "number", "y": "number", "x2": "number", "y2": "number"}, "optional": {}},
    "scroll": {"required": {"x": "number", "y": "number"}, "optional": {"amount": "number"}},
    "type": {"required": {"text": "text"}, "optional": {"risk": "text"}},
    "keys": {"required": {"combo": "text"}, "optional": {"risk": "text"}},
    "set_clipboard": {"required": {"text": "text"}, "optional": {}},
    "wait": {"required": {}, "optional": {"seconds": "number"}},
    "wait_for": {"required": {"text": "text"}, "optional": {"seconds": "number"}},
    "files": {"required": {}, "optional": {"folder": "text"}},
    "highlight": {"required": {"x": "number", "y": "number"}, "optional": {"label": "text"}},
    # Research actions run in agent.py with web.py, not in the window.
    "search": {"required": {"query": "text"}, "optional": {}},
    "read": {"required": {"url": "text"}, "optional": {}},
}

# Local tools run in agent.py with workspace.py and memory.py; they never reach the window.
LOCAL_SPECS: dict[str, dict[str, Any]] = {
    "project_inspect": {"required": {}, "optional": {"path": "text"}},
    "list_files": {"required": {}, "optional": {"path": "text"}},
    "read_file": {"required": {"path": "text"}, "optional": {"offset": "number"}},
    "write_file": {"required": {"path": "text", "content": "text"}, "optional": {}},
    "run": {"required": {"command": "text"}, "optional": {"folder": "text", "seconds": "number"}},
    "clean_generated": {"required": {"folder": "text"}, "optional": {}},
    "clean_temp": {"required": {}, "optional": {"older_than_days": "number"}},
    "remember": {"required": {"key": "text", "text": "text"}, "optional": {}},
    "recall": {"required": {"query": "text"}, "optional": {}},
    "forget": {"required": {"key": "text"}, "optional": {}},
    "plan": {"required": {"steps": "text"}, "optional": {"goal": "text", "criteria": "text"}},
    "step": {"required": {"id": "text", "status": "text"}, "optional": {"evidence": "text"}},
    "browser": {"required": {"op": "text"}, "optional": {"url": "text", "ref": "number", "value": "text"}},
    "download": {"required": {"url": "text", "path": "text"}, "optional": {}},
    # Long-running commands run in the background; the agent observes them
    # with job_status/job_output/job_wait and stops them with job_cancel.
    "job_start": {"required": {"command": "text"}, "optional": {"folder": "text", "seconds": "number", "name": "text"}},
    "job_retry": {"required": {"id": "text"}, "optional": {"seconds": "number"}},
    "job_status": {"required": {"id": "text"}, "optional": {}},
    "job_output": {"required": {"id": "text"}, "optional": {"offset": "number"}},
    "job_wait": {"required": {"id": "text"}, "optional": {"seconds": "number"}},
    "job_cancel": {"required": {"id": "text"}, "optional": {}},
    "job_list": {"required": {}, "optional": {}},
    # Objective jobs run a whole autonomous objective in the background with
    # its own persistent plan and journal; they are observed like command jobs.
    "objective_start": {
        "required": {"objective": "text"},
        "optional": {"name": "text", "max_attempts": "number"},
    },
    "objective_status": {"required": {"id": "text"}, "optional": {}},
    "objective_output": {"required": {"id": "text"}, "optional": {"offset": "number"}},
    "objective_wait": {"required": {"id": "text"}, "optional": {"seconds": "number"}},
    "objective_cancel": {"required": {"id": "text"}, "optional": {}},
    "objective_retry": {"required": {"id": "text"}, "optional": {}},
    "objective_list": {"required": {}, "optional": {}},
}

LOCAL_ACTIONS = frozenset(LOCAL_SPECS)
DESKTOP_ACTIONS = frozenset(ACTION_SPECS) - {"search", "read"}


def known(kind: Any) -> bool:
    return isinstance(kind, str) and (kind in ACTION_SPECS or kind in LOCAL_SPECS)


def unsupported(action: Any) -> bool:
    """True when the model named an action outside the registered catalog."""
    return not (isinstance(action, dict) and known(action.get("action")))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_type(value: Any, expected: str) -> bool:
    if expected == "number":
        return _is_number(value)
    if expected == "text":
        return isinstance(value, str)
    return False


def validate(action: Any) -> str | None:
    """Error text when `action` has no valid executor/schema, else None."""
    if not isinstance(action, dict):
        return "acción inválida: no es un objeto JSON"
    kind = action.get("action")
    if not known(kind):
        return f"acción no soportada: {kind}"
    if action.get("_tool_error"):
        return f"argumentos inválidos en {kind}: {action['_tool_error']}"
    spec = ACTION_SPECS.get(kind) or LOCAL_SPECS[kind]
    for arg, expected in spec["required"].items():
        if arg not in action or action[arg] is None:
            return f"argumentos inválidos en {kind}: falta {arg}"
        if not _check_type(action[arg], expected):
            return f"argumentos inválidos en {kind}: {arg} debe ser {expected}"
        if expected == "text" and not str(action[arg]).strip():
            return f"argumentos inválidos en {kind}: {arg} está vacío"
    for arg, expected in spec.get("optional", {}).items():
        if arg in action and action[arg] is not None and not _check_type(action[arg], expected):
            return f"argumentos inválidos en {kind}: {arg} debe ser {expected}"
    either = spec.get("either")
    if either and not any(all(action.get(k) is not None and action.get(k) != "" for k in group) for group in either):
        options = " o ".join("+".join(group) for group in either)
        return f"argumentos inválidos en {kind}: falta {options}"

    # Bound model-supplied text before it reaches native APIs, tools or prompts.
    limits = {
        "open": {"target": 1024},
        "type": {"text": 1500, "risk": 300},
        "keys": {"combo": 100, "risk": 300},
        "set_clipboard": {"text": 100_000},
        "wait_for": {"text": 500},
        "files": {"folder": 1024},
        "project_inspect": {"path": 1024},
        "list_files": {"path": 1024},
        "read_file": {"path": 1024},
        "write_file": {"path": 1024},
        "run": {"folder": 1024},
        "clean_generated": {"folder": 1024},
        "remember": {"key": 80, "text": 1000},
        "recall": {"query": 1000},
        "forget": {"key": 80},
        "plan": {"goal": 1000, "criteria": 2000},
        "step": {"id": 40, "evidence": 500},
        "browser": {"url": 4096, "value": 2000},
        "download": {"url": 4096, "path": 1024},
        "job_start": {"command": 16_000, "folder": 1024, "name": 60},
        "job_retry": {"id": 40},
        "job_status": {"id": 40},
        "job_output": {"id": 40},
        "job_wait": {"id": 40},
        "job_cancel": {"id": 40},
        "objective_start": {"objective": 1000, "name": 80},
        "objective_status": {"id": 40},
        "objective_output": {"id": 40},
        "objective_wait": {"id": 40},
        "objective_cancel": {"id": 40},
        "objective_retry": {"id": 40},
    }
    for arg, maximum in limits.get(kind, {}).items():
        if arg in action and action[arg] is not None and len(action[arg]) > maximum:
            return f"argumentos inválidos en {kind}: {arg} supera {maximum} caracteres"

    # Native window handles are unsigned pointer-sized identifiers, not arbitrary floats.
    if kind in ("focus", "close") and "window" in action:
        window = action["window"]
        if int(window) != window or not 1 <= window <= (2**64 - 1):
            return f"argumentos inválidos en {kind}: window debe ser un identificador entero positivo"

    # Bound model-supplied values before they reach native APIs or file tools.
    for arg in ("x", "y", "x2", "y2"):
        if arg in action and action[arg] is not None and abs(action[arg]) > 100_000:
            return f"argumentos inválidos en {kind}: {arg} fuera de rango"
    if kind == "click" and "count" in action and action["count"] is not None:
        if int(action["count"]) != action["count"] or not 1 <= action["count"] <= 5:
            return "argumentos inválidos en click: count debe estar entre 1 y 5"
    if kind in ("wait", "wait_for") and "seconds" in action and action["seconds"] is not None:
        if not 0 <= action["seconds"] <= 120:
            return f"argumentos inválidos en {kind}: seconds debe estar entre 0 y 120"
    if kind == "scroll" and "amount" in action and action["amount"] is not None:
        if not -50 <= action["amount"] <= 50:
            return "argumentos inválidos en scroll: amount fuera de rango"
    if kind == "read_file" and "offset" in action and action["offset"] is not None:
        if int(action["offset"]) != action["offset"] or not 0 <= action["offset"] <= 2_000_000_000:
            return "argumentos inválidos en read_file: offset debe ser un entero no negativo"
    if kind == "browser":
        op = action["op"]
        if op not in {"goto", "snapshot", "fill", "select", "click", "close"}:
            return "argumentos inválidos en browser: operación no soportada"
        if op == "goto" and not str(action.get("url") or "").strip():
            return "argumentos inválidos en browser: goto necesita url"
        if op in ("fill", "select", "click"):
            ref = action.get("ref")
            if ref is None or int(ref) != ref or not 1 <= ref <= 60:
                return "argumentos inválidos en browser: ref debe estar entre 1 y 60"
    if kind in ("search", "recall"):
        value = action.get("query", "")
        if len(value) > (400 if kind == "search" else 1000):
            return f"argumentos inválidos en {kind}: consulta demasiado larga"
    if kind == "read" and len(action["url"]) > 4096:
        return "argumentos inválidos en read: URL demasiado larga"
    if kind == "write_file" and len(action["content"]) > 200_000:
        return "argumentos inválidos en write_file: archivo demasiado grande"
    if kind == "run":
        if len(action["command"]) > 16_000:
            return "argumentos inválidos en run: comando demasiado largo"
        if "seconds" in action and action["seconds"] is not None and not 1 <= action["seconds"] <= 600:
            return "argumentos inválidos en run: seconds debe estar entre 1 y 600"
    if kind == "clean_temp" and "older_than_days" in action and action["older_than_days"] is not None:
        days = action["older_than_days"]
        if not _is_number(days) or int(days) != days or not 7 <= days <= 365:
            return "argumentos inválidos en clean_temp: older_than_days debe ser un entero entre 7 y 365"
    if kind == "plan" and len(action["steps"]) > 20_000:
        return "argumentos inválidos en plan: plan demasiado largo"
    if kind == "download" and len(action["url"]) > 4096:
        return "argumentos inválidos en download: URL demasiado larga"
    if kind in (
        "job_status",
        "job_output",
        "job_wait",
        "job_cancel",
        "job_retry",
        "objective_status",
        "objective_output",
        "objective_wait",
        "objective_cancel",
        "objective_retry",
    ):
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,40}", action["id"]):
            return f"argumentos inválidos en {kind}: id de trabajo no válido"
    if kind == "job_start" and "seconds" in action and action["seconds"] is not None:
        if not 1 <= action["seconds"] <= 3600:
            return "argumentos inválidos en job_start: seconds debe estar entre 1 y 3600"
    if kind == "job_wait" and "seconds" in action and action["seconds"] is not None:
        if not 1 <= action["seconds"] <= 60:
            return "argumentos inválidos en job_wait: seconds debe estar entre 1 y 60"
    if kind == "job_retry" and "seconds" in action and action["seconds"] is not None:
        if not 1 <= action["seconds"] <= 3600:
            return "argumentos inválidos en job_retry: seconds debe estar entre 1 y 3600"
    if kind == "job_output" and "offset" in action and action["offset"] is not None:
        if int(action["offset"]) != action["offset"] or not 0 <= action["offset"] <= 2_000_000_000:
            return "argumentos inválidos en job_output: offset debe ser un entero no negativo"
    if kind == "objective_output" and "offset" in action and action["offset"] is not None:
        if int(action["offset"]) != action["offset"] or not 0 <= action["offset"] <= 2_000_000_000:
            return "argumentos inválidos en objective_output: offset debe ser un entero no negativo"
    if kind == "objective_wait" and "seconds" in action and action["seconds"] is not None:
        if not 1 <= action["seconds"] <= 60:
            return "argumentos inválidos en objective_wait: seconds debe estar entre 1 y 60"
    if kind == "objective_start" and "max_attempts" in action and action["max_attempts"] is not None:
        attempts = action["max_attempts"]
        if int(attempts) != attempts or not 1 <= attempts <= 3:
            return "argumentos inválidos en objective_start: max_attempts debe estar entre 1 y 3"
    return None
