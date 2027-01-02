"""Bounded background execution and host-memory admission for production work."""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path


class ResourceBusy(RuntimeError):
    """The bounded production queue has no capacity."""


_cancel_check: ContextVar[Callable[[], bool] | None] = ContextVar("cancel_check", default=None)


def check_cancelled() -> None:
    check = _cancel_check.get()
    if check and check():
        raise CancelledError("用户已请求取消，任务已在安全边界停止")


@contextmanager
def cancellation_scope(check: Callable[[], bool]):
    parent = _cancel_check.get()
    token = _cancel_check.set(lambda: check() or bool(parent and parent()))
    try:
        check_cancelled()
        yield
    finally:
        _cancel_check.reset(token)


def _windows_resources() -> dict:
    # Do not use Windows commit/pagefile counters as if they were Linux swap.
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.DWORD),
            ("load", wintypes.DWORD),
            ("total", ctypes.c_uint64),
            ("available", ctypes.c_uint64),
            ("total_pagefile", ctypes.c_uint64),
            ("available_pagefile", ctypes.c_uint64),
            ("total_virtual", ctypes.c_uint64),
            ("available_virtual", ctypes.c_uint64),
            ("available_extended_virtual", ctypes.c_uint64),
        ]

    query = ctypes.WinDLL("kernel32", use_last_error=True).GlobalMemoryStatusEx
    query.argtypes = [ctypes.POINTER(MemoryStatus)]
    query.restype = wintypes.BOOL
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not query(ctypes.byref(status)):
        raise ctypes.WinError(ctypes.get_last_error())
    return {
        "time": time.time(),
        "ram_total_mib": status.total / 2**20,
        "ram_available_mib": status.available / 2**20,
        "swap_used_mib": None,
        "swap_total_mib": None,
        "pressure": {},
    }


def host_resources(proc: Path = Path("/proc")) -> dict:
    """Read host memory without importing a GPU runtime or model weights."""
    if os.name == "nt" and proc == Path("/proc"):
        return _windows_resources()
    memory = {}
    for line in (proc / "meminfo").read_text().splitlines():
        key, value = line.split(":", 1)
        memory[key] = int(value.strip().split()[0])
    pressure = {}
    for name in ("memory", "io", "cpu"):
        path = proc / "pressure" / name
        if path.exists():
            pressure[name] = {
                parts[0]: {key: float(value) for key, value in (v.split("=") for v in parts[1:])}
                for parts in (line.split() for line in path.read_text().splitlines())
            }
    return {
        "time": time.time(),
        "ram_total_mib": memory["MemTotal"] / 1024,
        "ram_available_mib": memory["MemAvailable"] / 1024,
        "swap_used_mib": (memory.get("SwapTotal", 0) - memory.get("SwapFree", 0)) / 1024,
        "swap_total_mib": memory.get("SwapTotal", 0) / 1024,
        "pressure": pressure,
    }


def admission_reason(snapshot: dict, reserve_mib: int | None = None) -> str:
    # Reserve is configurable per process. The default leaves 10% of host RAM
    # for the desktop, with a 1.5 GiB floor on small machines.
    reserve = reserve_mib if reserve_mib is not None else max(1536, snapshot["ram_total_mib"] * .10)
    if snapshot["ram_available_mib"] < reserve:
        return f"可用内存 {snapshot['ram_available_mib']:.0f} MiB，桌面预留 {reserve:.0f} MiB"
    full = snapshot.get("pressure", {}).get("memory", {}).get("full", {}).get("avg10", 0)
    if full >= 1:
        return f"内存 full PSI avg10={full:.2f}%"
    return ""


def wait_for_host_memory(*, deadline: float, poll_s: float = 1, reserve_mib: int | None = None) -> dict:
    while True:
        check_cancelled()
        snapshot = host_resources()
        reason = admission_reason(snapshot, reserve_mib)
        if not reason:
            return snapshot
        if time.monotonic() >= deadline:
            raise TimeoutError(f"资源准入超时，{reason}")
        time.sleep(min(poll_s, max(0, deadline - time.monotonic())))


class ResourceScheduler:
    """Executor-compatible bounded queue, with memory checks before job entry.

    GPU stages continue using the shared cross-process flock. CPU jobs have a
    small process-local pool. Running inference cooperates at stage boundaries.
    """

    def __init__(self, max_workers: int = 2, max_pending: int = 8, *, wait_timeout_s: float = 300):
        if max_workers < 1 or max_pending < 0:
            raise ValueError("资源工作数必须为正，排队容量不能为负")
        self.max_workers = max_workers
        self.max_pending = max_pending
        self.wait_timeout_s = wait_timeout_s
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="storyvision")
        self._slots = threading.BoundedSemaphore(max_workers + max_pending)
        self._lock = threading.Lock()
        self._admitted = 0
        self._running = 0

    def submit(self, fn, /, *args, **kwargs):
        reason = admission_reason(host_resources(), host_reserve_mib())
        if reason:
            raise ResourceBusy(reason)
        if not self._slots.acquire(blocking=False):
            raise ResourceBusy("生产队列已满，请等待现有任务结束后重试")
        with self._lock:
            self._admitted += 1

        def run():
            # Workbench jobs install their cancellation scope inside fn, so
            # their waiting and failure state stays in the persisted job file.
            with self._lock:
                self._running += 1
            try:
                return fn(*args, **kwargs)
            finally:
                with self._lock:
                    self._running -= 1

        def release(_=None):
            with self._lock:
                self._admitted -= 1
            self._slots.release()

        try:
            future = self._pool.submit(run)
        except BaseException:
            release()
            raise
        future.add_done_callback(release)
        return future

    def status(self) -> dict:
        with self._lock:
            return {"max_workers": self.max_workers, "max_pending": self.max_pending,
                    "running": self._running, "queued": self._admitted - self._running}

    def shutdown(self, wait=True, *, cancel_futures=False):
        self._pool.shutdown(wait=wait, cancel_futures=cancel_futures)


def host_reserve_mib() -> int | None:
    value = os.environ.get("STORYVISION_RAM_RESERVE_MIB")
    return int(value) if value else None
