"""Bounded, persistent execution journal for one desktop objective.

The plan says what remains. This journal says what was actually tried, what
the tool reported, which attempts recovered, and which evidence was observed.
It is scoped to the current objective so an earlier task's command output can
never become evidence for a later one. On process start an unfinished journal
is marked interrupted; the agent can inspect it before deciding whether to
resume the objective or start a new one.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .redact import redact
from .storage import atomic_write_json, file_lock
from .typed_text import scrub

MAX_OBJECTIVE = 1000
MAX_ACTION, MAX_DETAIL, MAX_SUMMARY = 300, 1200, 2000
MAX_RECORDS, MAX_PREVIOUS_RECORDS = 240, 20
STATUSES = {"idle", "active", "completed", "partial", "failed", "stopped", "interrupted"}
PHASES = {"attempted", "executed", "verified", "failed", "blocked"}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean(value: object, limit: int) -> str:
    text = redact(str(value or ""))
    return scrub(text).replace("\x00", "")[:limit]


class Journal:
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
            "version": 1,
            "id": uuid.uuid4().hex,
            "objective": "",
            "task_id": "",
            "status": "idle",
            "created": now,
            "updated": now,
            "summary": "",
            "records": [],
            "previous": None,
        }

    def _quarantine(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            os.replace(self.path, self.path.with_name(f"{self.path.name}.corrupt-{time.time_ns()}"))
        except OSError:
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
        if not isinstance(raw, dict) or raw.get("version") != 1:
            raise ValueError("versión de cuaderno no compatible")
        objective = raw.get("objective", "")
        if not isinstance(objective, str) or len(objective) > MAX_OBJECTIVE:
            raise ValueError("objetivo inválido")
        task_id = raw.get("task_id", "")
        if not isinstance(task_id, str) or len(task_id) > 40:
            raise ValueError("tarea inválida")
        status = raw.get("status", "idle")
        if status not in STATUSES:
            raise ValueError("estado inválido")
        records = []
        for item in (raw.get("records") or [])[-MAX_RECORDS:]:
            if not isinstance(item, dict):
                continue
            records.append(
                {
                    "at": _clean(item.get("at"), 64),
                    "kind": _clean(item.get("kind"), 40),
                    "action": _clean(item.get("action"), MAX_ACTION),
                    "outcome": _clean(item.get("outcome"), 40),
                    "detail": _clean(item.get("detail"), MAX_DETAIL),
                    "evidence": bool(item.get("evidence")),
                    "phase": _clean(item.get("phase"), 20)
                    if isinstance(item.get("phase"), str) and item.get("phase") in PHASES
                    else ("verified" if item.get("evidence") else "executed"),
                }
            )
        previous = raw.get("previous")
        if previous is not None:
            if not isinstance(previous, dict):
                previous = None
            else:
                previous = {
                    "objective": _clean(previous.get("objective"), MAX_OBJECTIVE),
                    "status": _clean(previous.get("status"), 40),
                    "summary": _clean(previous.get("summary"), MAX_SUMMARY),
                    "records": [
                        record
                        for record in (previous.get("records") or [])[-MAX_PREVIOUS_RECORDS:]
                        if isinstance(record, dict)
                    ],
                }
        data = {
            "version": 1,
            "id": raw.get("id") if isinstance(raw.get("id"), str) else uuid.uuid4().hex,
            "objective": objective,
            "task_id": task_id,
            "status": status,
            "created": _clean(raw.get("created"), 64) or _now(),
            "updated": _clean(raw.get("updated"), 64) or _now(),
            "summary": _clean(raw.get("summary"), MAX_SUMMARY),
            "records": records,
            "previous": previous,
        }
        # A process that died mid-task must not look active forever.
        if data["status"] == "active":
            data["status"] = "interrupted"
        return data

    def _archive(self, status: str) -> None:
        self.data["previous"] = {
            "objective": self.data.get("objective", ""),
            "status": status,
            "summary": self.data.get("summary", ""),
            "records": self.data.get("records", [])[-MAX_PREVIOUS_RECORDS:],
        }

    def begin(self, objective: str, task_id: str) -> str:
        """Start (or continue) the journal for `objective`.

        A different objective archives the previous records and starts empty:
        old tool output is not evidence for a new task. Returns "same",
        "resumed" or "new".
        """
        with self._lock:
            if not isinstance(objective, str) or not objective.strip() or len(objective) > MAX_OBJECTIVE:
                raise ValueError("objetivo inválido")
            if not isinstance(task_id, str) or not task_id.strip():
                raise ValueError("tarea inválida")
            objective = objective.strip()
            old = self.data.get("objective", "")
            if old != objective and (old or self.data.get("records")):
                self._archive(self.data.get("status", "idle"))
                self.data.update(
                    id=uuid.uuid4().hex,
                    objective=objective,
                    task_id=task_id,
                    status="active",
                    created=_now(),
                    summary="",
                    records=[],
                )
                self.save()
                return "new"
            same = old == objective and bool(self.data.get("records"))
            self.data.update(
                objective=objective,
                task_id=task_id,
                status="active",
                summary="",
            )
            if not self.data.get("id"):
                self.data["id"] = uuid.uuid4().hex
            self.save()
            return "resumed" if same else "new"

    def record(
        self,
        kind: str,
        action: str,
        outcome: str,
        detail: str = "",
        *,
        evidence: bool = False,
        phase: str = "executed",
    ) -> None:
        with self._lock:
            if self.data.get("status") != "active":
                return
            records = self.data.setdefault("records", [])
            records.append(
                {
                    "at": _now(),
                    "kind": _clean(kind, 40),
                    "action": _clean(action, MAX_ACTION),
                    "outcome": _clean(outcome, 40),
                    "detail": _clean(detail, MAX_DETAIL),
                    "evidence": bool(evidence),
                    "phase": phase if isinstance(phase, str) and phase in PHASES else "executed",
                }
            )
            self.data["records"] = records[-MAX_RECORDS:]
            self.save()

    def finish(self, status: str, summary: str = "") -> None:
        if status not in STATUSES - {"idle", "active"}:
            status = "failed"
        with self._lock:
            self.data["status"] = status
            self.data["summary"] = _clean(summary, MAX_SUMMARY)
            self.data["updated"] = _now()
            self.save()

    def interrupted(self) -> bool:
        with self._lock:
            return self.data.get("status") == "interrupted"

    def task_id_for(self, objective: str) -> str:
        """The previous run's task scope when this objective was interrupted.

        Reusing it lets the restarted agent see the interrupted jobs of that
        objective; a new id would hide them from `jobs.render(task_id=...)`.
        """
        if not isinstance(objective, str):
            return ""
        with self._lock:
            if self.data.get("objective", "").strip() == objective.strip() and self.data.get("status") in (
                "active",
                "interrupted",
            ):
                return str(self.data.get("task_id") or "")
            return ""

    def evidence(self, limit: int = 12) -> str:
        with self._lock:
            rows = [row for row in self.data.get("records", []) if row.get("evidence")]
            rows = rows[-max(1, min(int(limit), 40)) :]
            return (
                "\n".join(f"- {row['action']} -> {row['outcome']}: {row['detail']}" for row in rows)
                or "(sin evidencia registrada)"
            )

    def render(self, limit: int = 20) -> str:
        with self._lock:
            records = self.data.get("records", [])[-max(1, min(int(limit), 60)) :]
            head = f"OBJETIVO: {self.data.get('objective') or '(sin objetivo)'}\nESTADO: {self.data.get('status')}"
            if self.data.get("summary"):
                head += f"\nRESUMEN: {self.data['summary']}"
            if not records:
                return head + "\nACTIVIDAD: (vacía)"
            lines = [head, "ACTIVIDAD:"]
            for row in records:
                mark = " [PRUEBA]" if row.get("evidence") else ""
                phase = row.get("phase", "executed")
                lines.append(f"[{phase}/{row.get('outcome')}] {row.get('action')}{mark}: {row.get('detail')}")
            return "\n".join(lines)

    def save(self) -> None:
        with self._lock:
            self.data["updated"] = _now()
            if self.path:
                atomic_write_json(self.path, self.data)

    def snapshot(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self.data, ensure_ascii=False))
