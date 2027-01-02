"""Provider-independent tool schemas and native tool-call helpers.

Providers stream native calls as `ToolCall` objects (see `freefall.types`).
The desktop agent still executes its existing action dictionaries, so this
module is the single place that translates between the two worlds:

- action schemas -> JSON Schema tool descriptions;
- a native call -> an action with `_tool_call_id` metadata;
- an action result -> a tool message associated with the call id.
"""

from __future__ import annotations

import json
from typing import Any, Iterable

from .actions import ACTION_SPECS, LOCAL_SPECS
from .types import Message, ToolCall, ToolSpec


def parse_actions(text: str) -> list[dict[str, Any]]:
    """Every JSON object with an "action" in the model's reply, in order."""
    out, i, decoder = [], 0, json.JSONDecoder()
    while (i := text.find("{", i)) >= 0:
        try:
            obj, i = decoder.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        if isinstance(obj, dict) and "action" in obj:
            out.append(obj)
        elif isinstance(obj, list):
            out.extend(item for item in obj if isinstance(item, dict) and "action" in item)
    return out


# Actions handled by Agent before `actions.validate`: control flow, not tools
# with side effects, but the model must be able to call them natively too.
CONTROL_SPECS: dict[str, dict[str, Any]] = {
    "done": {"required": {"summary": "text"}, "optional": {}},
    "ask": {"required": {"question": "text"}, "optional": {}},
    "reply": {"required": {"text": "text"}, "optional": {}},
    "fail": {"required": {"reason": "text"}, "optional": {}},
}

DESCRIPTIONS: dict[str, str] = {
    "open": "Open an application, file or URL on the desktop.",
    "focus": "Focus a window by its numeric window id.",
    "close": "Close a window by its numeric window id.",
    "click": "Click at screen coordinates or on a named element.",
    "drag": "Drag from one screen point to another.",
    "scroll": "Scroll at a screen point.",
    "type": "Type text into the focused field.",
    "keys": "Press a key combination, such as ctrl+s.",
    "set_clipboard": "Replace the clipboard text.",
    "wait": "Wait a bounded number of seconds.",
    "wait_for": "Wait until named text appears on screen.",
    "files": "List a standard user folder.",
    "highlight": "Show the user a spot without clicking it.",
    "search": "Search the web and return titles, links and snippets.",
    "read": "Read the text of a public HTTP(S) page.",
    "project_inspect": "Inspect a project: manifests, files and likely test commands.",
    "list_files": "List files inside Freefall Projects.",
    "read_file": "Read a text file inside Freefall Projects.",
    "write_file": "Write a text file inside Freefall Projects.",
    "run": "Run a PowerShell or shell command and return its output.",
    "clean_generated": "Remove regenerable build/cache folders under a project.",
    "clean_temp": "Remove stale files from the user's temporary folder.",
    "remember": "Remember a durable note for later objectives.",
    "recall": "Recall remembered notes matching a query.",
    "forget": "Delete a remembered note by key.",
    "plan": "Create or replace the execution plan with measurable success criteria.",
    "step": "Mark a plan step done, failed or pending with evidence.",
    "browser": "Drive the controlled browser: goto, snapshot, fill, select, click or close.",
    "download": "Download a public URL into Freefall Projects.",
    "job_start": "Start a long-running command in the background.",
    "job_retry": "Start a fresh attempt of an interrupted, failed or timed-out background job.",
    "job_status": "Inspect one background job.",
    "job_output": "Read new output from a background job.",
    "job_wait": "Wait up to 60 seconds for a background job.",
    "job_cancel": "Cancel a background job and its process tree.",
    "job_list": "List background jobs.",
    "objective_start": "Start a whole autonomous objective in the background with its own persistent plan and journal.",
    "objective_status": "Inspect one autonomous objective job.",
    "objective_output": "Read the checkpoint history of an autonomous objective job.",
    "objective_wait": "Wait up to 60 seconds for an autonomous objective job.",
    "objective_cancel": "Cancel an autonomous objective job.",
    "objective_retry": "Resume an interrupted, failed or unverified objective job.",
    "objective_list": "List autonomous objective jobs.",
    "done": "Finish only when the whole objective is achieved.",
    "ask": "Ask the user only for information that cannot be discovered safely.",
    "reply": "Answer conversationally without touching the desktop.",
    "fail": "Stop because the objective cannot be achieved.",
}

