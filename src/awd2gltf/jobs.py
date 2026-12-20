"""Work that outlasts one request of the web interface.

A render takes minutes, so the page starts it as a job, asks for its progress
and may cancel it. Jobs live in memory: a handful of finished ones are kept so
a page that was reloaded can still show the last result.
"""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from .blender import Cancelled
from .errors import Awd2GltfError

RUNNING, DONE, FAILED, CANCELLED = "running", "done", "failed", "cancelled"
KEPT = 20


class Busy(Exception):
    """Raised when a job of the same kind is still running."""


@dataclass
class Job:
    id: str
    kind: str
    path: str                      # the source, as the page names it
    state: str = RUNNING
    done: int = 0                  # finished steps, out of ``total``
    total: int = 0
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None
    started: float = field(default_factory=time.time)
    seconds: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict:
        """The job as the page sees it."""
        return {"id": self.id, "kind": self.kind, "path": self.path, "state": self.state,
                "done": self.done, "total": self.total, "message": self.message,
                "warnings": list(self.warnings), "result": self.result, "error": self.error,
                "seconds": self.seconds if self.seconds is not None
                else round(time.time() - self.started, 1)}


class Jobs:
    """The jobs of one server, newest last."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, Job] = OrderedDict()

    def start(self, kind: str, path: str, work: Callable[[Job], dict], total: int = 0) -> Job:
        """Run ``work`` on a thread of its own. Its return value becomes the result."""
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, path=path, total=total)
        with self._lock:
            if any(j.kind == kind and j.state == RUNNING for j in self._jobs.values()):
                raise Busy(kind)
            self._jobs[job.id] = job
            finished = [key for key, j in self._jobs.items() if j.state != RUNNING]
            for key in finished[:max(0, len(self._jobs) - KEPT)]:
                del self._jobs[key]
        threading.Thread(target=self._run, args=(job, work), daemon=True,
                         name=f"awd2gltf-{kind}").start()
        return job

    @staticmethod
    def _run(job: Job, work: Callable[[Job], dict]) -> None:
        try:
            result = work(job)
        except Cancelled:
            state, result, error = CANCELLED, None, None
        except Awd2GltfError as exc:
            state, result, error = FAILED, None, str(exc)
        except Exception as exc:
            traceback.print_exc()
            state, result, error = FAILED, None, f"internal error: {exc!r}"
        else:
            state, error = DONE, None
        job.seconds = round(time.time() - job.started, 1)
        job.result, job.error = result, error
        job.state = state      # last: the page reads the result once the state says so

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def all(self) -> list[Job]:
        with self._lock:
            return list(self._jobs.values())

    def running(self) -> bool:
        return any(job.state == RUNNING for job in self.all())


__all__ = ["Busy", "Job", "Jobs", "RUNNING", "DONE", "FAILED", "CANCELLED"]
