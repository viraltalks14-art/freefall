"""Persistent, autonomous objective jobs."""

from __future__ import annotations

import asyncio
import inspect
import json
import math
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .recovery import classify_failure
from .redact import redact
from .storage import atomic_write_json, file_lock
from .typed_text import scrub

PLANNED = "planned"
RUNNING = "running"
EXECUTED = "executed"
VERIFIED = "verified"
COMPLETED = "completed"
FAILED = "failed"
INTERRUPTED = "interrupted"
CANCELLED = "cancelled"
STATES = {PLANNED, RUNNING, EXECUTED, VERIFIED, COMPLETED, FAILED, INTERRUPTED, CANCELLED}
ACTIVE = {PLANNED, RUNNING, VERIFIED}
RETRYABLE = {EXECUTED, FAILED, INTERRUPTED}
MAX_JOBS = 8
MAX_OBJECTIVE = 1000
MAX_NAME = 80
MAX_ATTEMPTS = 3
MAX_CHECKPOINTS = 80
MAX_EVENTS = 100
MAX_ATTEMPT_RECORDS = 12
MAX_DETAIL = 1200
MAX_PLAN_STEPS = 40
DEFAULT_WAIT = 30.0


def _now() -> float:
    return time.time()


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and 1 < len(value) <= 40 and all(c.isalnum() or c in "-_" for c in value)


def _clean(value: object, limit: int) -> str:
    return scrub(redact(str(value or ""))).replace("\x00", "")[:limit]


@dataclass
class ObjectiveJob:
    id: str
    objective: str
    name: str = ""
    status: str = PLANNED
    created: float = field(default_factory=_now)
    updated: float = field(default_factory=_now)
    started: float | None = None
    ended: float | None = None
    task_id: str = ""
    attempt: int = 1
    max_attempts: int = MAX_ATTEMPTS
    evidence: str = ""
    note: str = ""
    error: str = ""
    cancel_requested: bool = False
    interrupt_requested: bool = False
    checkpoints: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    attempts: list[dict] = field(default_factory=list)
    recovery: list[dict] = field(default_factory=list)
    plan: dict = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return self.status in ACTIVE

    def elapsed(self, now: float | None = None) -> float:
        if self.started is None:
            return 0.0
        end = self.ended if self.ended is not None else (now or _now())
        return max(0.0, end - self.started)

    def summary(self, now: float | None = None) -> str:
        state = {
            PLANNED: "planificado",
            RUNNING: f"en ejecución {int(self.elapsed(now))}s",
            EXECUTED: "ejecutado sin verificar",
            VERIFIED: "verificado",
            COMPLETED: "completado y verificado",
            FAILED: "falló",
            INTERRUPTED: "interrumpido por reinicio",
            CANCELLED: "cancelado",
        }.get(self.status, self.status)
        what = self.name or self.objective
        line = f"{self.id} [{state}] {what[:160]}"
        if self.attempt > 1:
            line += f" (intento {self.attempt}/{self.max_attempts})"
        if self.note:
            line += f" — {self.note[:240]}"
        return line

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "objective": _clean(self.objective, MAX_OBJECTIVE),
            "name": _clean(self.name, MAX_NAME),
            "status": self.status,
            "created": self.created,
            "updated": self.updated,
            "started": self.started,
            "ended": self.ended,
            "task_id": self.task_id,
            "attempt": self.attempt,
            "max_attempts": self.max_attempts,
            "evidence": _clean(self.evidence, 4000),
            "note": _clean(self.note, 1200),
            "error": _clean(self.error, 1200),
            "cancel_requested": bool(self.cancel_requested),
            "interrupt_requested": bool(self.interrupt_requested),
            "checkpoints": self.checkpoints[-MAX_CHECKPOINTS:],
            "events": self.events[-MAX_EVENTS:],
            "attempts": self.attempts[-MAX_ATTEMPT_RECORDS:],
            "recovery": self.recovery[-8:],
            "plan": self.plan,
        }


