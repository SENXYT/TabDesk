"""Längere Aufgaben (Kopieren, Entpacken) im Hintergrund mit Fortschritt."""

from __future__ import annotations

import logging
import secrets
import threading
import time
from typing import Callable

from .errors import UserError, from_os_error
from .files import Cancelled

log = logging.getLogger("tabdesk")
KEEP = 600


class Job:
    def __init__(self, title: str, total: int, kind: str = ""):
        self.kind = kind
        self.started = time.time()
        self.id = secrets.token_hex(8)
        self.title = title
        self.total = total
        self.done = 0
        self.state = "running"
        self.result: object = None
        self.error: dict | None = None
        self.finished = 0.0
        self._cancel = threading.Event()

    def advance(self, amount: int) -> None:
        if self._cancel.is_set():
            raise Cancelled
        self.done += amount

    def cancel(self) -> None:
        self._cancel.set()

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "state": self.state, "total": self.total,
                "done": self.done, "started": self.started, "result": self.result, "error": self.error}


class Jobs:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start(self, title: str, total: int, work: Callable[[Job], object], kind: str = "") -> Job:
        job = Job(title, total, kind)
        with self._lock:
            now = time.time()
            self._jobs = {k: j for k, j in self._jobs.items() if j.state == "running" or now - j.finished < KEEP}
            self._jobs[job.id] = job
        threading.Thread(target=self._run, args=(job, work), daemon=True).start()
        return job

    def _run(self, job: Job, work: Callable[[Job], object]) -> None:
        state = "error"
        try:
            job.result = work(job)
            state = "done"
        except Cancelled:
            state = "cancelled"
        except UserError as exc:
            job.error = exc.to_dict()
        except OSError as exc:
            job.error = from_os_error(exc).to_dict()
        except Exception:
            log.exception("Aufgabe fehlgeschlagen: %s", job.title)
            job.error = UserError("Unerwarteter Fehler.", "Einzelheiten stehen im Protokoll: tabdesk log").to_dict()
        job.finished = time.time()
        job.state = state

    def list(self, kind: str) -> list[Job]:
        with self._lock:
            return [j for j in self._jobs.values() if j.kind == kind]

    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise UserError("Diese Aufgabe gibt es nicht mehr.", status=404, code="not_found")
        return job
