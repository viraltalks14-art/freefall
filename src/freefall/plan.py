"""Persistent, dependency-aware execution plans for the desktop agent.

A step is complete only when its dependencies are complete, work was performed,
and concrete evidence was recorded. Plan updates are atomic and retain a short
audit trail so interrupted work can be resumed safely.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import time
import uuid
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from .risk import EMAIL, private
from .storage import atomic_write_json, file_lock

MAX_STEPS, MAX_FAILS, MAX_RECOVERIES = 30, 3, 2
MAX_GOAL, MAX_STEP, MAX_EVIDENCE = 1000, 300, 500
MAX_CRITERIA, MAX_CRITERION = 12, 240
STATUSES = {"pending", "done", "blocked"}
KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
PHONE = re.compile(r"(?<![\w])(?:\+?\d{1,3}[ .()/-]?)?(?:\d[ .()/-]?){8,12}(?![\w])")
# A follow-up keeps the unfinished plan; a different request starts its own.
CONTINUATION = re.compile(
    r"(?i)\b(?:contin[uú]a|contin[uú]e|sigue|sigues|retoma|reanuda|prosigue|lo mismo|como antes|"
    r"termina|acaba|reintenta|vuelve a intentar|int[eé]ntalo de nuevo|retry|"
    r"where were we|continue|resume|carry on|go on)\b"
)


def _safe_source(url: object) -> bool:
    if not isinstance(url, str) or not 1 <= len(url) <= 4096 or any(ord(char) < 32 for char in url):
        return False
    if private(url) or EMAIL.search(urllib.parse.unquote(url)):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        if port != (443 if parsed.scheme.lower() == "https" else 80):
            return False
        host = parsed.hostname.lower().rstrip(".")
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
            return False
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        return address is None or address.is_global
    except ValueError:
        return False


def _scrub(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if private(line):
            lines.append("[contenido privado oculto]")
            continue
        line = EMAIL.sub("[correo oculto]", line)
        line = PHONE.sub("[teléfono oculto]", line)
        lines.append(line)
    return "\n".join(lines)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _criteria(value: object) -> list[str]:
    """Measurable success criteria, one per line or separated by semicolons."""
    if value is None or value == "":
        return []
    if isinstance(value, str):
        parts = re.split(r"\r?\n|;", value)
    elif isinstance(value, (list, tuple)):
        parts = [str(item) for item in value]
    else:
        raise ValueError("criterios inválidos")
    out: list[str] = []
    for part in parts:
        text = _scrub(" ".join(part.split()))[:MAX_CRITERION].strip()
        if text and text not in out:
            out.append(text)
    if len(out) > MAX_CRITERIA:
        raise ValueError(f"demasiados criterios (máx. {MAX_CRITERIA})")
    return out


class Plan:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else None
        self._lock = file_lock(self.path) if self.path else threading.RLock()
        self.data = self._empty()
        if self.path:
            with self._lock:
                self._load()

    @staticmethod
    def _empty() -> dict:
        now = _now()
        return {
            "version": 2,
            "id": uuid.uuid4().hex,
            "request": "",
            "goal": "",
            "criteria": [],
            "created": now,
            "updated": now,
            "steps": {},
            "sources": [],
            "texts": {},
            "events": [],
        }

    def _quarantine(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            os.replace(self.path, self.path.with_name(f"{self.path.name}.corrupt-{time.time_ns()}"))
        except OSError:
            # Never overwrite unreadable state: keep it in place and start empty.
            pass

    def _load(self) -> None:
        assert self.path is not None
        try:
            raw = json.loads(self.path.read_text("utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError, UnicodeError):
            self._quarantine()
            return
        try:
            self.data = self._normalise(raw)
        except (TypeError, ValueError, KeyError):
            self._quarantine()
            self.data = self._empty()

    def _normalise(self, raw: object) -> dict:
        """Validate state while migrating the previous unversioned schema."""
        if not isinstance(raw, dict) or not isinstance(raw.get("steps"), dict):
            raise ValueError("estructura de plan inválida")
        version = raw.get("version", 1)  # previous persisted plans were unversioned
        if isinstance(version, bool) or not isinstance(version, int) or version not in (1, 2):
            raise ValueError("versión de plan no compatible")
        if len(raw["steps"]) > MAX_STEPS:
            raise ValueError("demasiados pasos")
        goal = raw.get("goal", "")
        if not isinstance(goal, str) or len(goal) > MAX_GOAL:
            raise ValueError("objetivo inválido")
        request = raw.get("request", "")
        if not isinstance(request, str) or len(request) > MAX_GOAL:
            raise ValueError("petición inválida")
        criteria = _criteria(raw.get("criteria", []))
        steps: dict[str, dict] = {}
        for key, source in raw["steps"].items():
            if not isinstance(key, str) or not KEY.fullmatch(key) or not isinstance(source, dict):
                raise ValueError("identificador de paso inválido")
            what, status = source.get("what"), source.get("status", "pending")
            if not isinstance(what, str) or not what.strip() or len(what) > MAX_STEP or status not in STATUSES:
                raise ValueError(f"paso inválido: {key}")
            deps = source.get("deps", [])
            if not isinstance(deps, list) or any(not isinstance(d, str) or not KEY.fullmatch(d) for d in deps):
                raise ValueError(f"dependencias inválidas: {key}")
            if len(set(deps)) != len(deps) or key in deps:
                raise ValueError(f"dependencias repetidas o cíclicas: {key}")
            evidence = source.get("evidence", "")
            error = source.get("error", "")
            fails, recoveries = source.get("fails", 0), source.get("recoveries", 0)
            if (
                not isinstance(evidence, str)
                or not isinstance(error, str)
                or not isinstance(fails, int)
                or isinstance(fails, bool)
                or not 0 <= fails <= 100
            ):
                raise ValueError(f"estado inválido: {key}")
            if not isinstance(recoveries, int) or isinstance(recoveries, bool) or not 0 <= recoveries <= MAX_RECOVERIES:
                raise ValueError(f"recuperaciones inválidas: {key}")
            steps[key] = {
                "what": what,
                "status": status,
                "deps": list(deps),
                "evidence": evidence[:MAX_EVIDENCE],
                "error": error[:MAX_EVIDENCE],
                "fails": fails,
                "recoveries": recoveries,
            }
        for key, step in steps.items():
            missing = [d for d in step["deps"] if d not in steps]
            if missing:
                raise ValueError(f"dependencias inexistentes en {key}: {', '.join(missing)}")
        self._check_acyclic(steps)
        # Never trust a saved completed state if its prerequisites are incomplete.
        for key in self._topological(steps):
            step = steps[key]
            if step["status"] == "done" and any(steps[d]["status"] != "done" for d in step["deps"]):
                step.update(status="pending", evidence="")
        sources = raw.get("sources", [])
        texts = raw.get("texts", {})
        events = raw.get("events", [])
        if not isinstance(sources, list):
            sources = []
        sources = list(dict.fromkeys(url for url in sources if _safe_source(url)))[-500:]
        if not isinstance(texts, dict):
            texts = {}
        texts = {
            str(k): _scrub(v)[-6000:]
            for k, v in texts.items()
            if isinstance(k, str) and _safe_source(k) and isinstance(v, str)
        }
        if not isinstance(events, list):
            events = []
        valid_events = []
        for event in events[-200:]:
            if not isinstance(event, dict) or not isinstance(event.get("event"), str):
                continue
            valid_events.append(
                {
                    "at": str(event.get("at", ""))[:64],
                    "event": str(event["event"])[:64],
                    "step": str(event.get("step", ""))[:40],
                    "detail": _scrub(str(event.get("detail", "")))[:MAX_EVIDENCE],
                }
            )
        return {
            "version": 2,
            "id": raw.get("id") if isinstance(raw.get("id"), str) else uuid.uuid4().hex,
            "request": request,
            "goal": goal,
            "criteria": criteria,
            "created": raw.get("created") if isinstance(raw.get("created"), str) else _now(),
            "updated": raw.get("updated") if isinstance(raw.get("updated"), str) else _now(),
            "steps": steps,
            "sources": list(dict.fromkeys(sources))[-500:],
            "texts": dict(list(texts.items())[-60:]),
            "events": valid_events,
        }

    @staticmethod
    def _check_acyclic(steps: dict[str, dict]) -> None:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(key: str) -> None:
            if key in visiting:
                raise ValueError(f"dependencias circulares en {key}")
            if key in visited:
                return
            visiting.add(key)
            for dep in steps[key]["deps"]:
                visit(dep)
            visiting.remove(key)
            visited.add(key)

        for key in steps:
            visit(key)

    @staticmethod
    def _topological(steps: dict[str, dict]) -> list[str]:
        ordered: list[str] = []
        seen: set[str] = set()

        def visit(key: str) -> None:
            if key in seen:
                return
            for dep in steps[key]["deps"]:
                visit(dep)
            seen.add(key)
            ordered.append(key)

        for key in steps:
            visit(key)
        return ordered

    def _event(self, event: str, key: str = "", detail: str = "") -> None:
        events = self.data.setdefault("events", [])
        events.append({"at": _now(), "event": event[:64], "step": key[:40], "detail": _scrub(detail)[:MAX_EVIDENCE]})
        self.data["events"] = events[-200:]

    def save(self) -> None:
        with self._lock:
            self.data["updated"] = _now()
            if self.path:
                atomic_write_json(self.path, self.data)

    def pending(self) -> list[str]:
        with self._lock:
            return [k for k, step in self.data["steps"].items() if step["status"] != "done"]

    def ready(self) -> list[str]:
        """Steps ready to run now: pending and all dependencies already done."""
        with self._lock:
            return [
                key
                for key, step in self.data["steps"].items()
                if step["status"] == "pending"
                and all(self.data["steps"][dep]["status"] == "done" for dep in step["deps"])
            ]

    def begin(self, request: str) -> str:
        """Bind the persistent plan to the user's current objective.

        A different request must not inherit the previous objective's steps:
        that made a new task look half-done and could make the verifier accept
        old evidence. A short follow-up ("continue", "retoma") keeps the plan.
        Returns "same", "new", "resumed" or "reset".
        """
        with self._lock:
            if not isinstance(request, str):
                raise ValueError("la petición debe ser texto")
            request = request.strip()[:MAX_GOAL]
            if not request:
                raise ValueError("la petición está vacía")
            old_request = self.data.get("request") or self.data.get("goal") or ""
            old_goal = self.data.get("goal") or ""
            if not old_request:
                self.data["request"] = request
                if not old_goal:
                    self.data["goal"] = request
                self.save()
                return "new"
            if old_request == request:
                return "same"
            if CONTINUATION.search(request):
                self.data["request"] = old_request
                self._event("plan_resumed", detail=request)
                self.save()
                return "resumed"
            self._event("objective_changed", detail=f"anterior: {old_goal or old_request}")
            self.data.update(
                request=request,
                goal=request,
                criteria=[],
                steps={},
                sources=[],
                texts={},
            )
            self.save()
            return "reset"

    def criteria_text(self) -> str:
        with self._lock:
            criteria = self.data.get("criteria") or []
            return "\n".join(f"- {item}" for item in criteria) or "(sin criterios explícitos)"

    def set(self, text: str, goal: str, criteria: str = "") -> str:
        """Parse `id | deps | description`; a plain line depends on the prior line."""
        with self._lock:
            if not isinstance(text, str) or not isinstance(goal, str):
                raise ValueError("plan y objetivo deben ser texto")
            goal = goal.strip()[:MAX_GOAL]
            if not goal:
                raise ValueError("el objetivo del plan está vacío")
            success = _criteria(criteria)
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            if not 0 < len(lines) <= MAX_STEPS:
                raise ValueError(f"el plan necesita entre 1 y {MAX_STEPS} pasos")

            definitions: dict[str, tuple[list[str], str]] = {}
            previous = ""
            for number, line in enumerate(lines, 1):
                parts = [part.strip() for part in line.split("|", 2)]
                if len(parts) == 3:
                    key, raw_deps, what = parts
                    deps = [dep.strip() for dep in raw_deps.split(",") if dep.strip()]
                else:
                    key, deps, what = str(number), ([previous] if previous else []), line
                if not KEY.fullmatch(key) or key in definitions or not what:
                    raise ValueError(f"identificador o descripción inválida/repetida: {line[:80]}")
                if len(what) > MAX_STEP:
                    raise ValueError(f"descripción demasiado larga en {key} (máx. {MAX_STEP})")
                if len(deps) != len(set(deps)) or key in deps:
                    raise ValueError(f"dependencias repetidas o circulares en {key}")
                definitions[key] = (deps, what)
                previous = key

            unknown = sorted({dep for deps, _ in definitions.values() for dep in deps if dep not in definitions})
            if unknown:
                raise ValueError(f"dependencias inexistentes: {', '.join(unknown)}")
            graph = {key: {"deps": deps} for key, (deps, _) in definitions.items()}
            self._check_acyclic(graph)

            new_goal = self.data.get("goal") != goal
            old_steps = {} if new_goal else self.data.get("steps", {})
            steps: dict[str, dict] = {}
            for key, (deps, what) in definitions.items():
                old = old_steps.get(key) if isinstance(old_steps, dict) else None
                unchanged = isinstance(old, dict) and old.get("what") == what and old.get("deps") == deps
                if unchanged:
                    steps[key] = dict(old)
                else:
                    steps[key] = {"status": "pending", "fails": 0, "recoveries": 0, "evidence": "", "error": ""}
                steps[key].update(what=what, deps=deps)
            # A verification continuation is not part of the model's rewritten
            # plan; keep it visible until its work is actually recorded.
            if isinstance(old_steps, dict):
                for key, old in old_steps.items():
                    if key not in steps and re.fullmatch(r"fix\d+", key) and isinstance(old, dict):
                        steps[key] = dict(old)
            for key in self._topological(steps):
                step = steps[key]
                if step["status"] == "done" and any(steps[dep]["status"] != "done" for dep in step["deps"]):
                    step.update(status="pending", evidence="")

            if new_goal:
                self.data.update(sources=[], texts={}, criteria=success)
                self._event("new_goal", detail=goal)
            elif self.data.get("steps") != steps:
                if success:
                    self.data["criteria"] = success
                self._event("plan_updated", detail=f"{len(steps)} pasos")
            elif success and success != self.data.get("criteria"):
                self.data["criteria"] = success
                self._event("criteria_updated", detail=f"{len(success)} criterios")
            self.data.update(goal=goal, steps=steps)
            self.save()
            return self.render()

    def _invalidate_dependents(self, key: str) -> None:
        """A reopened prerequisite makes completed descendants pending again."""
        changed = True
        invalid = {key}
        while changed:
            changed = False
            for child, step in self.data["steps"].items():
                if child not in invalid and any(dep in invalid for dep in step["deps"]):
                    invalid.add(child)
                    changed = True
                    if step["status"] == "done":
                        step.update(status="pending", evidence="")
                        self._event("dependent_reopened", child, f"dependencia {key} reabierta")

    def update(self, key: str, status: str, evidence: str, worked: bool) -> str:
        with self._lock:
            if not isinstance(key, str) or not isinstance(status, str) or not isinstance(evidence, str):
                raise ValueError("id, estado y prueba deben ser texto")
            step = self.data["steps"].get(key)
            if not step:
                raise ValueError(f"no existe el paso {key}")
            if status not in ("done", "failed", "pending"):
                raise ValueError("status debe ser done, failed o pending")
            evidence = evidence.strip()[:MAX_EVIDENCE]
            if status == "done":
                missing = [dep for dep in step["deps"] if self.data["steps"][dep]["status"] != "done"]
                if missing:
                    raise ValueError(f"faltan antes: {', '.join(missing)}")
                if not evidence or not worked:
                    raise ValueError("para cerrar un paso hay que hacerlo y aportar la prueba")
            if step["status"] == "blocked" and status != "pending":
                raise ValueError("paso bloqueado: reábrelo primero con status=pending y un método distinto")
            if step["status"] == "blocked" and status == "pending":
                if not evidence or evidence == step["evidence"]:
                    raise ValueError("para reabrirlo describe un método distinto")
                if step.get("recoveries", 0) >= MAX_RECOVERIES:
                    raise ValueError("límite de recuperaciones alcanzado; revisa el método manualmente")
                step.update(recoveries=step.get("recoveries", 0) + 1, fails=0)
            if status == "failed":
                step["fails"] = min(100, step.get("fails", 0) + 1)
                step["error"] = evidence or step.get("error", "")
                status = "blocked" if step["fails"] >= MAX_FAILS else "pending"
            old_status = step["status"]
            step.update(status=status, evidence=evidence)
            if status == "done":
                step["error"] = ""
            if old_status == "done" and status != "done":
                self._invalidate_dependents(key)
            self._event("step_updated", key, f"{old_status} -> {status}: {evidence}")
            self.save()
            return f"{key}: {status}"

    def unblock(self, reason: str = "") -> list[str]:
        """Reopen blocked steps within the recovery limit.

        `reason` should name the failure and the different method to try, so
        the next model turn cannot repeat the blocked action blindly.
        """
        with self._lock:
            reopened: list[str] = []
            why = " ".join(str(reason or "").split())[:MAX_EVIDENCE]
            for key, step in self.data["steps"].items():
                if step["status"] != "blocked" or step.get("recoveries", 0) >= MAX_RECOVERIES:
                    continue
                method = f"reintento {step.get('recoveries', 0) + 1}"
                evidence = f"{why} ({method})" if why else f"reintento solicitado por el usuario ({method})"
                step.update(
                    status="pending",
                    fails=0,
                    recoveries=step.get("recoveries", 0) + 1,
                    evidence=evidence[:MAX_EVIDENCE],
                )
                self._invalidate_dependents(key)
                self._event("step_reopened", key, evidence)
                reopened.append(key)
            if reopened:
                self.save()
            return reopened

    def add_text(self, url: str, text: str) -> None:
        """Store bounded text actually read from a public HTTP(S) source."""
        with self._lock:
            if not _safe_source(url) or not isinstance(text, str):
                return
            texts = self.data.setdefault("texts", {})
            old = texts.pop(url, "")
            clean = " ".join(_scrub(text).split())[-6000:]
            texts[url] = (old if clean in old else f"{old} {clean}")[-6000:]
            for stale in list(texts)[:-60]:
                del texts[stale]
            self.add_sources([url])
            self.save()

    def add_sources(self, urls) -> None:
        with self._lock:
            current = self.data.setdefault("sources", [])
            new = [url for url in urls if _safe_source(url) and url not in current]
            if new:
                self.data["sources"] = (current + new)[-500:]
                self.save()

    def continuation(self, evidence: str) -> str:
        """Add a pending step for work the verifier says is still missing.

        The step is deliberately explicit and evidence-based, so the model
        does not simply mark the objective done again because every old step
        already says "done".
        """
        with self._lock:
            if not isinstance(evidence, str):
                raise ValueError("la evidencia debe ser texto")
            if len(self.data.get("steps", {})) >= MAX_STEPS:
                raise ValueError(f"el plan ya tiene {MAX_STEPS} pasos; no puedo añadir la continuación")
            number = 1
            while f"fix{number}" in self.data["steps"]:
                number += 1
            key = f"fix{number}"
            what = " ".join(evidence.split())[:MAX_STEP] or "Completar lo que falta y verificarlo"
            self.data["steps"][key] = {
                "what": what,
                "deps": [],
                "status": "pending",
                "fails": 0,
                "recoveries": 0,
                "evidence": "",
            }
            self._event("continuation", key, what)
            self.save()
            return self.render()

    def render(self) -> str:
        with self._lock:
            criteria = self.data.get("criteria") or []
            if not self.pending():
                if not criteria:
                    return "(sin plan pendiente)"
                return "OBJETIVO: " + self.data["goal"] + "\nCRITERIOS DE ÉXITO:\n" + self.criteria_text()
            lines = [f"OBJETIVO: {self.data['goal']}"]
            if criteria:
                lines.append("CRITERIOS DE ÉXITO:\n" + self.criteria_text())
            ready = set(self.ready())
            for key, step in self.data["steps"].items():
                after = f" (depende de {', '.join(step['deps'])})" if step["deps"] else ""
                mark = " [LISTO PARA EJECUTAR]" if key in ready else ""
                note = f" — prueba: {step['evidence']}" if step["evidence"] else ""
                error = f" — último fallo: {step['error']}" if step.get("error") else ""
                lines.append(f"[{step['status']}] {key}: {step['what']}{after}{mark}{note}{error}")
            blocked = [key for key, step in self.data["steps"].items() if step["status"] == "blocked"]
            if blocked:
                lines.append(
                    "BLOQUEADOS: "
                    + ", ".join(blocked)
                    + ". No repitas el mismo método: reábrelos con step status=pending y una prueba del método nuevo."
                )
            return "\n".join(lines)
