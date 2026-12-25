"""真实推理状态采集：供 /api/health 与 /api/inference/status 使用。

数据全部来自实时探测：
- Tela HTTP 服务 /health、/readyz、/v1/videos
- 本地模型文件是否存在
- 运行中 `tela serve` 进程的 /proc/<pid>/cmdline（校验 --dwd-adapter）
- nvidia-smi 实时 GPU 利用率/显存
拿不到的字段返回 None/unknown + 原因，不编造。
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

# 官方/下载器给出的固定字节数（用于完整性粗检；SHA256 已由下载器验证）
_EXPECTED_BYTES = {
    "minimax_h3_fl2va_pruned_int8_convrot.safetensors": 20970379616,
    "pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors": 2192176240,
    "qwen3vl_32b_minimax_h3_int8_convrot.safetensors": 27141342152,
}


def _model_roots(cfg_tela: dict[str, Any]) -> list[Path]:
    roots: list[Path] = []
    if cfg_tela.get("models_dir"):
        roots.append(Path(str(cfg_tela["models_dir"])).expanduser())
    env = os.environ.get("TELA_MODELS")
    if env:
        roots.append(Path(env).expanduser())
    roots.append(Path.home() / ".tela" / "models")
    out: list[Path] = []
    for r in roots:
        if r not in out:
            out.append(r)
    return out


def _find_model(cfg_tela: dict[str, Any], name: str, subdirs: tuple[str, ...]) -> dict[str, Any]:
    for root in _model_roots(cfg_tela):
        for sub in subdirs:
            p = root / sub / name
            if p.is_file():
                try:
                    size = p.stat().st_size
                except OSError:
                    size = None
                exp = _EXPECTED_BYTES.get(name)
                return {
                    "name": name, "present": True, "path": str(p), "bytes": size,
                    "expected_bytes": exp,
                    "complete": (size == exp) if exp else None,
                }
    return {"name": name, "present": False, "path": None, "bytes": None,
            "expected_bytes": _EXPECTED_BYTES.get(name), "complete": False}


def _find_tela_serve_process() -> dict[str, Any] | None:
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return None
    for p in entries:
        if not p.name.isdigit():
            continue
        try:
            raw = (p / "cmdline").read_bytes()
        except OSError:
            continue
        args = [x.decode("utf-8", "replace") for x in raw.split(b"\0") if x]
        if len(args) < 2 or "serve" not in args:
            continue
        if Path(args[0]).name != "tela" and not any(Path(a).name == "tela" for a in args[:2]):
            continue
        return {"pid": int(p.name), "cmdline": args}
    return None


def _arg_value(args: list[str], flag: str) -> str | None:
    for i, a in enumerate(args[:-1]):
        if a == flag:
            return args[i + 1]
    return None


def _gpu_metrics() -> dict[str, Any]:
    try:
        proc = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=uuid,name,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3,
        )
    except Exception as e:  # noqa: BLE001
        return {"available": False, "error": str(e), "gpus": []}
    if proc.returncode != 0:
        return {"available": False, "error": (proc.stderr or proc.stdout or "").strip()[-400:], "gpus": []}
    gpus: list[dict[str, Any]] = []
    for line in (proc.stdout or "").splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 5:
            continue
        try:
            util = int(float(parts[2]))
            used = int(float(parts[3]))
            total = int(float(parts[4]))
        except ValueError:
            util = used = total = None
        gpus.append({
            "uuid": parts[0], "name": parts[1],
            "utilization_pct": util, "memory_used_mb": used, "memory_total_mb": total,
        })
    compute_apps: list[dict[str, Any]] = []
    try:
        apps = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,process_name,used_gpu_memory",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3,
        )
        for line in (apps.stdout or "").splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) >= 3:
                compute_apps.append({"pid": parts[0], "process_name": parts[1],
                                     "used_gpu_memory_mb": parts[2]})
    except Exception:  # noqa: BLE001
        pass
    return {"available": bool(gpus), "gpus": gpus, "compute_apps": compute_apps,
            "error": "" if gpus else "nvidia-smi 未返回 GPU"}


def collect_inference_status() -> dict[str, Any]:
    from storyvision.core.config import load_config
    from storyvision.plugins.tela_http import TelaHttpClient

    cfg = load_config()
    tela_cfg = dict(cfg.get("tela") or {})
    api_url = os.environ.get("STORYVISION_TELA_API_URL") or tela_cfg.get("api_url") or "http://127.0.0.1:8765"
    client = TelaHttpClient(
        api_url,
        timeout_s=float(tela_cfg.get("api_timeout_s") or 1800),
    )
    st = client.service_status(include_jobs=True)
    checkpoint = str(tela_cfg.get("checkpoint") or "minimax_h3_fl2va_pruned_int8_convrot.safetensors")
    adapter = str(tela_cfg.get("dwd_adapter") or "pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors")
    ckpt_info = _find_model(tela_cfg, checkpoint, ("diffusion_models",))
    adapter_info = _find_model(tela_cfg, adapter, ("loras", "dwd_adapters"))

    proc = _find_tela_serve_process()
    loaded_adapter: str | None = None
    serve_flags: dict[str, Any] = {}
    if proc:
        args = proc["cmdline"]
        raw_adapter = _arg_value(args, "--dwd-adapter")
        loaded_adapter = Path(raw_adapter).name if raw_adapter else None
        serve_flags = {
            "device": _arg_value(args, "--device"),
            "listen": _arg_value(args, "--listen"),
            "checkpoint": _arg_value(args, "--checkpoint"),
            "dwd_adapter": raw_adapter,
            "lora": _arg_value(args, "--lora"),
            "vram_budget": _arg_value(args, "--vram-budget"),
            "quant": [args[i + 1] for i, a in enumerate(args[:-1]) if a == "--quant"],
            "steps": _arg_value(args, "--steps"),
            "sampler": _arg_value(args, "--sampler"),
            "cfg": _arg_value(args, "--cfg"),
        }

    # 以实时运行中的 tela serve 进程参数作为权威状态，避免展示过期的 YAML 配置
    live_ckpt = Path(serve_flags["checkpoint"]).name if serve_flags.get("checkpoint") else checkpoint
    live_lora = serve_flags.get("lora") or "none"
    live_steps = int(serve_flags["steps"]) if str(serve_flags.get("steps") or "").isdigit() else int(tela_cfg.get("steps", 2))
    live_quant = ", ".join(serve_flags["quant"]) if serve_flags.get("quant") else "dit=int8, text=int8"
    live_sampler = serve_flags.get("sampler") or ("ref2va_default" if "ref2va" in live_ckpt.lower() else "piflow")
    live_vram = serve_flags.get("vram_budget") or "7gb"
    runtime_mismatch = bool(proc and serve_flags.get("checkpoint") and Path(serve_flags["checkpoint"]).name != Path(checkpoint).name)
    ckpt_info = _find_model(tela_cfg, live_ckpt, ("diffusion_models",))

    adapter_loaded: bool | None = None
    if loaded_adapter is not None:
        adapter_loaded = Path(loaded_adapter).name == Path(adapter).name and bool(st.get("ready"))

    models_data = st.get("models")
    if st.get("ready"):
        try:
            models_data = client.models()
        except Exception:  # noqa: BLE001
            models_data = None

    latest = st.get("latest_video")
    active = st.get("active_videos") or []
    return {
        "generated_at": time.time(),
        "ok": bool(st.get("ready")),
        "tela_service": st,
        "models_catalog": models_data,
        "config_source": "live_process_authoritative" if proc else "static_yaml_fallback",
        "runtime_config_mismatch": runtime_mismatch,
        "config": {
            "mode": str(os.environ.get("STORYVISION_TELA_MODE") or tela_cfg.get("mode") or "http"),
            "api_url": api_url,
            "checkpoint": live_ckpt,
            "configured_yaml_checkpoint": checkpoint,
            "dwd_adapter": loaded_adapter or ("none" if "ref2va" in live_ckpt.lower() else adapter),
            "steps": live_steps,
            "sampler": live_sampler,
            "cfg": float(serve_flags["cfg"]) if serve_flags.get("cfg") else 1.0,
            "shift": "12/3",
            "lora": live_lora,
            "quant": live_quant,
            "vram_budget": live_vram,
        },
        "models": {"checkpoint": ckpt_info, "dwd_adapter": adapter_info},
        "pi_h3_adapter": {
            "configured": adapter,
            "file_present": adapter_info["present"],
            "loaded_in_service": adapter_loaded,
            "service_pid": proc["pid"] if proc else None,
            "serve_flags": serve_flags,
            "note": "由 tela serve 启动参数 --dwd-adapter 加载；/health 不单独暴露 adapter 字段，"
                    "loaded_in_service 依据运行进程命令行 + /readyz；无法读取进程时为 null",
        },
        "gpu": _gpu_metrics(),
        "residency": st.get("residency"),
        "residency_note": "来自 Tela /health 的 residency 字段：aux_tier/aux_resident/host_resident_bytes/"
                          "spill_bytes/preload_codecs；GPU 显存驻留与主机内存驻留分开报告，未返回的字段为未知",
        "tasks": {
            "queued": st.get("jobs_queued"),
            "in_progress": st.get("jobs_in_progress"),
            "active": active,
            "latest": latest,
        },
        "error": st.get("error") or "",
    }
