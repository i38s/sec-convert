"""Background job queue with progress, cancellation and error mapping."""
from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from .errors import Cancelled, UserError

log = logging.getLogger("secconvert")


class Job:
    def __init__(self, title: str):
        self.id = uuid.uuid4().hex[:8]
        self.title = title
        self.status = "queued"  # queued | running | done | failed | cancelled
        self.progress: float | None = None
        self.message = ""
        self.output: Path | None = None
        self.cancel = threading.Event()

    @property
    def finished(self) -> bool:
        return self.status in ("done", "failed", "cancelled")

    def check_cancel(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()


class JobManager:
    def __init__(self, workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="secconvert")
        self.jobs: list[Job] = []

    def submit(self, title: str, fn: Callable[[Job], Path | None]) -> Job:
        job = Job(title)
        self.jobs.append(job)
        self._pool.submit(self._run, job, fn)
        return job

    def _run(self, job: Job, fn) -> None:
        if job.cancel.is_set():
            job.status = "cancelled"
            return
        job.status = "running"
        try:
            job.output = fn(job)
            job.progress = 1.0
            job.status = "done"
            job.message = job.message or (job.output.name if job.output else "")
        except Cancelled:
            job.status, job.message = "cancelled", "Cancelled"
        except UserError as e:
            job.status, job.message = "failed", str(e)
        except Exception:  # noqa: BLE001 - never leak internals to the UI
            log.exception("job %s crashed", job.id)
            job.status, job.message = "failed", "Unexpected error (details in ~/.sec-convert/sec-convert.log)"

    def cancel(self, job_id: str) -> None:
        for j in self.jobs:
            if j.id == job_id and not j.finished:
                j.cancel.set()

    def clear_finished(self) -> list[str]:
        gone = [j.id for j in self.jobs if j.finished]
        self.jobs = [j for j in self.jobs if not j.finished]
        return gone

    def shutdown(self) -> None:
        for j in self.jobs:
            j.cancel.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