def plan_snapshot(plan) -> dict:
    """A bounded, restart-safe view of the executor's persistent plan."""
    try:
        data = plan.data
    except (AttributeError, TypeError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("steps"), dict):
        return {}
    steps = []
    for key, step in list(data["steps"].items())[:MAX_PLAN_STEPS]:
        if not isinstance(key, str) or not isinstance(step, dict):
            continue
        status = step.get("status")
        if status not in ("pending", "done", "blocked"):
            status = "pending"
        steps.append(
            {
                "id": _clean(key, 40),
                "what": _clean(step.get("what"), 300),
                "status": status,
                "deps": [_clean(dep, 40) for dep in (step.get("deps") or []) if isinstance(dep, str)][:12],
                "evidence": _clean(step.get("evidence"), 500),
                "error": _clean(step.get("error"), 500),
                "fails": step.get("fails") if isinstance(step.get("fails"), int) else 0,
                "recoveries": step.get("recoveries") if isinstance(step.get("recoveries"), int) else 0,
            }
        )
    done = {step["id"] for step in steps if step["status"] == "done"}
    ready = [step["id"] for step in steps if step["status"] == "pending" and all(dep in done for dep in step["deps"])]
    return {
        "request": _clean(data.get("request"), MAX_OBJECTIVE),
        "goal": _clean(data.get("goal"), MAX_OBJECTIVE),
        "criteria": [_clean(item, 240) for item in (data.get("criteria") or [])[:12] if isinstance(item, str)],
        "current": ready[0] if ready else "",
        "ready": ready[:12],
        "pending": [step["id"] for step in steps if step["status"] != "done"][:MAX_PLAN_STEPS],
        "completed": [step["id"] for step in steps if step["status"] == "done"][:MAX_PLAN_STEPS],
        "blocked": [step["id"] for step in steps if step["status"] == "blocked"][:MAX_PLAN_STEPS],
        "steps": steps,
        "updated": _clean(data.get("updated"), 64),
    }


