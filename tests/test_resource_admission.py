"""Regression coverage for unsafe GPU admission and unbounded job queues."""
import threading
from concurrent.futures import CancelledError

import pytest

from storyvision.core import resources
from storyvision.visual_quality import gpu_lock


def healthy():
    return {"ram_total_mib": 24000, "ram_available_mib": 6000, "pressure": {}}


def test_queue_rejects_and_recovers_capacity(monkeypatch):
    monkeypatch.setattr(resources, "host_resources", healthy)
    started = threading.Event()
    finish = threading.Event()
    scheduler = resources.ResourceScheduler(max_workers=1, max_pending=1)
    try:
        def blocking():
            started.set()
            finish.wait(3)
        first = scheduler.submit(blocking)
        assert started.wait(1)
        second = scheduler.submit(lambda: None)
        with pytest.raises(resources.ResourceBusy):
            scheduler.submit(lambda: None)
        assert second.cancel()
        third = scheduler.submit(lambda: "ok")
        finish.set()
        first.result(2)
        assert third.result(2) == "ok"
    finally:
        finish.set()
        scheduler.shutdown()


def test_host_pressure_rejects_new_work(monkeypatch):
    monkeypatch.setattr(resources, "host_resources", lambda: {**healthy(), "ram_available_mib": 500})
    scheduler = resources.ResourceScheduler()
    try:
        with pytest.raises(resources.ResourceBusy, match="可用内存"):
            scheduler.submit(lambda: pytest.fail("must never start"))
    finally:
        scheduler.shutdown()
    assert resources.admission_reason({**healthy(), "pressure": {"memory": {"full": {"avg10": 3}}}})


def test_gpu_lock_never_yields_below_budget(tmp_path, monkeypatch):
    low = gpu_lock.GpuStatus(True, "unit", 8192, 8100, 92, 0, [])
    monkeypatch.setattr(gpu_lock, "inspect_gpu", lambda: low)
    with pytest.raises(TimeoutError, match="显存不足"), gpu_lock.acquire_gpu_lock(
        lock_path=tmp_path / "gpu", timeout_s=.03, poll_interval_s=.01,
    ):
        pytest.fail("unsafe lock admission")
    # A timed-out admission must release the same flock inode.
    monkeypatch.setattr(gpu_lock, "inspect_gpu", lambda: gpu_lock.GpuStatus(True, "unit", 8192, 1000, 7192, 0, []))
    monkeypatch.setattr(resources, "host_resources", healthy)
    with gpu_lock.acquire_gpu_lock(lock_path=tmp_path / "gpu", timeout_s=.03):
        pass


def test_cancelled_gpu_wait_does_not_enter(tmp_path):
    with resources.cancellation_scope(lambda: False), pytest.raises(CancelledError), resources.cancellation_scope(lambda: True):
        pytest.fail("cancelled work must not enter")


def test_workbench_cancel_stops_cpu_process_and_records_exit(tmp_path):
    import json
    import sys
    import time

    from storyvision.api import workbench_runtime as runtime
    started = time.monotonic()
    log = tmp_path / "commands.jsonl"
    runtime._job_context.commands = log
    try:
        with resources.cancellation_scope(lambda: time.monotonic() - started > .15), pytest.raises(CancelledError):
            runtime.command([sys.executable, "-c", "import time;time.sleep(30)"], timeout=35)
        result = json.loads(log.read_text())
        assert result["exit_code"] != 0
        assert time.monotonic() - started < 3
    finally:
        runtime._job_context.commands = None
