"""Background command jobs for the desktop agent.

A single `run` call blocks the planning loop until the command ends. Real
objectives (a build, an install, a long copy, a scan) need the agent to keep
observing and planning while the command runs, to read its progress, and to
stop it when it is no longer needed. A job is that long-running command:

- started without blocking the agent (`start`);
- observed while it runs (`status`, `output`, `wait`, `render`);
- stopped on demand, on a stop request, on its deadline or on output overflow
  (`cancel`, `stop_all`, the watcher);
- recorded on disk so a restarted agent still sees what happened
  (`jobs.json`). A process cannot be reattached after a restart, so a job
  that was running becomes `interrupted`: its partial output is kept and the
  agent is told to verify the real state before repeating it.

The executor, folder rules, container isolation and shell policy are the
same ones `run` uses: a job never widens what the agent may execute.
"""

from __future__ import annotations

import codecs
import json
import math
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .risk import private
from .storage import atomic_write_json, file_lock

RUNNING = "running"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"
TIMEOUT = "timeout"
STOPPED = "stopped"
INTERRUPTED = "interrupted"
TERMINAL = {DONE, FAILED, CANCELLED, TIMEOUT, STOPPED, INTERRUPTED}
STATES = {RUNNING, *TERMINAL}

MAX_JOBS = 20
MAX_OUTPUT = 200_000  # characters kept in memory per job
KEEP_HEAD = 20_000
KEEP_TAIL = 180_000
MAX_READ = 6_000
PERSIST_OUTPUT = 8_000
EVIDENCE_OUTPUT = 4_000
EVENT_OUTPUT = 1_200
MAX_SECONDS = 3_600
DEFAULT_SECONDS = 1_800
PROGRESS_EVERY = 30.0
STALL_SECONDS = 300.0
MAX_NAME = 60
MAX_ATTEMPTS = 3
MAX_COMMAND = 16_000
MAX_FOLDER = 1_024


def _mask(text: str) -> str:
    return "\n".join("[línea oculta: posible secreto]" if private(line) else line for line in text.split("\n"))


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and 1 < len(value) <= 40 and all(c.isalnum() or c in "-_" for c in value)


@dataclass
class Job:
    id: str
    command: str
    folder: str
    name: str = ""
    started: float = field(default_factory=time.time)
    ended: float | None = None
    status: str = RUNNING
    exit_code: int | None = None
    note: str = ""
    output_bytes: int = 0
    head: str = ""
    body: str = ""
    truncated: bool = False
    limit: int = DEFAULT_SECONDS
    pid: int | None = None
    deadline: float = 0.0
    killing: bool = False
    task_id: str = ""
    attempt: int = 1
    parent_id: str = ""
    last_output_at: float = 0.0
    events: list[dict] = field(default_factory=list)

    @property
    def output(self) -> str:
        if self.truncated:
            omitted = max(0, self.output_bytes - len(self.head) - len(self.body))
            return f"{self.head}\n[... {omitted} caracteres intermedios omitidos ...]\n{self.body}"
        return self.body

    @property
    def last_line(self) -> str:
        text = self.output
        end = len(text.rstrip())
        if not end:
            return ""
        start = text.rfind("\n", 0, end) + 1
        return text[start:end].strip()

    def elapsed(self, now: float | None = None) -> float:
        end = self.ended if self.ended is not None else (now or time.time())
        return max(0.0, end - self.started)

    def summary(self, now: float | None = None) -> str:
        state = {
            RUNNING: f"en ejecución {int(self.elapsed(now))}s de {self.limit}s",
            DONE: f"terminado, código {self.exit_code}" if self.exit_code is not None else "terminado",
            FAILED: f"falló, código {self.exit_code}" if self.exit_code is not None else "falló",
            CANCELLED: "cancelado",
            TIMEOUT: "tiempo agotado",
            STOPPED: "detenido",
            INTERRUPTED: "interrumpido por reinicio",
        }.get(self.status, self.status)
        what = self.name or self.command
        line = f"{self.id} [{state}] {what[:160]}"
        if self.note:
            line += f" — {self.note}"
        last = self.last_line
        if last:
            line += f" — última línea: {last[:200]}"
        return line

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "command": self.command,
            "folder": self.folder,
            "name": self.name,
            "started": self.started,
            "ended": self.ended,
            "status": self.status,
            "exit_code": self.exit_code,
            "note": self.note,
            "output_bytes": self.output_bytes,
            "output": _mask(self.output[-PERSIST_OUTPUT:]),
            "limit": self.limit,
            "task_id": self.task_id,
            "attempt": self.attempt,
            "parent_id": self.parent_id,
            "last_output_at": self.last_output_at,
            "events": self.events[-50:],
        }


