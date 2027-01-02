"""跨进程 GPU 资源锁与实时显存探测。

设计目标：
- 本机只有单张 RTX 4060 8GB，且与 Codex 并行开发、正式 tela serve 常驻占用 ~5.2GB。
- 通过跨平台操作系统文件锁在 `/home/user/.cache/storyvision/gpu-inference.lock`
  实现跨进程推理互斥；绝不强制杀死其他进程。
- 启动推理前实时探测 GPU 空闲显存与 tela serve 状态，自动选择合适的分块尺寸（tile size）。
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import time
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator

from storyvision.core.file_lock import lock_fd, unlock_fd
from storyvision.core.resources import check_cancelled, host_reserve_mib, wait_for_host_memory

DEFAULT_GPU_LOCK_PATH = Path(
    os.environ.get(
        "STORYVISION_GPU_LOCK",
        str(Path.home() / ".cache" / "storyvision" / "gpu-inference.lock"),
    )
)


@dataclass
class GpuStatus:
    available: bool
    name: str
    total_mib: int
    used_mib: int
    free_mib: int
    utilization_pct: int
    processes: list[dict]
    tela_jobs_in_progress: int = 0
    tela_vram_free_mib: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _query_tela_health(api_url: str = "http://127.0.0.1:8765", timeout_s: float = 1.5) -> dict:
    try:
        req = urllib.request.Request(f"{api_url.rstrip('/')}/health")
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {}


def inspect_gpu(tela_api_url: str = "http://127.0.0.1:8765") -> GpuStatus:
    """读取真实 GPU 占用、活跃进程与 Tela 服务推理状态。"""
    try:
        q = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if q.returncode != 0 or not q.stdout.strip():
            return GpuStatus(False, "none", 0, 0, 0, 0, [])
        parts = [p.strip() for p in q.stdout.strip().splitlines()[0].split(",")]
        name = parts[0]
        total_mib = int(float(parts[1]))
        used_mib = int(float(parts[2]))
        free_mib = int(float(parts[3]))
        util = int(float(parts[4]))

        pq = subprocess.run(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,process_name,used_gpu_memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        procs: list[dict] = []
        if pq.returncode == 0:
            for line in pq.stdout.strip().splitlines():
                cols = [c.strip() for c in line.split(",")]
                if len(cols) >= 3:
                    procs.append(
                        {
                            "pid": int(cols[0]),
                            "name": cols[1],
                            "used_mib": int(float(cols[2])) if cols[2].replace(".", "").isdigit() else 0,
                        }
                    )
    except Exception:
        return GpuStatus(False, "unavailable", 0, 0, 0, 0, [])

    tela = _query_tela_health(tela_api_url)
    return GpuStatus(
        available=True,
        name=name,
        total_mib=total_mib,
        used_mib=used_mib,
        free_mib=free_mib,
        utilization_pct=util,
        processes=procs,
        tela_jobs_in_progress=int(tela.get("jobs_in_progress") or 0),
        tela_vram_free_mib=int(tela["vram_free_mb"]) if isinstance(tela.get("vram_free_mb"), (int, float)) else None,
    )


def recommend_tile_size(free_mib: int, *, requested_tile: int | None = None) -> int:
    """根据当前真实空闲显存计算安全分块尺寸（基于 RTX 4060 实测：640x352 RRDBNet 峰值仅 ~250-500MiB）。"""
    if requested_tile and requested_tile > 0:
        cap = 384 if free_mib < 1600 else (640 if free_mib < 2600 else 768)
        return min(requested_tile, cap)
    if free_mib < 1100:
        return 192
    if free_mib < 1700:
        return 384
    if free_mib < 2800:
        return 640
    return 768


def release_tela_vram(api_url: str = "http://127.0.0.1:8765", timeout_s: float = 30.0) -> dict:
    """调用已验证的 Tela POST /free 接口主动卸载显存驻留模型，绝不杀死服务进程。"""
    try:
        req = urllib.request.Request(
            f"{api_url.rstrip('/')}/free",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return {"ok": True, "response": raw[:300]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def release_comfy_vram(api_url: str = "http://127.0.0.1:8188", timeout_s: float = 15.0) -> dict:
    """调用 ComfyUI POST /free 卸载未使用的生图模型与显存缓存。"""
    try:
        req = urllib.request.Request(
            f"{api_url.rstrip('/')}/free",
            data=json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            resp.read()
            return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def ensure_vram_budget(
    required_mib: int,
    *,
    tela_api_url: str = "http://127.0.0.1:8765",
    comfy_api_url: str = "http://127.0.0.1:8188",
    prefer_release: tuple[str, ...] = ("comfy", "tela"),
) -> GpuStatus:
    """在已持有跨进程 GPU 锁的前提下，按需卸载前序驻留服务并复核真实空闲显存。"""
    st = inspect_gpu(tela_api_url)
    if not st.available or st.free_mib >= required_mib:
        return st
    for target in prefer_release:
        if target == "comfy":
            release_comfy_vram(comfy_api_url)
        elif target == "tela" and st.tela_jobs_in_progress == 0:
            release_tela_vram(tela_api_url)
        time.sleep(1.0)
        st = inspect_gpu(tela_api_url)
        if st.free_mib >= required_mib:
            return st
    return st


@contextlib.contextmanager
def acquire_gpu_lock(
    owner: str = "storyvision-visual-quality",
    *,
    lock_path: Path | None = None,
    timeout_s: float = 300.0,
    min_free_mib: int = 700,
    auto_release_services: bool = False,
    wait_for_tela_idle: bool = True,
    poll_interval_s: float = 1.0,
) -> Iterator[GpuStatus]:
    """跨进程获取 GPU 推理互斥锁，并在进入推理前等待 Tela 空闲与安全显存。

    兼容 Codex `serial-gpu.sh` 的同一 inode `flock` 协议：绝不删除或替换锁文件 inode。
    """
    path = Path(lock_path) if lock_path else DEFAULT_GPU_LOCK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_s
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o664)
    locked = False
    try:
        while True:
            check_cancelled()
            try:
                lock_fd(fd, blocking=False)
                locked = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"等待跨进程 GPU 锁超时 ({timeout_s}s): {path}")
                time.sleep(poll_interval_s)

        # 等待正式 Tela 服务无在途推理任务（不抢占其他客户端推理）
        status = inspect_gpu()
        while wait_for_tela_idle and status.tela_jobs_in_progress > 0:
            check_cancelled()
            if time.monotonic() >= deadline:
                raise TimeoutError("等待 Tela 常驻推理任务结束超时，已放弃抢占 GPU")
            time.sleep(poll_interval_s)
            status = inspect_gpu()

        while status.available and status.free_mib < min_free_mib:
            check_cancelled()
            if auto_release_services:
                status = ensure_vram_budget(min_free_mib)
            if status.available and status.free_mib >= min_free_mib:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError(f"GPU 显存不足，空闲 {status.free_mib} MiB，需要 {min_free_mib} MiB")
            time.sleep(poll_interval_s)
            status = inspect_gpu()

        wait_for_host_memory(deadline=deadline, poll_s=poll_interval_s, reserve_mib=host_reserve_mib())
        check_cancelled()

        # 写入当前持锁元数据，便于双端排障观测（不替换 inode）
        meta = {
            "pid": os.getpid(),
            "owner": owner,
            "acquired_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "free_mib_at_acquire": status.free_mib,
        }
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, (json.dumps(meta, ensure_ascii=False) + "\n").encode("utf-8"))
        os.fsync(fd)
        yield status
    finally:
        if locked:
            try:
                os.ftruncate(fd, 0)
                unlock_fd(fd)
            except OSError:
                pass
        os.close(fd)
