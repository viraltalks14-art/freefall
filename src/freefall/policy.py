"""Single execution policy for every Freefall path (V10.1).

No component decides on its own whether to ask the user. `agent.py`, the
Windows app, `safety/gate.py` and Brain all end here. Every decision is a
structured outcome, never guessed from words in free text:

- ALLOW: a normal operation (mouse, keyboard, shortcuts, opening apps,
  switching windows, browsing, searches, reading public pages, waits,
  screenshots, visual inspection, UI Automation, selecting elements, typing,
  copy/paste, normal file work, documents, project edits, native Windows command execution in the signed-in user context, normal forms, chained actions, full research, reading results, verifying work). It runs automatically. There is no prompt.
- BLOCK: a critical action (payment, transfer, purchase, irreversible or mass
  unrequested or system-critical deletion, critical security change, private
  or confidential data to a third party, important external publication,
  high-risk administration). It is
  blocked automatically and logged in the activity log, non-modally. It is
  never executed and never confirmed.
- UNCERTAIN: the target or effect could not be established (an unknown focused
  element or target, no usable risk score, a truncated check, a named element
  that was not found). The caller gets an explicit flag from the risk engine
  or the safety gate; no text is matched. It is not executed; the reason is
  recorded and the model looks again or uses another way.
- ERROR: an unknown action, invalid arguments or a missing executor. It is a
  technical error, logged non-modally, never executed and never confirmed.

Nothing in this module opens a window or waits for a user's yes.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import actions, risk
from .risk import EMAIL, HIGH, private

ALLOW, BLOCK, ERROR, UNCERTAIN = "allow", "block", "error", "uncertain"


@dataclass(frozen=True)
class Decision:
    outcome: str
    reason: str = ""
    risk: str = ""
    undo: bool = False

    def allowed(self) -> bool:
        return self.outcome == ALLOW

    def blocked(self) -> bool:
        return self.outcome == BLOCK

    def error(self) -> bool:
        return self.outcome == ERROR

    def uncertain(self) -> bool:
        return self.outcome == UNCERTAIN


def decide_action(
    action: object, ctx: dict | None = None, *, task: str = "", tainted: bool = False, trusted: bool = True
) -> Decision:
    """Policy for one agent action (agent.py and the Windows app)."""
    problem = actions.validate(action)
    if problem:
        return Decision(ERROR, problem)
    if action["action"] in actions.LOCAL_ACTIONS:
        return decide_local(action, tainted)
    result = risk.classify(action, ctx or {}, task, tainted, trusted=trusted)
    if result.uncertain:
        return Decision(UNCERTAIN, result.reason or "destino incierto", result.level, result.undo)
    if result.level == HIGH:
        return Decision(BLOCK, result.reason or "acción crítica", result.level, result.undo)
    return Decision(ALLOW, result.reason, result.level, result.undo)


def research_leak(action: dict, task: str, tainted: bool) -> bool:
    """True when a search or page request would send private data to a website.

    Private data is blocked even when the user wrote it in the task: a local
    instruction never authorizes sending it to an external search engine.
    """
    what = str(action.get("query") or action.get("url") or "")
    query = what.split("?", 1)[-1] if action.get("url") else what
    if private(what) or private(query) or EMAIL.search(what) or EMAIL.search(query):
        return True
    return bool(tainted and action.get("url") and "?" in what)


def decide_research(action: dict, task: str = "", tainted: bool = False) -> Decision:
    """Policy for a web search or page read."""
    problem = actions.validate(action)
    if problem:
        return Decision(ERROR, problem)
    if research_leak(action, task, tainted):
        return Decision(BLOCK, "enviar datos privados a una web")
    return Decision(ALLOW, "investigación web")


def decide_local(
    action: dict,
    tainted: bool = False,
    run_allowed: bool = False,
    *,
    native_execution: bool = False,
    task: str = "",
    trusted: bool = True,
) -> Decision:
    """Policy for local tools and commands executed on the user's Windows host."""
    problem = actions.validate(action)
    if problem:
        return Decision(ERROR, problem)
    kind = action["action"]
    if tainted and kind in (
        "run",
        "job_start",
        "job_retry",
        "objective_start",
        "objective_retry",
        "clean_generated",
        "clean_temp",
        "remember",
        "forget",
    ):
        return Decision(BLOCK, "había contenido hostil en esta tarea")
    if kind in ("run", "job_start", "job_retry") and not run_allowed:
        return Decision(ERROR, "no hay un ejecutor disponible en esta instalación")
    if kind in ("run", "job_start", "job_retry") and native_execution:
        shell_result = risk.classify_shell_command(action.get("command", ""), task, trusted=trusted, tainted=tainted)
        if shell_result.level == HIGH:
            return Decision(BLOCK, shell_result.reason, shell_result.level)
    if kind == "browser":
        if tainted and action["op"] in ("fill", "select", "click"):
            return Decision(BLOCK, "había contenido hostil en esta tarea")
        if action.get("url") and research_leak({"action": "read", "url": action["url"]}, "", tainted):
            return Decision(BLOCK, "enviar datos privados a una web")
    if kind == "download" and research_leak(action, "", tainted):
        return Decision(BLOCK, "enviar datos privados a una web")
    return Decision(ALLOW, "herramienta local")


def decide_verdict(verdict_action: str, reason: str = "", risk_score=None, *, uncertain: bool = False) -> Decision:
    """Policy for a Brain / safety gate verdict.

    The gate's "confirm" means it found a critical or ambiguous line. V10.1
    never turns that into a confirmation request. `uncertain` is the
    structured flag from the gate (`Verdict.uncertain`): true means the gate
    could not establish the target or the risk, so the decision is UNCERTAIN.
    Otherwise a "confirm" is a critical action and the decision is BLOCK.
    A hard "deny" is blocked too. An unknown verdict is a technical error.
    """
    if verdict_action == "allow":
        return Decision(ALLOW, reason, "" if risk_score is None else str(risk_score))
    if verdict_action == "deny":
        return Decision(BLOCK, reason or "acción crítica", "" if risk_score is None else str(risk_score))
    if verdict_action == "confirm":
        outcome = UNCERTAIN if uncertain else BLOCK
        default = "destino incierto" if uncertain else "acción crítica"
        return Decision(outcome, reason or default, "" if risk_score is None else str(risk_score))
    return Decision(ERROR, f"veredicto desconocido: {verdict_action}")


def notice_text(decision: Decision) -> str:
    """Short non-modal activity text for a block or a technical error."""
    if decision.outcome == BLOCK:
        return f"Bloqueado por seguridad: {decision.reason}"
    if decision.outcome == UNCERTAIN:
        return f"No ejecutado (destino incierto): {decision.reason}. Vuelve a mirar o usa otro método."
    if decision.outcome == ERROR:
        return f"Error técnico: {decision.reason}"
    return decision.reason