class JobRunner:
    def __init__(self, workspace, path: Path | None = None, *, active=lambda: True, poll: float = 0.05):
        self.workspace = workspace
        self.path = Path(path) if path else None
        self._active = active
        self._poll = max(0.01, float(poll))
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._spawned: dict[str, object] = {}
        self._readers: dict[str, threading.Thread] = {}
        self._events: list[dict] = []
        self._overflow: set[str] = set()
        self._file_lock = file_lock(self.path) if self.path else threading.RLock()
        self._load()

    # ---- state -----------------------------------------------------------
    def _load(self) -> None:
        if not self.path:
            return
        with self._file_lock:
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
            now = time.time()
            changed = False
            for item in jobs[-MAX_JOBS:]:
                job = self._from_json(item, now)
                if job is not None:
                    self._jobs[job.id] = job
                    changed = changed or (isinstance(item, dict) and item.get("status") == RUNNING)
            if changed:
                self._save_locked()  # persist the interrupted state immediately

    def _from_json(self, item: object, now: float) -> Job | None:
        if not isinstance(item, dict) or not _valid_id(item.get("id")):
            return None
        command = item.get("command")
        folder = item.get("folder")
        status = item.get("status")
        started = item.get("started")
        if (
            not isinstance(command, str)
            or not command.strip()
            or len(command) > MAX_COMMAND
            or not isinstance(folder, str)
            or len(folder) > MAX_FOLDER
            or not isinstance(status, str)
            or status not in STATES
            or not isinstance(started, (int, float))
            or isinstance(started, bool)
        ):
            return None

        def number(value, default: int) -> int:
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return value
            return default

        try:
            started_value = float(started)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(started_value) or started_value < 0:
            return None
        exit_code = item.get("exit_code")
        if not isinstance(exit_code, int) or isinstance(exit_code, bool):
            exit_code = None
        job = Job(
            id=item["id"],
            command=_mask(command),
            folder=folder,
            name=_mask(str(item.get("name") or "")[:MAX_NAME]),
            started=started_value,
            status=status,
            exit_code=exit_code,
            note=_mask(str(item.get("note") or "")[:300]),
            output_bytes=number(item.get("output_bytes"), 0),
            limit=min(max(number(item.get("limit"), DEFAULT_SECONDS), 1), MAX_SECONDS),
            task_id=str(item.get("task_id") or "")[:40]
            if isinstance(item.get("task_id"), str) and _valid_id(item.get("task_id"))
            else "",
            attempt=min(max(number(item.get("attempt"), 1), 1), MAX_ATTEMPTS),
            parent_id=str(item.get("parent_id") or "")[:40]
            if isinstance(item.get("parent_id"), str) and _valid_id(item.get("parent_id"))
            else "",
            last_output_at=float(item.get("last_output_at") or 0.0)
            if isinstance(item.get("last_output_at"), (int, float))
            and not isinstance(item.get("last_output_at"), bool)
            and math.isfinite(float(item.get("last_output_at") or 0.0))
            else 0.0,
        )
        output = item.get("output")
        job.body = _mask(output)[-KEEP_TAIL:] if isinstance(output, str) else ""
        events = item.get("events")
        if isinstance(events, list):
            for event in events[-50:]:
                if not isinstance(event, dict):
                    continue
                kind, text = event.get("kind"), event.get("text")
                if isinstance(kind, str) and isinstance(text, str):
                    job.events.append({"kind": kind[:40], "text": _mask(text)[:600], "at": event.get("at", "")})
        if job.last_output_at > now or job.last_output_at < job.started:
            job.last_output_at = 0.0
        job.output_bytes = max(job.output_bytes, len(job.body))
        ended = item.get("ended")
        if isinstance(ended, (int, float)) and not isinstance(ended, bool):
            ended_value = float(ended)
            job.ended = ended_value if math.isfinite(ended_value) else None
        if status == RUNNING:
            # A process cannot be reattached after a restart. Keep its partial
            # output, but never claim it finished or still runs.
            job.status = INTERRUPTED
            job.ended = now
            job.note = (
                "Freefall se reinició: el proceso ya no está supervisado; comprueba el estado real antes de repetirlo"
            )
            self._event("interrupted", job, f"Trabajo {job.id} interrumpido por reinicio; salida parcial conservada")
        return job

    def _quarantine(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            os.replace(self.path, self.path.with_name(f"{self.path.name}.corrupt-{time.time_ns()}"))
        except OSError:
            pass  # never overwrite unreadable evidence

    def _save_locked(self) -> None:
        if not self.path:
            return
        jobs = [job.to_json() for job in self._ordered()[-MAX_JOBS:]]
        try:
            atomic_write_json(self.path, {"version": 1, "jobs": jobs})
        except (OSError, ValueError):
            pass  # a full or locked disk must not kill a running job or its watcher

    def _ordered(self) -> list[Job]:
        return sorted(self._jobs.values(), key=lambda job: job.started)

    def _event(self, kind: str, job: Job, text: str) -> None:
        event = {"kind": kind, "id": job.id, "text": text, "task_id": job.task_id, "status": job.status}
        self._events.append(event)
        self._events = self._events[-50:]
        job.events.append({"kind": kind[:40], "text": _mask(text)[:600], "at": time.time()})
        job.events = job.events[-50:]

    # ---- start -----------------------------------------------------------
    def start(
        self,
        command: str,
        folder: str = ".",
        seconds: float | None = None,
        name: str = "",
        *,
        task_id: str = "",
        attempt: int = 1,
        parent_id: str = "",
    ) -> Job:
        if not isinstance(command, str) or not command.strip() or len(command) > MAX_COMMAND:
            raise ValueError("comando vacío, inválido o demasiado largo")
        if seconds is None:
            seconds = DEFAULT_SECONDS
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 1 <= seconds <= MAX_SECONDS:
            raise ValueError(f"seconds debe estar entre 1 y {MAX_SECONDS}")
        if not isinstance(folder, str) or len(folder) > MAX_FOLDER:
            raise ValueError("carpeta inválida")
        if not isinstance(task_id, str) or (task_id and not _valid_id(task_id)):
            task_id = ""
        if isinstance(attempt, bool) or not isinstance(attempt, int) or not 1 <= attempt <= MAX_ATTEMPTS:
            raise ValueError(f"attempt debe estar entre 1 y {MAX_ATTEMPTS}")
        if not isinstance(parent_id, str) or (parent_id and not _valid_id(parent_id)):
            parent_id = ""
        name = _mask(str(name or "")[:MAX_NAME])
        with self._lock:
            self._prune_locked()
            if len(self._jobs) >= MAX_JOBS:
                raise ValueError(f"demasiados trabajos ({MAX_JOBS}); cancela o espera a que terminen")
        spawned = self.workspace.spawn(command, folder or ".")
        job = Job(
            id="j" + uuid.uuid4().hex[:8],
            command=_mask(command),
            folder=folder or ".",
            name=name,
            limit=int(seconds),
            pid=getattr(spawned.proc, "pid", None),
            deadline=time.monotonic() + float(seconds),
            task_id=task_id,
            attempt=attempt,
            parent_id=parent_id,
        )
        try:
            with self._lock:
                self._jobs[job.id] = job
                self._spawned[job.id] = spawned
                self._event("started", job, f"Trabajo {job.id} iniciado en segundo plano: {(name or command)[:120]}")
                self._save_locked()
        except Exception:
            spawned.terminate()
            spawned.close()
            raise
        reader = threading.Thread(target=self._read, args=(job, spawned), name=f"freefall-job-{job.id}", daemon=True)
        with self._lock:
            self._readers[job.id] = reader
        reader.start()
        threading.Thread(
            target=self._watch, args=(job, spawned), name=f"freefall-job-watch-{job.id}", daemon=True
        ).start()
        return job

    def command_for(self, job_id: str) -> str:
        """The stored command, used to classify a retry before it starts."""
        return self._get(job_id).command

    def get(self, job_id: str) -> Job:
        """One job, including a job recovered from disk."""
        return self._get(job_id)

    def recover(self) -> list[Job]:
        """Jobs that a restart interrupted and whose partial output is kept."""
        with self._lock:
            return [job for job in self._ordered() if job.status == INTERRUPTED]

    def retry(self, job_id: str, seconds: float | None = None) -> Job:
        """Start a fresh attempt of an interrupted, failed or timed-out job.

        A process cannot be reattached, so this is a new supervised process
        with the same command and folder. The new job records its parent and
        attempt number; callers still inspect the result before claiming the
        original objective was achieved.
        """
        job = self._get(job_id)
        if job.status not in (FAILED, TIMEOUT, INTERRUPTED):
            raise ValueError(f"el trabajo {job.id} no se puede reintentar ({job.status})")
        if job.attempt >= MAX_ATTEMPTS:
            raise ValueError(f"el trabajo {job.id} ya alcanzó {MAX_ATTEMPTS} intentos")
        if seconds is None:
            seconds = job.limit
        new = self.start(
            job.command,
            job.folder,
            seconds,
            job.name,
            task_id=job.task_id,
            attempt=job.attempt + 1,
            parent_id=job.id,
        )
        with self._lock:
            self._event("retried", new, f"Trabajo {new.id} reintenta {job.id} (intento {new.attempt})")
            self._save_locked()
        return new

    def _prune_locked(self) -> None:
        finished = [job for job in self._ordered() if job.status in TERMINAL]
        for job in finished[: max(0, len(self._jobs) - MAX_JOBS + 1)]:
            self._jobs.pop(job.id, None)

    # ---- threads ---------------------------------------------------------
    def _read(self, job: Job, spawned) -> None:
        stream = spawned.proc.stdout
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        pending = ""

        def store(text: str) -> None:
            if not text:
                return
            with self._lock:
                if job.truncated:
                    job.body = (job.body + text)[-KEEP_TAIL:]
                else:
                    job.body += text
                    if len(job.body) > MAX_OUTPUT:
                        job.head, job.body = job.body[:KEEP_HEAD], job.body[-KEEP_TAIL:]
                        job.truncated = True
                job.last_output_at = time.time()
                if job.output_bytes > MAX_OUTPUT * 10:
                    self._overflow.add(job.id)

        def consume(text: str) -> None:
            # Mask whole lines, never chunks: a secret split across two reads
            # would otherwise pass the per-line detector.
            nonlocal pending
            pending += text
            lines = pending.split("\n")
            pending = lines.pop()
            if lines:
                store(_mask("\n".join(lines)) + "\n")
            if len(pending) > 1_000_000:  # one endless line must not grow forever
                store(_mask(pending))
                pending = ""

        try:
            while stream is not None:
                chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
                if not chunk:
                    break
                with self._lock:
                    job.output_bytes += len(chunk)
                consume(decoder.decode(chunk))
            consume(decoder.decode(b"", final=True))
            if pending:
                store(_mask(pending))
        except (OSError, ValueError):
            pass
        finally:
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass

    def _is_active(self) -> bool:
        try:
            return bool(self._active())
        except Exception:
            return False

    def _request_stop(self, job: Job, status: str, note: str) -> bool:
        """Ask a job to stop and return whether the process is confirmed gone."""
        with self._lock:
            if job.killing or job.status != RUNNING:
                return True
            spawned = self._spawned.get(job.id)
            if spawned is not None and spawned.proc.poll() is not None:
                return True  # the watcher records the real exit code and status
            job.killing = True
            job.status = status
            job.note = note
            job.ended = time.time()
            self._event(status, job, f"Trabajo {job.id}: {note}")
        try:
            confirmed = spawned.terminate() if spawned is not None else True
        except Exception:
            confirmed = False
        if not confirmed:
            with self._lock:
                job.status = FAILED
                job.note = f"{note}; el proceso no confirmó su salida"
                self._event("stop_unconfirmed", job, f"Trabajo {job.id}: {job.note}")
        return confirmed

    def _watch(self, job: Job, spawned) -> None:
        last_save = last_progress = last_change = time.monotonic()
        last_bytes = job.output_bytes
        stalled = False
        try:
            while spawned.proc.poll() is None:
                now = time.monotonic()
                if job.output_bytes != last_bytes:
                    last_bytes = job.output_bytes
                    last_change = now
                    stalled = False
                if not self._is_active():
                    self._request_stop(job, STOPPED, "detenido: control del escritorio desactivado")
                elif now >= job.deadline:
                    self._request_stop(job, TIMEOUT, f"tiempo agotado ({job.limit}s)")
                elif job.id in self._overflow:
                    self._request_stop(job, FAILED, "salida demasiado grande")
                else:
                    if now - last_save >= 5:
                        with self._lock:
                            self._save_locked()
                        last_save = now
                    if now - last_progress >= PROGRESS_EVERY:
                        with self._lock:
                            line = job.last_line
                            if job.status == RUNNING:
                                text = f"Trabajo {job.id} sigue en ejecución ({int(job.elapsed())}s de {job.limit}s)"
                                self._event("progress", job, text + (f": {line[:160]}" if line else ""))
                        last_progress = now
                    if now - last_change >= STALL_SECONDS and not stalled:
                        stalled = True
                        with self._lock:
                            if job.status == RUNNING:
                                self._event(
                                    "stalled",
                                    job,
                                    f"Trabajo {job.id} sin salida nueva durante {int(now - last_change)}s; "
                                    "comprueba si sigue avanzando o cancélalo",
                                )
                time.sleep(self._poll)
            code = spawned.proc.wait()
            with self._lock:
                reader = self._readers.pop(job.id, None)
            if reader is not None:
                reader.join(timeout=5)
                if reader.is_alive():
                    spawned.terminate()
                    reader.join(timeout=1)
            with self._lock:
                job.exit_code = code
                if job.status == RUNNING:
                    if job.id in self._overflow:
                        job.status, job.note = FAILED, "salida demasiado grande"
                    elif code == 0:
                        job.status, job.note = DONE, ""
                    else:
                        job.status, job.note = FAILED, f"código {code}"
                    job.ended = time.time()
                    tail = job.output[-EVENT_OUTPUT:].strip()
                    text = f"Trabajo {job.id} {job.summary()}"
                    self._event(job.status, job, text + (f"\n{tail}" if tail else ""))
                self._spawned.pop(job.id, None)
                self._overflow.discard(job.id)
                self._save_locked()
        except Exception as e:
            # A supervisor bug must not leave a job marked running forever:
            # the agent would refuse to finish and no one would reap it.
            with self._lock:
                if job.status == RUNNING:
                    job.status, job.note = FAILED, f"fallo del supervisor: {type(e).__name__}"
                    job.ended = time.time()
                    self._event(FAILED, job, f"Trabajo {job.id} {job.note}")
                self._spawned.pop(job.id, None)
                reader = self._readers.pop(job.id, None)
                self._save_locked()
            if reader is not None:
                reader.join(timeout=1)
            try:
                spawned.terminate()
            except Exception:
                pass
        finally:
            spawned.close()

    # ---- observation -----------------------------------------------------
    def _get(self, job_id: str) -> Job:
        if not _valid_id(job_id):
            raise ValueError("identificador de trabajo inválido")
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise ValueError(f"no existe el trabajo {job_id}")
            return job

    def running(self) -> list[Job]:
        with self._lock:
            return [job for job in self._ordered() if job.status == RUNNING]

    def output_bytes(self) -> int:
        """Total bytes produced by the jobs still running, for progress checks."""
        with self._lock:
            return sum(job.output_bytes for job in self._jobs.values() if job.status == RUNNING)

    def status(self, job_id: str) -> str:
        job = self._get(job_id)
        with self._lock:
            lines = [
                job.summary(),
                f"comando: {job.command[:1000]}",
                f"carpeta: {job.folder}",
                f"límite: {job.limit}s",
                f"salida: {job.output_bytes} bytes",
            ]
            if job.attempt > 1 or job.parent_id:
                lines.append(
                    f"intento: {job.attempt} de {MAX_ATTEMPTS}" + (f" (padre {job.parent_id})" if job.parent_id else "")
                )
            if job.last_output_at:
                lines.append(f"última salida: hace {max(0, int(time.time() - job.last_output_at))}s")
            if job.status in (DONE, FAILED) and job.exit_code is not None:
                lines.append(f"código de salida: {job.exit_code}")
            tail = job.output[-1500:]
            if tail.strip():
                lines.append("últimas líneas:")
                lines.append(tail)
            return "\n".join(lines)

    def output(self, job_id: str, offset: int | None = None) -> str:
        """Output from `offset`; without an offset, the most recent part."""
        job = self._get(job_id)
        with self._lock:
            text = job.output
            if offset is None:
                start = max(0, len(text) - MAX_READ)
                head = f"{job.id} [{job.status}] salida reciente (total {len(text)}):\n"
            else:
                start = max(0, min(int(offset), len(text)))
                head = f"{job.id} [{job.status}] salida desde {start}:\n"
            chunk = text[start : start + MAX_READ]
            more = len(text) - start - len(chunk)
            return head + chunk + (f"\n[quedan {more} caracteres; usa offset={start + len(chunk)}]" if more > 0 else "")

    def wait(self, job_id: str, seconds: float = 30) -> str:
        job = self._get(job_id)
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 1 <= seconds <= 60:
            raise ValueError("seconds debe estar entre 1 y 60")
        end = time.monotonic() + float(seconds)
        while job.status == RUNNING and time.monotonic() < end:
            if not self._is_active():
                self._request_stop(job, STOPPED, "detenido: control del escritorio desactivado")
                break
            time.sleep(min(self._poll * 2, 0.2))
        if job.status == RUNNING:
            return f"{job.id} sigue en ejecución ({int(job.elapsed())}s de {job.limit}s).\n{self.status(job.id)}"
        return self.status(job.id)

    def cancel(self, job_id: str) -> str:
        job = self._get(job_id)
        if job.status != RUNNING:
            return f"{job.id} ya no está en ejecución ({job.status})"
        confirmed = self._request_stop(job, CANCELLED, "cancelado por el agente")
        if job.status == RUNNING:
            return f"{job.id} ya había terminado; consulta job_status"
        if not confirmed:
            return f"{job.id} cancelado, pero el proceso no confirmó su salida; comprueba el estado real"
        return f"{job.id} cancelado y proceso terminado"

    def stop_all(self, reason: str = "Freefall se detuvo") -> list[str]:
        stopped = []
        for job in self.running():
            self._request_stop(job, STOPPED, reason)
            stopped.append(job.id)
        return stopped

    def list(self) -> str:
        with self._lock:
            jobs = self._ordered()
            if not jobs:
                return "(sin trabajos en segundo plano)"
            return "\n".join(job.summary() for job in jobs)

    def _visible(self, jobs: list[Job], task_id: str | None) -> list[Job]:
        if not task_id:
            return jobs
        # Jobs started before this task (another objective) must not appear as
        # evidence for it. Unscoped jobs (started directly through JobRunner),
        # running jobs and interrupted jobs stay visible for safety/recovery.
        return [job for job in jobs if job.task_id in ("", task_id) or job.status in (RUNNING, INTERRUPTED)]

    def render(self, limit: int = 5, task_id: str | None = None) -> str:
        with self._lock:
            jobs = self._visible(self._ordered(), task_id)
            if not jobs:
                return "(sin trabajos en este objetivo)"
            running = [job for job in jobs if job.status == RUNNING]
            finished = [job for job in jobs if job.status != RUNNING][-limit:]
            return "TRABAJOS EN SEGUNDO PLANO:\n" + "\n".join(job.summary() for job in running + finished)

    def evidence(self, task_id: str | None = None) -> str:
        """What the final verifier needs: state and the real output tail.

        A summary alone ("exit code 0") is not evidence that the objective
        changed. Finished jobs carry their last bounded output; a running job
        carries its latest line so the verifier can tell it was still working.
        `task_id` excludes finished jobs that belong to a previous objective.
        """
        with self._lock:
            jobs = self._visible(self._ordered(), task_id)
            if not jobs:
                return "(sin trabajos en este objetivo)"
            lines, budget = [], 12_000
            for job in jobs:
                lines.append(job.summary())
                if budget <= 0:
                    continue
                tail = job.output[-min(EVIDENCE_OUTPUT, budget) :].strip()
                if tail:
                    lines.append(f"  salida de {job.id}:\n{tail}")
                    budget -= len(tail)
            return "\n".join(lines)

    def poll_events(self, task_id: str | None = None) -> list[dict]:
        with self._lock:
            events, self._events = self._events, []
            if not task_id:
                return events

            # An old finished objective's notices must not leak into this turn.
            # Running jobs and interrupted jobs stay visible for safety/recovery,
            # using their current state (a "started" event from a job that has
            # since finished must not resurrect the old objective).
            def visible(event: dict) -> bool:
                if event.get("task_id") in ("", task_id) or event.get("kind") == "interrupted":
                    return True
                job = self._jobs.get(event.get("id"))
                return job is not None and job.status in (RUNNING, INTERRUPTED)

            return [event for event in events if visible(event)]