MAX_TOOL_CALLS = 16
MAX_TOOL_ARGUMENT_CHARS = 200_000


def _schema_type(expected: str) -> dict[str, str]:
    return {"type": "number" if expected == "number" else "string"}


def _schema(kind: str, spec: dict[str, Any]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for arg, expected in {**spec.get("required", {}), **spec.get("optional", {})}.items():
        properties[arg] = _schema_type(expected)
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    required = list(spec.get("required", {}))
    if required:
        schema["required"] = required
    if "either" in spec:
        schema["description"] = "Provide " + " or ".join("+".join(group) for group in spec["either"]) + "."
    return schema


def tool_specs() -> list[ToolSpec]:
    """The complete native tool catalog, in stable order."""
    specs: list[ToolSpec] = []
    for kind, spec in {**ACTION_SPECS, **LOCAL_SPECS, **CONTROL_SPECS}.items():
        specs.append(
            ToolSpec(
                name=kind,
                description=DESCRIPTIONS.get(kind, f"Freefall action {kind}."),
                parameters=_schema(kind, spec),
            )
        )
    return specs


def parse_arguments(raw: object) -> tuple[dict[str, Any], str]:
    """Parse a provider's argument text into an object.

    Returns `(arguments, error)`. An already-parsed dict is accepted. A JSON
    list, scalar or invalid JSON is an error, never a guessed argument object.
    """
    if isinstance(raw, dict):
        return raw, ""
    if raw is None:
        return {}, ""
    text = str(raw)
    if len(text) > MAX_TOOL_ARGUMENT_CHARS:
        return {}, f"argumentos demasiado grandes ({len(text)} caracteres)"
    if not text.strip():
        return {}, ""
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return {}, "argumentos no son JSON válido"
    if not isinstance(value, dict):
        return {}, "los argumentos deben ser un objeto JSON"
    return value, ""


def make_call(call_id: object, name: object, raw: object) -> ToolCall:
    """A normalised call from provider-specific fields."""
    arguments, error = parse_arguments(raw)
    identifier = str(call_id or "").strip()
    tool_name = str(name or "").strip()
    if not identifier:
        identifier = f"call_{abs(hash((tool_name, str(raw)))) & 0xFFFFFFFF:08x}"
    if not tool_name:
        error = error or "la llamada no indica el nombre de la herramienta"
    return ToolCall(identifier[:120], tool_name[:80], arguments, str(raw or "")[:MAX_TOOL_ARGUMENT_CHARS], error)


def action_from_call(call: ToolCall) -> dict[str, Any]:
    """An Agent action carrying the native call id for result association."""
    action = dict(call.arguments)
    action["action"] = call.name
    action["_tool_call_id"] = call.id
    if call.error:
        action["_tool_error"] = call.error
    return action


def strip_metadata(action: dict[str, Any]) -> dict[str, Any]:
    """The action without native transport metadata, for validation/signatures."""
    return {key: value for key, value in action.items() if not key.startswith("_tool_")}


def tool_result_message(call: ToolCall | str, content: str) -> Message:
    """A provider-neutral tool result message for one call id."""
    call_id = call.id if isinstance(call, ToolCall) else str(call)
    name = call.name if isinstance(call, ToolCall) else ""
    return Message("tool", str(content)[:MAX_TOOL_ARGUMENT_CHARS], tool_call_id=call_id, name=name)


def assistant_message(text: str, calls: Iterable[ToolCall]) -> Message:
    return Message("assistant", str(text), tool_calls=list(calls))


def is_native(provider: object) -> bool:
    """Whether this provider can send and receive native structured calls."""
    return bool(getattr(provider, "supports_tools", False)) and callable(getattr(provider, "stream_tools", None))