class ObjectiveRunner:
    def __init__(self, path: Path | None, factory, *, active=lambda: True, max_jobs: int = MAX_JOBS, poll: float = 0.1):
        self.path = Path(path) if path else None
        self.factory = factory
        self._active = active
        self.max_jobs = max(1, min(int(max_jobs), 32))
        self._poll = max(0.02, float(poll))
        self._lock = file_lock(self.path) if self.path else threading.RLock()
        self._jobs: dict[str, ObjectiveJob] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._events: dict[str, list[dict]] = {}
        self._executors: dict[str, object] = {}
        self.on_change = None
        self._closing = False
        base = self.path.parent if self.path else Path.home() / ".freefall"
        self.root = base / "objective-jobs"
        self._load()

    # ---- persistence -----------------------------------------------------
    def _quarantine(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            os.replace(self.path, self.path.with_name(f"{self.path.name}.corrupt-{time.time_ns()}"))
        except OSError:
            pass

    def _load(self) -> None:
        if not self.path:
            return
        with self._lock:
            try:
                raw = json.loads(self.path.read_text("utf-8"))
            except FileNotFoundError:
                return
            except (OSError, ValueError, UnicodeError):
                self._quarantine()
                return
            jobs = raw.get("jobs") if isinstance(raw, dict) else None
            if not isinstance(jobs, list):
                self._quarantine()
                return
            changed = False
            for item in jobs[-self.max_jobs :]:
                job = self._from_json(item)
                if job is None:
                    continue
                if job.status in (PLANNED, RUNNING):
                    job.status = INTERRUPTED
                    job.ended = _now()
                    job.note = "Freefall se reinició: el trabajo quedó interrumpido; revisa la evidencia y reanúdalo"
                    self._event(job, "interrupted", f"Trabajo {job.id} interrumpido por reinicio")
                    changed = True
                elif job.status == VERIFIED:
                    if job.evidence:
                        job.status = COMPLETED
                        job.ended = job.ended or _now()
                        self._event(
                            job,
                            "recovered_completed",
                            f"Trabajo {job.id} completado desde evidencia verificada",
                        )
                    else:
                        job.status = INTERRUPTED
                        job.ended = job.ended or _now()
                        job.note = "Freefall se reinició antes de guardar la evidencia; reanuda el trabajo"
                        self._event(job, "interrupted", f"Trabajo {job.id} interrumpido sin evidencia")
                    changed = True
                self._jobs[job.id] = job
            if changed:
                self._save_locked()

    def _from_json(self, item: object) -> ObjectiveJob | None:
        if not isinstance(item, dict) or not _valid_id(item.get("id")):
            return None
        objective, status = item.get("objective"), item.get("status")
        if not isinstance(objective, str) or not objective.strip() or len(objective) > MAX_OBJECTIVE:
            return None
        if status not in STATES:
            return None

        def number(value, default: float) -> float:
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
                return float(value)
            return default

        def optional_number(value) -> float | None:
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
                return float(value)
            return None

        created = number(item.get("created"), _now())
        updated = number(item.get("updated"), created)
        attempt, max_attempts = item.get("attempt", 1), item.get("max_attempts", MAX_ATTEMPTS)
        if isinstance(attempt, bool) or not isinstance(attempt, int):
            attempt = 1
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int):
            max_attempts = MAX_ATTEMPTS
        job = ObjectiveJob(
            id=item["id"],
            objective=_clean(objective, MAX_OBJECTIVE),
            name=_clean(item.get("name"), MAX_NAME),
            status=status,
            created=created,
            updated=updated,
            started=optional_number(item.get("started")),
            ended=optional_number(item.get("ended")),
            task_id=str(item.get("task_id"))[:40] if _valid_id(item.get("task_id")) else "",
            attempt=max(1, min(attempt, MAX_ATTEMPTS)),
            max_attempts=max(1, min(max_attempts, MAX_ATTEMPTS)),
            evidence=_clean(item.get("evidence"), 4000),
            note=_clean(item.get("note"), 1200),
            error=_clean(item.get("error"), 1200),
            cancel_requested=bool(item.get("cancel_requested")),
            interrupt_requested=bool(item.get("interrupt_requested")),
        )
        for entry in (item.get("checkpoints") or [])[-MAX_CHECKPOINTS:]:
            if isinstance(entry, dict):
                job.checkpoints.append(
                    {
                        "at": number(entry.get("at"), 0.0),
                        "attempt": entry.get("attempt") if isinstance(entry.get("attempt"), int) else 1,
                        "kind": _clean(entry.get("kind"), 40),
                        "action": _clean(entry.get("action"), 300),
                        "outcome": _clean(entry.get("outcome"), 40),
                        "phase": _clean(entry.get("phase"), 20),
                        "detail": _clean(entry.get("detail"), MAX_DETAIL),
                    }
                )
        for entry in (item.get("events") or [])[-MAX_EVENTS:]:
            if isinstance(entry, dict):
                job.events.append(
                    {
                        "at": number(entry.get("at"), 0.0),
                        "kind": _clean(entry.get("kind"), 40),
                        "text": _clean(entry.get("text"), 600),
                    }
                )
        for entry in (item.get("attempts") or [])[-MAX_ATTEMPT_RECORDS:]:
            if isinstance(entry, dict):
                job.attempts.append(
                    {
                        "attempt": entry.get("attempt") if isinstance(entry.get("attempt"), int) else 1,
                        "started": number(entry.get("started"), 0.0),
                        "ended": optional_number(entry.get("ended")),
                        "status": _clean(entry.get("status"), 40),
                        "text": _clean(entry.get("text"), 1200),
                    }
                )
        for entry in (item.get("recovery") or [])[-8:]:
            if isinstance(entry, dict):
                job.recovery.append(
                    {
                        "at": number(entry.get("at"), 0.0),
                        "attempt": entry.get("attempt") if isinstance(entry.get("attempt"), int) else 1,
                        "error": _clean(entry.get("error"), 1200),
                    }
                )
        job.plan = self._plan_from_json(item.get("plan"))
        return job

    @staticmethod
    def _plan_from_json(raw: object) -> dict:
        if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list):
            return {}
        steps = []
        for entry in raw["steps"][:MAX_PLAN_STEPS]:
            if not isinstance(entry, dict):
                continue
            status = entry.get("status")
            if status not in ("pending", "done", "blocked"):
                status = "pending"
            steps.append(
                {
                    "id": _clean(entry.get("id"), 40),
                    "what": _clean(entry.get("what"), 300),
                    "status": status,
                    "deps": [_clean(dep, 40) for dep in (entry.get("deps") or []) if isinstance(dep, str)][:12],
                    "evidence": _clean(entry.get("evidence"), 500),
                    "error": _clean(entry.get("error"), 500),
                    "fails": entry.get("fails") if isinstance(entry.get("fails"), int) else 0,
                    "recoveries": entry.get("recoveries") if isinstance(entry.get("recoveries"), int) else 0,
                }
            )
        done = {step["id"] for step in steps if step["status"] == "done"}
        ready = [
            step["id"] for step in steps if step["status"] == "pending" and all(dep in done for dep in step["deps"])
        ]
        return {
            "request": _clean(raw.get("request"), MAX_OBJECTIVE),
            "goal": _clean(raw.get("goal"), MAX_OBJECTIVE),
            "criteria": [_clean(item, 240) for item in (raw.get("criteria") or [])[:12] if isinstance(item, str)],
            "current": _clean(raw.get("current"), 40) or (ready[0] if ready else ""),
            "ready": [x for x in (raw.get("ready") or ready)[:12] if isinstance(x, str)],
            "pending": [x for x in (raw.get("pending") or [])[:MAX_PLAN_STEPS] if isinstance(x, str)],
            "completed": [x for x in (raw.get("completed") or [])[:MAX_PLAN_STEPS] if isinstance(x, str)],
            "blocked": [x for x in (raw.get("blocked") or [])[:MAX_PLAN_STEPS] if isinstance(x, str)],
            "steps": steps,
            "updated": _clean(raw.get("updated"), 64),
        }

    def _save_locked(self) -> None:
        if self.path:
            self._prune_locked()
            jobs = [job.to_json() for job in self._ordered()[-self.max_jobs :]]
            try:
                atomic_write_json(self.path, {"version": 2, "jobs": jobs})
            except (OSError, ValueError):
                pass
        callback = self.on_change
        if callback is not None:
            try:
                callback()
            except Exception:
                pass  # a UI notification must never break a job

    def _refresh_plan(self, job: ObjectiveJob) -> bool:
        executor = self._executors.get(job.id)
        if executor is None:
            return False
        try:
            fresh = plan_snapshot(getattr(executor, "steps", None))
        except Exception:
            # A broken executor must not leave the job RUNNING forever or
            # break a progress callback: the plan is optional state.
            return False
        if fresh:
            job.plan = fresh
            return True
        return False

    def _ordered(self) -> list[ObjectiveJob]:
        return sorted(self._jobs.values(), key=lambda job: job.created)

    def _prune_locked(self) -> None:
        finished = [job for job in self._ordered() if job.status in (COMPLETED, FAILED, CANCELLED)]
        for job in finished[: max(0, len(self._jobs) - self.max_jobs)]:
            self._jobs.pop(job.id, None)

    def _event(self, job: ObjectiveJob, kind: str, text: str) -> None:
        event = {"at": _now(), "kind": kind[:40], "text": _clean(text, 600)}
        job.events.append(event)
        job.events = job.events[-MAX_EVENTS:]
        job.updated = _now()
        key = job.task_id or ""
        queue = self._events.setdefault(key, [])
        queue.append({**event, "id": job.id, "task_id": job.task_id, "status": job.status})
        self._events[key] = queue[-MAX_EVENTS:]

    def _get(self, job_id: str) -> ObjectiveJob:
        if not _valid_id(job_id):
            raise ValueError("identificador de trabajo inválido")
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise ValueError(f"no existe el trabajo {job_id}")
            return job

    def job_dir(self, job_id: str) -> Path:
        self._get(job_id)
        path = self.root / job_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ---- lifecycle -------------------------------------------------------
    async def start(
        self, objective: str, name: str = "", max_attempts: int = MAX_ATTEMPTS, *, task_id: str = ""
    ) -> ObjectiveJob:
        if not callable(self.factory):
            raise ValueError("no hay un ejecutor de objetivos configurado")
        if not isinstance(objective, str) or not objective.strip() or len(objective) > MAX_OBJECTIVE:
            raise ValueError("objetivo vacío, inválido o demasiado largo")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or not 1 <= max_attempts <= MAX_ATTEMPTS:
            raise ValueError(f"max_attempts debe estar entre 1 y {MAX_ATTEMPTS}")
        with self._lock:
            if self._closing:
                raise ValueError("el gestor de trabajos se está cerrando")
            if len([job for job in self._jobs.values() if job.active]) >= self.max_jobs:
                raise ValueError(f"demasiados trabajos activos ({self.max_jobs})")
            job = ObjectiveJob(
                id="o" + uuid.uuid4().hex[:8],
                objective=objective.strip(),
                name=_clean(name, MAX_NAME),
                task_id=task_id if _valid_id(task_id) else "task-" + uuid.uuid4().hex[:12],
                max_attempts=max_attempts,
            )
            self._jobs[job.id] = job
            self._event(job, "planned", f"Objetivo {job.id} planificado: {(name or objective)[:120]}")
            self._save_locked()
        self._spawn(job)
        return job

    def _spawn(self, job: ObjectiveJob) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError as exc:
            raise RuntimeError("un trabajo autónomo necesita un bucle asyncio activo") from exc
        with self._lock:
            task = self._tasks.get(job.id)
            if task is not None and not task.done():
                raise ValueError(f"el trabajo {job.id} ya está en ejecución")
            job.status = RUNNING
            job.started = _now()
            job.ended = None
            job.cancel_requested = False
            job.interrupt_requested = False
            job.note = ""
            job.error = ""
            self._event(job, "started", f"Trabajo {job.id} en ejecución (intento {job.attempt}/{job.max_attempts})")
            self._save_locked()
        task = loop.create_task(self._run(job), name=f"freefall-objective-{job.id}")
        self._tasks[job.id] = task
        task.add_done_callback(lambda _t, jid=job.id: self._tasks.pop(jid, None))

    def _call_executor(self, executor, job: ObjectiveJob):
        run = getattr(executor, "run", None)
        if not callable(run):
            raise TypeError("el ejecutor no tiene run()")
        try:
            params = inspect.signature(run).parameters
        except (TypeError, ValueError):
            params = {}
        kwargs = {}
        if "task_id" in params:
            kwargs["task_id"] = job.task_id
        if "retry" in params:
            kwargs["retry"] = job.attempt > 1
        return run(job.objective, **kwargs)

    async def _run(self, job: ObjectiveJob) -> None:
        began = _now()
        executor = None
        result: object = ("Error", "el ejecutor no devolvió un resultado")
        try:
            executor = self.factory(job)
            if executor is None:
                raise ValueError("no se pudo crear el ejecutor del objetivo")
            self._executors[job.id] = executor
            if hasattr(executor, "on_progress"):
                executor.on_progress = lambda event: self._checkpoint(job, event)
            self._refresh_plan(job)
            result = self._call_executor(executor, job)
            if inspect.isawaitable(result):
                result = await result
        except asyncio.CancelledError:
            with self._lock:
                if job.interrupt_requested:
                    job.status = INTERRUPTED
                    job.note = "Freefall se cerró durante el trabajo; el estado quedó guardado para reanudarlo"
                    self._event(job, "interrupted", f"Trabajo {job.id} interrumpido al cerrar Freefall")
                else:
                    job.status = CANCELLED
                    job.note = "cancelado por el usuario"
                    self._event(job, "cancelled", f"Trabajo {job.id} cancelado")
                job.ended = _now()
                self._record_attempt(job, began, job.status, job.note)
                self._save_locked()
            self._executors.pop(job.id, None)
            if executor is not None:
                jobs = getattr(executor, "jobs", None)
                if jobs is not None:
                    try:
                        jobs.stop_all("el objetivo fue cancelado")
                    except Exception:
                        pass
            return
        except Exception as exc:
            self._executors.pop(job.id, None)
            result = ("Error", f"{type(exc).__name__}: {str(exc)[:300]}")
        self._refresh_plan(job)
        self._executors.pop(job.id, None)
        status, text = self._normalise_result(result)
        if status == COMPLETED and not text.strip():
            status, text = EXECUTED, "el ejecutor no aportó evidencia verificable"
        with self._lock:
            job.ended = _now()
            if job.cancel_requested:
                status, text = CANCELLED, "cancelado por el usuario"
            if status == COMPLETED:
                job.evidence = _clean(text, 4000)
                job.status = VERIFIED
                job.note = "resultado verificado"
                self._event(job, "verified", f"Trabajo {job.id} verificado: {job.evidence[:300]}")
                self._save_locked()
                job.status = COMPLETED
                job.note = "completado y verificado"
                self._event(job, "completed", f"Trabajo {job.id} completado con evidencia")
            elif status == CANCELLED:
                job.status = CANCELLED
                job.note = text or "cancelado"
                job.error = ""
                self._event(job, "cancelled", f"Trabajo {job.id}: {job.note[:300]}")
            elif status == FAILED:
                job.status = FAILED
                job.error = _clean(text, 1200) or "el objetivo falló"
                job.note = job.error[:300]
                self._event(job, "failed", f"Trabajo {job.id}: {job.note}")
            else:
                job.status = EXECUTED
                job.note = f"sin verificación: {text}" if text else "terminó sin verificación"
                self._event(job, "executed_unverified", f"Trabajo {job.id} {job.note[:300]}")
            self._record_attempt(job, began, job.status, text)
            self._save_locked()

    @staticmethod
    def _normalise_result(result: object) -> tuple[str, str]:
        if isinstance(result, (tuple, list)) and result:
            status = str(result[0] or "")
            text = str(result[1] if len(result) > 1 else "")
        else:
            status, text = str(result or ""), ""
        if status == "Completado y verificado":
            if not text.strip():
                return EXECUTED, "el ejecutor no aportó evidencia; no se marca como completado"
            return COMPLETED, text
        if status in ("Detenido", "Detenido por seguridad"):
            return CANCELLED, text
        if status == "Error":
            return FAILED, text
        return EXECUTED, text or status

    def _record_attempt(self, job: ObjectiveJob, began: float, status: str, text: str) -> None:
        job.attempts.append(
            {
                "attempt": job.attempt,
                "started": began,
                "ended": _now(),
                "status": status,
                "text": _clean(text, 1200),
            }
        )
        job.attempts = job.attempts[-MAX_ATTEMPT_RECORDS:]

    def _checkpoint(self, job: ObjectiveJob, event: object) -> None:
        if not isinstance(event, dict):
            return
        with self._lock:
            if job.status != RUNNING:
                return
            entry = {
                "at": _now(),
                "attempt": job.attempt,
                "kind": _clean(event.get("kind") or "tool", 40),
                "action": _clean(event.get("action"), 300),
                "outcome": _clean(event.get("outcome"), 40),
                "phase": _clean(event.get("phase"), 20),
                "detail": _clean(event.get("detail"), MAX_DETAIL),
            }
            job.checkpoints.append(entry)
            job.checkpoints = job.checkpoints[-MAX_CHECKPOINTS:]
            job.updated = _now()
            self._refresh_plan(job)
            if entry["phase"] in ("verified", "failed", "blocked") or entry["outcome"] in (
                "BLOQUEADO",
                "ERROR TÉCNICO",
                "FALLO",
            ):
                self._event(
                    job,
                    "checkpoint",
                    f"{entry['action']}: {entry['detail'] or entry['outcome']}",
                )
            self._save_locked()

    # ---- observation -----------------------------------------------------
    def active(self, job: ObjectiveJob) -> bool:
        if self._closing or job.cancel_requested or job.interrupt_requested or job.status not in ACTIVE:
            return False
        try:
            return bool(self._active())
        except Exception:
            return False

    def running(self, task_id: str | None = None) -> list[ObjectiveJob]:
        with self._lock:
            jobs = self._ordered()
            if task_id:
                jobs = [job for job in jobs if job.task_id in ("", task_id)]
            return [job for job in jobs if job.active]

    def get(self, job_id: str) -> ObjectiveJob:
        return self._get(job_id)

    def recover(self) -> list[ObjectiveJob]:
        """Interrupted jobs whose persisted checkpoints can be resumed."""
        with self._lock:
            return [job for job in self._ordered() if job.status == INTERRUPTED]

    async def resume(self, job_id: str) -> ObjectiveJob:
        """Explicitly resume a recovered job; never bypasses a retry bound."""
        return await self.retry(job_id)

    async def resume_interrupted(self) -> list[ObjectiveJob]:
        """Restore interrupted work after a restart, within the retry bound."""
        resumed = []
        for job in self.recover():
            if job.attempt >= job.max_attempts:
                continue
            try:
                resumed.append(await self.resume(job.id))
            except (RuntimeError, ValueError):
                continue
        return resumed

    def status(self, job_id: str) -> str:
        job = self._get(job_id)
        with self._lock:
            self._refresh_plan(job)
            lines = [
                job.summary(),
                f"objetivo: {job.objective[:1000]}",
                f"estado: {job.status}",
                f"intento: {job.attempt} de {job.max_attempts}",
                f"inicio: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(job.started or job.created))}",
            ]
            if job.evidence:
                lines.append(f"evidencia verificada: {job.evidence[:1200]}")
            plan = job.plan or {}
            if plan:
                lines.append(
                    f"plan: {len(plan.get('completed') or [])} completados, "
                    f"{len(plan.get('pending') or [])} pendientes"
                    + (f"; paso actual: {plan.get('current')}" if plan.get("current") else "")
                )
            if job.error:
                lines.append(f"error: {job.error}")
            if job.recovery:
                lines.append("historial de recuperación:")
                for entry in job.recovery[-3:]:
                    lines.append(f"- intento {entry.get('attempt')}: {entry.get('error', '')[:240]}")
            if job.note and job.note not in (job.error, "completado y verificado"):
                lines.append(f"nota: {job.note}")
            if job.checkpoints:
                lines.append("últimos puntos de control:")
                for entry in job.checkpoints[-8:]:
                    lines.append(
                        f"- [i{entry.get('attempt', 1)} {entry['phase'] or 'executed'}/{entry['outcome']}] "
                        f"{entry['action']}: {entry['detail'][:240]}"
                    )
            return "\n".join(lines)

    def output(self, job_id: str, offset: int | None = None) -> str:
        job = self._get(job_id)
        with self._lock:
            rows = [
                f"[{time.strftime('%H:%M:%S', time.localtime(entry['at']))}] "
                f"[i{entry.get('attempt', 1)} {entry['phase'] or 'executed'}/{entry['outcome']}] "
                f"{entry['action']}: {entry['detail']}"
                for entry in job.checkpoints
            ]
            if job.evidence:
                rows.append(f"[verified] {job.evidence}")
            text = "\n".join(rows) or "(sin actividad registrada)"
            if offset is None:
                start = max(0, len(text) - 6000)
                head = f"{job.id} [{job.status}] historial reciente (total {len(text)}):\n"
            else:
                start = max(0, min(int(offset), len(text)))
                head = f"{job.id} [{job.status}] historial desde {start}:\n"
            chunk = text[start : start + 6000]
            more = len(text) - start - len(chunk)
            return head + chunk + (f"\n[quedan {more} caracteres; usa offset={start + len(chunk)}]" if more > 0 else "")

    async def wait(self, job_id: str, seconds: float = DEFAULT_WAIT) -> str:
        job = self._get(job_id)
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 1 <= seconds <= 60:
            raise ValueError("seconds debe estar entre 1 y 60")
        end = time.monotonic() + float(seconds)
        while job.active and time.monotonic() < end:
            await asyncio.sleep(min(self._poll * 2, 0.2))
        return self.status(job_id)

    async def cancel(self, job_id: str, seconds: float = 5.0) -> str:
        job = self._get(job_id)
        with self._lock:
            if job.status == PLANNED:
                job.status = CANCELLED
                job.ended = _now()
                job.note = "cancelado antes de empezar"
                self._event(job, "cancelled", f"Trabajo {job.id} cancelado antes de empezar")
                self._save_locked()
                return f"{job.id} cancelado"
            if not job.active:
                return f"{job.id} ya no está en ejecución ({job.status})"
            job.cancel_requested = True
            job.note = "cancelación solicitada"
            self._event(job, "cancel_requested", f"Cancelación solicitada para {job.id}")
            self._save_locked()
        task = self._tasks.get(job.id)
        if task is not None and not task.done():
            task.cancel()
            try:
                async with asyncio.timeout(max(0.5, min(float(seconds), 30.0))):
                    await asyncio.shield(task)
            except TimeoutError:
                pass
        if job.status in ACTIVE:
            return f"{job.id}: cancelación solicitada; el ejecutor aún no confirmó su salida"
        return f"{job.id} cancelado ({job.status})"

    async def retry(self, job_id: str) -> ObjectiveJob:
        job = self._get(job_id)
        with self._lock:
            if self._closing:
                raise ValueError("el gestor de trabajos se está cerrando")
            if job.status not in RETRYABLE:
                raise ValueError(f"el trabajo {job.id} no se puede reanudar ({job.status})")
            if job.attempt >= job.max_attempts:
                raise ValueError(f"el trabajo {job.id} ya alcanzó {job.max_attempts} intentos")
            previous = job.error
            if not previous and job.attempts:
                previous = str(job.attempts[-1].get("text") or "")
            if previous:
                job.recovery.append({"at": _now(), "attempt": job.attempt, "error": _clean(previous, 1200)})
                job.recovery = job.recovery[-8:]
            job.attempt += 1
            job.status = PLANNED
            job.ended = None
            job.evidence = ""
            job.note = ""
            job.error = ""
            self._event(job, "retry", f"Trabajo {job.id} reanudado (intento {job.attempt}/{job.max_attempts})")
            self._save_locked()
        self._spawn(job)
        return job

    async def shutdown(self, reason: str = "Freefall se cerró") -> list[str]:
        with self._lock:
            self._closing = True
            ids = [job.id for job in self._jobs.values() if job.active]
            for job in self._jobs.values():
                if job.active:
                    job.interrupt_requested = True
                    job.note = reason
                    self._event(job, "closing", f"{reason}: {job.id}")
            self._save_locked()
        tasks = [self._tasks[job_id] for job_id in ids if job_id in self._tasks and not self._tasks[job_id].done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        with self._lock:
            for job in self._jobs.values():
                if job.active:
                    job.status = INTERRUPTED
                    job.ended = _now()
                    job.note = reason
            self._save_locked()
            return ids

    # ---- presentation ----------------------------------------------------
    def _visible(self, jobs: list[ObjectiveJob], task_id: str | None) -> list[ObjectiveJob]:
        if not task_id:
            return jobs
        return [job for job in jobs if job.task_id in ("", task_id) or job.active or job.status == INTERRUPTED]

    def list(self, task_id: str | None = None) -> str:
        with self._lock:
            jobs = self._visible(self._ordered(), task_id)
            if not jobs:
                return "(sin trabajos autónomos)"
            return "\n".join(job.summary() for job in jobs)

    def render(self, limit: int = 5, task_id: str | None = None) -> str:
        with self._lock:
            jobs = self._visible(self._ordered(), task_id)
            if not jobs:
                return "(sin trabajos autónomos en este objetivo)"
            active = [job for job in jobs if job.active]
            finished = [job for job in jobs if not job.active][-limit:]
            return "TRABAJOS AUTÓNOMOS:\n" + "\n".join(job.summary() for job in active + finished)

    def evidence(self, task_id: str | None = None) -> str:
        with self._lock:
            jobs = self._visible(self._ordered(), task_id)
            if not jobs:
                return "(sin trabajos autónomos en este objetivo)"
            lines = []
            for job in jobs:
                lines.append(job.summary())
                if job.evidence:
                    lines.append(f"  evidencia verificada de {job.id}: {job.evidence[:1200]}")
                elif job.checkpoints:
                    for entry in job.checkpoints[-3:]:
                        lines.append(
                            f"  {job.id} [i{entry.get('attempt', 1)} {entry['phase'] or 'executed'}/{entry['outcome']}] "
                            f"{entry['action']}: {entry['detail'][:300]}"
                        )
            return "\n".join(lines)[:12_000]

    def snapshot(self, task_id: str | None = None) -> list[dict]:
        """Structured job state for the desktop UI."""
        with self._lock:
            jobs = self._visible(self._ordered(), task_id)
            for job in jobs:
                self._refresh_plan(job)
            return [self._ui(job) for job in jobs]

    @staticmethod
    def _ui(job: ObjectiveJob) -> dict:
        plan = job.plan or {}
        total = len(plan.get("steps") or [])
        completed = len(plan.get("completed") or [])
        return {
            "id": job.id,
            "objective": job.objective[:500],
            "name": job.name[:120],
            "status": job.status,
            "active": job.active,
            "resumable": job.status in RETRYABLE,
            "attempt": job.attempt,
            "max_attempts": job.max_attempts,
            "created": job.created,
            "updated": job.updated,
            "progress": f"{completed}/{total}" if total else "",
            "current": plan.get("current", ""),
            "pending": plan.get("pending", [])[:12],
            "completed": plan.get("completed", [])[:12],
            "blocked": plan.get("blocked", [])[:12],
            "plan": plan,
            "evidence": job.evidence[:1200],
            "note": job.note[:400],
            "error": job.error[:800],
            "recovery": job.recovery[-3:],
            "checkpoints": job.checkpoints[-8:],
        }

    def failed_actions(self, job: ObjectiveJob) -> list[str]:
        """Actions that failed before and must not be repeated unchanged."""
        with self._lock:
            banned = []
            for entry in job.checkpoints:
                if entry.get("phase") not in ("failed", "blocked"):
                    continue
                detail = entry.get("detail") or ""
                if classify_failure(detail) == "transient":
                    continue
                action = entry.get("action") or ""
                if action and action not in banned:
                    banned.append(action)
            return banned[-20:]

    def recovery_context(self, job: ObjectiveJob) -> str:
        """What failed before, so a resumed executor must choose a different method."""
        with self._lock:
            parts = []
            if job.error:
                parts.append(f"error actual: {job.error}")
            for entry in job.attempts[-2:]:
                if entry.get("status") in (FAILED, INTERRUPTED) or entry.get("text"):
                    parts.append(f"intento {entry.get('attempt')} ({entry.get('status')}): {entry.get('text')}")
            for entry in job.recovery[-3:]:
                parts.append(f"intento {entry.get('attempt')}: {entry.get('error')}")
            for entry in job.checkpoints:
                if entry.get("phase") in ("failed", "blocked") or entry.get("outcome") in (
                    "FALLO",
                    "BLOQUEADO",
                    "ERROR TÉCNICO",
                ):
                    parts.append(f"{entry.get('action')}: {entry.get('detail')}")
            for step in (job.plan or {}).get("steps", []):
                if step.get("status") == "blocked" or step.get("error"):
                    parts.append(
                        f"paso {step.get('id')} ({step.get('status')}): {step.get('error') or step.get('evidence')}"
                    )
            return "\n".join(dict.fromkeys(part for part in parts if part))[:4000]

    def resumable(self) -> list[ObjectiveJob]:
        with self._lock:
            return [job for job in self._ordered() if job.status in RETRYABLE]

    def poll_events(self, task_id: str | None = None) -> list[dict]:
        """Consume only this task's events; another task keeps its own queue."""
        with self._lock:
            if not task_id:
                events = [item for queue in self._events.values() for item in queue]
                self._events.clear()
                return sorted(events, key=lambda item: item.get("at", 0.0))
            mine = self._events.pop(task_id, [])
            mine.extend(self._events.pop("", []))
            return mine
