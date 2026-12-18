"""Small in-process background job registry for long crawler operations."""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable


class JobManager:
    def __init__(self, max_workers: int = 4, prefix: str = "j"):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="crawler")
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._prefix = prefix

    def submit(self, kind: str, fn: Callable[["JobContext"], Any], *, meta: dict | None = None) -> str:
        job_id = self._prefix + uuid.uuid4().hex[:14]
        with self._lock:
            self._jobs[job_id] = {
                "id": job_id, "kind": kind, "status": "queued", "progress": 0,
                "message": "排队中", "result": None, "error": "",
                "created": time.time(), "updated": time.time(), "finished": None,
                "meta": meta or {},
            }
        self._pool.submit(self._run, job_id, fn)
        return job_id

    def _run(self, job_id: str, fn: Callable[["JobContext"], Any]) -> None:
        ctx = JobContext(job_id, self)
        self._set(job_id, status="running", message="开始处理", progress=2)
        try:
            result = fn(ctx)
        except Exception as exc:  # noqa: BLE001 - reported through the job record
            self._set(job_id, status="failed", error=str(exc)[:1000], finished=time.time(),
                      message=str(exc)[:160], trace=traceback.format_exc()[-4000:])
        else:
            self._set(job_id, status="done", progress=100, result=result,
                      message="完成", finished=time.time())

    def _set(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id].update(fields, updated=time.time())

    def update(self, job_id: str, **fields: Any) -> None:
        self._set(job_id, **fields)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def wait(self, job_id: str, timeout: float = 30.0) -> dict[str, Any] | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.get(job_id)
            if not job or job["status"] not in {"queued", "running"}:
                return job
            time.sleep(0.05)
        return self.get(job_id)

    def active_count(self, kinds: set[str] | None = None) -> int:
        with self._lock:
            return sum(
                1 for job in self._jobs.values()
                if job.get("status") in {"queued", "running"}
                and (kinds is None or job.get("kind") in kinds)
            )


class JobContext:
    def __init__(self, job_id: str, manager: JobManager):
        self.job_id = job_id
        self.manager = manager

    def update(self, **fields: Any) -> None:
        self.manager.update(self.job_id, **fields)

    def progress(self, percent: int | float, message: str = "") -> None:
        self.manager.update(self.job_id, progress=max(0, min(100, int(percent))),
                            **({"message": message} if message else {}))
