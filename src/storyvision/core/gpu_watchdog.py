"""StoryVision V16.1 GPU 资源调度、空闲显存自动卸载看门狗与全链路健康检查。

借鉴 ComfyUI `model_management.py` 的「服务常驻、按需加载、空闲卸载」原则：
- 绝不因为开机自启常驻占满 8GB 显存导致桌面卡死；
- 所有重型推理复用跨进程文件锁 `~/.cache/storyvision/gpu-inference.lock`；
- 空闲超过设定阈值且未持有 GPU 锁时，自动调用 Tela `POST /free` 释放显存；
- 收到取消或手动卸载请求时立即释放显存并回报真实 `nvidia-smi` 显存变化。
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from storyvision.core.file_lock import lock_fd, unlock_fd
from storyvision.visual_quality.gpu_lock import (
    release_comfy_vram,
    release_tela_vram,
)

DEFAULT_LOCK_PATH = os.environ.get(
    "STORYVISION_GPU_LOCK",
    str(Path.home() / ".cache" / "storyvision" / "gpu-inference.lock"),
)


def query_gpu_snapshot() -> dict[str, Any]:
    """通过 nvidia-smi 采集当前显卡型号、总显存、已用/空闲显存及 GPU 进程列表。"""
    snap: dict[str, Any] = {
        "available": False,
        "name": "",
        "vram_total_mib": 0,
        "vram_used_mib": 0,
        "vram_free_mib": 0,
        "gpu_util_pct": 0,
        "processes": [],
        "lock_path": DEFAULT_LOCK_PATH,
        "lock_held": False,
        "checked_at": time.time(),
    }
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            timeout=5,
            text=True,
        ).strip()
        if out:
            parts = [p.strip() for p in out.splitlines()[0].split(",")]
            snap.update(
                available=True,
                name=parts[0],
                vram_total_mib=int(float(parts[1])),
                vram_used_mib=int(float(parts[2])),
                vram_free_mib=int(float(parts[3])),
                gpu_util_pct=int(float(parts[4])),
            )
        p_out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,process_name,used_memory",
                "--format=csv,noheader,nounits",
            ],
            timeout=5,
            text=True,
        ).strip()
        procs = []
        for line in p_out.splitlines():
            cols = [c.strip() for c in line.split(",")]
            if len(cols) >= 3 and cols[0].isdigit():
                procs.append({"pid": int(cols[0]), "name": cols[1], "used_mib": int(float(cols[2]))})
        snap["processes"] = procs
    except Exception as exc:
        snap["error"] = str(exc)[:200]

    snap["lock_held"] = is_gpu_lock_held()
    return snap


def is_gpu_lock_held(lock_path: str = DEFAULT_LOCK_PATH) -> bool:
    p = Path(lock_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(p), os.O_CREAT | os.O_RDWR, 0o664)
    try:
        try:
            lock_fd(fd, blocking=False)
            unlock_fd(fd)
            return False
        except BlockingIOError:
            return True
    finally:
        os.close(fd)


class GpuIdleWatchdog:
    """后台空闲显存自动卸载看门狗（单实例，随 Web 服务生命周期启停）。"""

    def __init__(
        self,
        *,
        idle_timeout_s: float = 180.0,
        vram_unload_threshold_mib: int = 900,
        poll_interval_s: float = 20.0,
        tela_url: str = "",
    ):
        self.idle_timeout_s = float(os.environ.get("STORYVISION_GPU_IDLE_UNLOAD_S", str(idle_timeout_s)))
        self.vram_unload_threshold_mib = int(os.environ.get("STORYVISION_GPU_UNLOAD_THRESHOLD_MIB", str(vram_unload_threshold_mib)))
        self.poll_interval_s = poll_interval_s
        self.tela_url = tela_url or os.environ.get("STORYVISION_TELA_API_URL", "http://127.0.0.1:8765")
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.last_activity_ts: float = time.time()
        self.last_unload_ts: float = 0.0
        self.unload_count: int = 0
        self.last_unload_result: dict[str, Any] = {}

    def mark_activity(self) -> None:
        with self._lock:
            self.last_activity_ts = time.time()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="storyvision-gpu-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def unload_now(self, *, reason: str = "manual_request", force: bool = False) -> dict[str, Any]:
        if not force and is_gpu_lock_held():
            return {"unloaded": False, "reason": "gpu_lock_busy", "gpu": query_gpu_snapshot()}
        before = query_gpu_snapshot()
        tela_res = release_tela_vram(self.tela_url, timeout_s=8.0)
        comfy_res = release_comfy_vram(timeout_s=3.0)
        tela_ok = bool(tela_res.get("ok")) if isinstance(tela_res, dict) else bool(tela_res)
        comfy_ok = bool(comfy_res.get("ok")) if isinstance(comfy_res, dict) else bool(comfy_res)
        time.sleep(0.4)
        after = query_gpu_snapshot()
        res = {
            "unloaded": bool(tela_ok or comfy_ok),
            "reason": reason,
            "tela_freed": tela_ok,
            "comfy_freed": comfy_ok,
            "vram_before_mib": before.get("vram_used_mib", 0),
            "vram_after_mib": after.get("vram_used_mib", 0),
            "vram_delta_mib": int(before.get("vram_used_mib", 0)) - int(after.get("vram_used_mib", 0)),
            "checked_at": time.time(),
            "gpu": after,
        }
        with self._lock:
            self.last_unload_ts = time.time()
            self.unload_count += 1
            self.last_unload_result = res
        return res

    def status(self) -> dict[str, Any]:
        snap = query_gpu_snapshot()
        with self._lock:
            idle_s = round(max(0.0, time.time() - self.last_activity_ts), 1)
            return {
                "watchdog_running": bool(self._thread and self._thread.is_alive()),
                "idle_seconds": idle_s,
                "idle_timeout_s": self.idle_timeout_s,
                "vram_unload_threshold_mib": self.vram_unload_threshold_mib,
                "unload_count": self.unload_count,
                "last_unload_ts": self.last_unload_ts,
                "last_unload_result": self.last_unload_result,
                "gpu": snap,
            }

    def _loop(self) -> None:
        while not self._stop.wait(self.poll_interval_s):
            try:
                if is_gpu_lock_held():
                    self.mark_activity()
                    continue
                idle_s = time.time() - self.last_activity_ts
                if idle_s < self.idle_timeout_s:
                    continue
                snap = query_gpu_snapshot()
                if snap.get("available") and int(snap.get("vram_used_mib", 0)) >= self.vram_unload_threshold_mib:
                    if time.time() - self.last_unload_ts >= self.idle_timeout_s:
                        self.unload_now(reason="idle_auto_unload")
            except Exception:
                continue


_WATCHDOG = GpuIdleWatchdog()


def get_gpu_watchdog() -> GpuIdleWatchdog:
    return _WATCHDOG


def probe_service_health() -> dict[str, Any]:
    """统一检测本机全部核心依赖服务的真实运行状态与模型永久路由状态。"""
    from storyvision.core.director.opencode_director import DEFAULT_DIRECTOR_PROFILE, DIRECTOR_PROFILES
    from storyvision.v16.vault import get_secret

    def _http_probe(url: str, timeout: float = 3.5) -> dict[str, Any]:
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                body = r.read(1000).decode("utf-8", errors="ignore")
                return {"ok": r.status < 400, "http_status": r.status, "latency_ms": round((time.monotonic() - t0) * 1000, 1), "sample": body[:160]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:180], "latency_ms": round((time.monotonic() - t0) * 1000, 1)}

    tela_url = os.environ.get("STORYVISION_TELA_API_URL", "http://127.0.0.1:8765").rstrip("/")
    qwen_url = os.environ.get("STORYVISION_LLM_RELAY_URL", "http://127.0.0.1:8899").rstrip("/")
    opencode_key_ok = bool(get_secret("OPENCODE_API_KEY"))
    profile = DIRECTOR_PROFILES.get(DEFAULT_DIRECTOR_PROFILE, {})

    return {
        "checked_at": time.time(),
        "permanent_model_routing": {
            "pipeline": "Qwen 视觉理解 -> DeepSeek 导演 (OpenCode) -> 分镜规划 -> Tela/Ref2VA 生成 -> 独立质量审查 -> 后期合成",
            "default_director_profile": DEFAULT_DIRECTOR_PROFILE,
            "director_model_id": profile.get("model", "deepseek-v4.1-flash"),
            "director_key_configured": opencode_key_ok,
            "silent_fallback_disabled": True,
            "vision_relay_url": qwen_url,
            "audio_defaults": {
                "auto_bgm": False,
                "auto_weird_sfx": False,
                "auto_dialect_voice": False,
                "note": "默认关闭自动 BGM、怪声音效与方言配音，仅用户主动开启时启用。",
            },
        },
        "services": {
            "tela_video_engine": {
                "url": tela_url,
                "health": _http_probe(f"{tela_url}/health"),
            },
            "qwen_vision_relay": {
                "url": qwen_url,
                "health": _http_probe(f"{qwen_url}/health"),
            },
            "deepseek_director_gateway": {
                "endpoint": profile.get("base_url", "https://opencode.ai/zen/go/v1"),
                "model": profile.get("model", "deepseek-v4.1-flash"),
                "configured": opencode_key_ok,
                "status": "ready" if opencode_key_ok else "missing_opencode_api_key (拒绝静默替换为其他导演模型)",
            },
        },
        "gpu": get_gpu_watchdog().status(),
    }
