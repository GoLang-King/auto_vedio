"""Live ComfyUI HTTP API bridge (/prompt, /history, /view, /object_info).

Integrates local ComfyUI workflows (checkpoints, LoRA patches, VAE fixes, LCM
fast samplers) as an optional keyframe accelerator while keeping Tela + pi-H3 1.5
as the immovable primary video & keyframe engine.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

DEFAULT_COMFY_URL = "http://127.0.0.1:8188"
_PROBE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def comfy_url() -> str:
    return (os.environ.get("STORYVISION_COMFYUI_URL") or os.environ.get("COMFY_SERVER") or DEFAULT_COMFY_URL).rstrip("/")


def _http_json(url: str, *, payload: dict | None = None, timeout: float = 15.0) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def release_comfy_vram(base_url: str | None = None, timeout: float = 2.0) -> bool:
    """Politely ask an idle local ComfyUI server to unload cached models and free GPU VRAM for Tela."""
    base = (base_url or comfy_url()).rstrip("/")
    try:
        req = urllib.request.Request(
            f"{base}/free",
            data=json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except Exception:
        return False


def probe_comfy_server(base_url: str | None = None, timeout: float = 2.0, *, use_cache: bool = False) -> dict[str, Any]:
    """Query live local ComfyUI server for installed checkpoints, LoRAs, and VAEs."""
    base = (base_url or comfy_url()).rstrip("/")
    if use_cache and base in _PROBE_CACHE:
        ts, cached = _PROBE_CACHE[base]
        if time.monotonic() - ts < 120.0 and cached.get("reachable"):
            return cached
    info: dict[str, Any] = {
        "url": base,
        "reachable": False,
        "checkpoints": [],
        "loras": [],
        "vaes": [],
    }
    try:
        ck = _http_json(f"{base}/object_info/CheckpointLoaderSimple", timeout=timeout)
        ck_list = ck.get("CheckpointLoaderSimple", {}).get("input", {}).get("required", {}).get("ckpt_name", [[]])[0]
        info["checkpoints"] = list(ck_list) if isinstance(ck_list, list) else []
        info["reachable"] = True
    except Exception:
        return info
    try:
        lo = _http_json(f"{base}/object_info/LoraLoader", timeout=timeout)
        lo_list = lo.get("LoraLoader", {}).get("input", {}).get("required", {}).get("lora_name", [[]])[0]
        info["loras"] = list(lo_list) if isinstance(lo_list, list) else []
    except Exception:
        pass
    try:
        va = _http_json(f"{base}/object_info/VAELoader", timeout=timeout)
        va_list = va.get("VAELoader", {}).get("input", {}).get("required", {}).get("vae_name", [[]])[0]
        info["vaes"] = list(va_list) if isinstance(va_list, list) else []
    except Exception:
        pass
    if info["reachable"]:
        _PROBE_CACHE[base] = (time.monotonic(), info)
    return info


def build_keyframe_workflow(
    prompt: str,
    negative: str = "3D render, low quality, worst quality, blurry, watermark, text, deformed hands, extra fingers",
    *,
    seed: int = 1200,
    width: int = 576,
    height: int = 1024,
    steps: int = 10,
    cfg: float = 2.0,
    sampler: str = "lcm",
    scheduler: str = "sgm_uniform",
    ckpt: str = "DreamShaper8_LCM.safetensors",
    lora: str | None = None,
    lora_strength: float = 0.65,
    clip_skip: int | None = None,
    vae: str | None = None,
    filename_prefix: str = "storyvision/kf",
) -> dict[str, Any]:
    """Build a standard ComfyUI API graph with optional LoRA / CLIP skip / VAE patch."""
    wf: dict[str, Any] = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
    }
    model_ref: list[Any] = ["1", 0]
    clip_ref: list[Any] = ["1", 1]
    if lora:
        wf["2"] = {
            "class_type": "LoraLoader",
            "inputs": {
                "model": model_ref, "clip": clip_ref,
                "lora_name": lora, "strength_model": lora_strength, "strength_clip": lora_strength,
            },
        }
        model_ref, clip_ref = ["2", 0], ["2", 1]
    if clip_skip:
        wf["9"] = {
            "class_type": "CLIPSetLastLayer",
            "inputs": {"clip": clip_ref, "stop_at_clip_layer": -abs(int(clip_skip))},
        }
        clip_ref = ["9", 0]
    wf["3"] = {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": clip_ref}}
    wf["4"] = {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": clip_ref}}
    wf["5"] = {"class_type": "EmptyLatentImage", "inputs": {"width": int(width), "height": int(height), "batch_size": 1}}
    wf["6"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": model_ref, "positive": ["3", 0], "negative": ["4", 0],
            "latent_image": ["5", 0], "seed": int(seed), "steps": int(steps), "cfg": float(cfg),
            "sampler_name": sampler, "scheduler": scheduler, "denoise": 1.0,
        },
    }
    vae_ref: list[Any] = ["1", 2]
    if vae:
        wf["10"] = {"class_type": "VAELoader", "inputs": {"vae_name": vae}}
        vae_ref = ["10", 0]
    wf["7"] = {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": vae_ref}}
    wf["8"] = {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": filename_prefix}}
    return wf


def render_keyframe_via_comfy(
    prompt: str,
    out_path: Path,
    *,
    negative: str = "",
    seed: int = 1200,
    width: int = 1024,
    height: int = 576,
    base_url: str | None = None,
    timeout_s: float = 300.0,
) -> Path:
    """Render a crisp keyframe via local ComfyUI HTTP API.

    Prefers SDXL Base 1.0 + LCM LoRA + sdxl_vae_fp16_fix (8 steps, cfg 1.8, ~6-8s/frame,
    crisp 1024x576 native 16:9 or 576x1024 9:16 with faithful cel/ink/cinema aesthetics),
    falling back to DreamShaper8_LCM or the first available checkpoint.
    """
    base = (base_url or comfy_url()).rstrip("/")
    status = probe_comfy_server(base, timeout=3.0, use_cache=True)
    if not status.get("reachable") or not status.get("checkpoints"):
        raise RuntimeError(f"本地 ComfyUI 服务不可用或无可用模型：{base}")
    ckpts = status["checkpoints"]
    loras = status["loras"]
    vaes = status["vaes"]

    lora: str | None = None
    lora_strength = 0.75
    vae: str | None = None
    if "sd_xl_base_1.0.safetensors" in ckpts and "lcm_lora_sdxl.safetensors" in loras:
        ckpt, steps, cfg, sampler, sched = "sd_xl_base_1.0.safetensors", 8, 1.8, "lcm", "sgm_uniform"
        lora, lora_strength = "lcm_lora_sdxl.safetensors", 0.95
        if "sdxl_vae_fp16_fix.safetensors" in vaes:
            vae = "sdxl_vae_fp16_fix.safetensors"
    elif "DreamShaper8_LCM.safetensors" in ckpts:
        ckpt, steps, cfg, sampler, sched = "DreamShaper8_LCM.safetensors", 10, 2.0, "lcm", "sgm_uniform"
        low = prompt.lower()
        if any(k in low for k in ("ink wash", "watercolor", "cel-shaded", "chinese ink", "水墨")) and "ink_xiakexing.safetensors" in loras:
            lora, lora_strength = "ink_xiakexing.safetensors", 0.65
    elif "dreamshaper_8.safetensors" in ckpts:
        ckpt, steps, cfg, sampler, sched = "dreamshaper_8.safetensors", 22, 6.8, "dpmpp_2m", "karras"
    else:
        ckpt, steps, cfg, sampler, sched = ckpts[0], 20, 6.5, "dpmpp_2m", "karras"

    default_neg = (
        "3D render, CGI, photorealistic, unreal engine, plastic skin, modern clothing, western hat, "
        "baseball cap, blurry, low quality, worst quality, watermark, text, subtitle, signature, logo, "
        "deformed hands, extra fingers, bad anatomy, cropped head, split screen, collage"
    )
    wf = build_keyframe_workflow(
        prompt,
        negative or default_neg,
        seed=seed, width=width, height=height, steps=steps, cfg=cfg,
        sampler=sampler, scheduler=sched, ckpt=ckpt, lora=lora, lora_strength=lora_strength, vae=vae,
    )
    resp = _http_json(f"{base}/prompt", payload={"prompt": wf, "client_id": uuid.uuid4().hex}, timeout=30.0)
    if "error" in resp:
        raise RuntimeError(f"ComfyUI /prompt 错误：{resp['error']}")
    pid = resp["prompt_id"]
    deadline = time.monotonic() + timeout_s
    entry = None
    while time.monotonic() < deadline:
        hist = _http_json(f"{base}/history/{pid}", timeout=20.0)
        if pid in hist:
            item = hist[pid]
            if (item.get("status") or {}).get("status_str") == "error":
                raise RuntimeError(f"ComfyUI 推理出错：{item.get('status')}")
            if item.get("outputs"):
                entry = item
                break
        time.sleep(1.0)
    if not entry:
        raise TimeoutError(f"ComfyUI 任务 {pid} 超时（{timeout_s}s）")
    for node_out in entry["outputs"].values():
        images = node_out.get("images") or []
        if images:
            img = images[0]
            qs = urllib.parse.urlencode({
                "filename": img["filename"],
                "subfolder": img.get("subfolder", ""),
                "type": img.get("type", "output"),
            })
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with urllib.request.urlopen(f"{base}/view?{qs}", timeout=60.0) as r:
                out_path.write_bytes(r.read())
            return out_path
    raise RuntimeError("ComfyUI 未返回图像输出")
