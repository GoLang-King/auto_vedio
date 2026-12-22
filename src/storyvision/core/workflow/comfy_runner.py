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
        "controlnets": [],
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
    try:
        cn = _http_json(f"{base}/object_info/ControlNetLoader", timeout=timeout)
        cn_list = cn.get("ControlNetLoader", {}).get("input", {}).get("required", {}).get("control_net_name", [[]])[0]
        info["controlnets"] = list(cn_list) if isinstance(cn_list, list) else []
    except Exception:
        pass
    if info["reachable"]:
        _PROBE_CACHE[base] = (time.monotonic(), info)
    return info


def upload_image_to_comfy(image_path: Path, base_url: str | None = None, timeout: float = 30.0) -> str:
    """上传本地参考图到 ComfyUI /upload/image，返回服务端文件名（仅作条件输入，不直接进成片）。"""
    base = (base_url or comfy_url()).rstrip("/")
    boundary = f"----StoryVisionBoundary{uuid.uuid4().hex}"
    filename = f"sv_ref_{uuid.uuid4().hex[:8]}_{image_path.name}"
    raw = image_path.read_bytes()
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + raw + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        f"{base}/upload/image",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str(data.get("name") or filename)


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
    reference_image_name: str | None = None,
    denoise: float = 1.0,
    controlnet_name: str | None = None,
    control_strength: float = 0.65,
    filename_prefix: str = "storyvision/kf",
) -> dict[str, Any]:
    """Build a ComfyUI API graph with optional LoRA / VAE / reference image & ControlNet conditioning."""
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
    pos_ref: list[Any] = ["3", 0]
    neg_ref: list[Any] = ["4", 0]
    vae_ref: list[Any] = ["1", 2]
    if vae:
        wf["10"] = {"class_type": "VAELoader", "inputs": {"vae_name": vae}}
        vae_ref = ["10", 0]

    latent_ref: list[Any] = ["5", 0]
    eff_denoise = float(denoise)
    if reference_image_name:
        wf["11"] = {"class_type": "LoadImage", "inputs": {"image": reference_image_name}}
        wf["12"] = {
            "class_type": "ImageScale",
            "inputs": {"image": ["11", 0], "upscale_method": "lanczos", "width": int(width), "height": int(height), "crop": "center"},
        }
        if controlnet_name:
            wf["13"] = {"class_type": "ControlNetLoader", "inputs": {"control_net_name": controlnet_name}}
            wf["14"] = {"class_type": "Canny", "inputs": {"image": ["12", 0], "low_threshold": 0.15, "high_threshold": 0.45}}
            wf["15"] = {
                "class_type": "ControlNetApplyAdvanced",
                "inputs": {
                    "positive": pos_ref, "negative": neg_ref, "control_net": ["13", 0], "image": ["14", 0],
                    "strength": float(control_strength), "start_percent": 0.0, "end_percent": 0.85,
                },
            }
            pos_ref, neg_ref = ["15", 0], ["15", 1]
            wf["5"] = {"class_type": "EmptyLatentImage", "inputs": {"width": int(width), "height": int(height), "batch_size": 1}}
        else:
            # 无 ControlNet 权重时采用参考图潜空间条件（denoise < 1.0），锚定构图与色调同时保持原创重绘
            wf["5"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["12", 0], "vae": vae_ref}}
            eff_denoise = min(0.82, max(0.55, eff_denoise if eff_denoise < 1.0 else 0.72))
    else:
        wf["5"] = {"class_type": "EmptyLatentImage", "inputs": {"width": int(width), "height": int(height), "batch_size": 1}}

    wf["6"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": model_ref, "positive": pos_ref, "negative": neg_ref,
            "latent_image": latent_ref, "seed": int(seed), "steps": int(steps), "cfg": float(cfg),
            "sampler_name": sampler, "scheduler": scheduler, "denoise": eff_denoise,
        },
    }
    wf["7"] = {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": vae_ref}}
    wf["8"] = {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": filename_prefix}}
    return wf


def _style_negative_prompt(prompt: str, style: str = "auto") -> str:
    """按画风严格隔离负向提示词，绝不把 photorealistic 误写入真人负向词。"""
    st = (style or "auto").strip().lower()
    low = (prompt or "").lower()
    if st == "auto":
        if any(k in low for k in ("anime", "2d", "cel", "hand-drawn", "watercolor", "ink wash", "水墨", "手绘", "动画")):
            st = "anime_2d"
        elif any(k in low for k in ("landscape", "mountain", "ocean", "forest", "lake", "meadow", "aerial", "nature", "sunrise", "sunset", "风景", "山脉", "海洋", "森林", "湖泊", "草原", "航拍")):
            st = "landscape"
        elif any(k in low for k in ("art film", "kodak", "overcast", "observational", "文艺", "胶片")):
            st = "art_film"
        else:
            st = "urban_live"
    if st == "landscape":
        return (
            "anime, cartoon, 3d render, CGI, artificial HDR, oversaturated, neon colors, plastic foliage, "
            "over-sharpened, lens flare, fake vignette, people, text, watermark, subtitle, blurry, lowres"
        )
    if st == "anime_2d":
        return (
            "3d render, CGI, photorealistic, live action, glossy plastic, airbrushed gradient, "
            "blurry, low quality, worst quality, watermark, text, subtitle, signature, logo, "
            "deformed hands, extra fingers, bad anatomy, split screen, collage"
        )
    if st == "art_film":
        return (
            "anime, cartoon, 3d render, CGI, plastic skin, commercial advertisement, bright studio light, "
            "HDR, oversharpened, oversaturated, glamour lighting, blurry, low quality, watermark, text, "
            "subtitle, deformed hands, extra fingers, bad anatomy"
        )
    return (
        "anime, cartoon, 3d render, CGI, plastic skin, airbrushed, beauty filter, studio commercial lighting, "
        "oversaturated, HDR, blurry, low quality, worst quality, watermark, text, subtitle, "
        "deformed hands, extra fingers, bad anatomy, split screen, collage"
    )


def render_keyframe_via_comfy(
    prompt: str,
    out_path: Path,
    *,
    negative: str = "",
    seed: int = 1200,
    width: int = 1280,
    height: int = 704,
    quality: str = "hd",
    style: str = "auto",
    reference_image: Path | None = None,
    denoise: float = 0.72,
    use_controlnet: bool = False,
    control_strength: float = 0.55,
    base_url: str | None = None,
    timeout_s: float = 300.0,
) -> Path:
    """Render a crisp keyframe via local ComfyUI HTTP API with cross-process GPU locking.

    - quality='hd' (default): SDXL Base 1.0 + sdxl_vae_fp16_fix (24 steps, DPM++ 2M Karras,
      CFG 6.5, native 1280x704 / 704x1280) — cinema-grade live action & hand-drawn 2D quality.
    - quality='preview': SDXL Base 1.0 + LCM LoRA (8 steps, cfg 1.8) for fast draft previews.
    """
    from storyvision.visual_quality.gpu_lock import acquire_gpu_lock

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
    if "sd_xl_base_1.0.safetensors" in ckpts:
        if "sdxl_vae_fp16_fix.safetensors" in vaes:
            vae = "sdxl_vae_fp16_fix.safetensors"
        if quality == "preview" and "lcm_lora_sdxl.safetensors" in loras:
            ckpt, steps, cfg, sampler, sched = "sd_xl_base_1.0.safetensors", 8, 1.8, "lcm", "sgm_uniform"
            lora, lora_strength = "lcm_lora_sdxl.safetensors", 0.95
        else:
            ckpt, steps, cfg, sampler, sched = "sd_xl_base_1.0.safetensors", 24, 6.5, "dpmpp_2m", "karras"
    elif "DreamShaper8_LCM.safetensors" in ckpts:
        ckpt, steps, cfg, sampler, sched = "DreamShaper8_LCM.safetensors", 10, 2.0, "lcm", "sgm_uniform"
        low = prompt.lower()
        if any(k in low for k in ("ink wash", "watercolor", "cel-shaded", "chinese ink", "水墨")) and "ink_xiakexing.safetensors" in loras:
            lora, lora_strength = "ink_xiakexing.safetensors", 0.65
    elif "dreamshaper_8.safetensors" in ckpts:
        ckpt, steps, cfg, sampler, sched = "dreamshaper_8.safetensors", 22, 6.8, "dpmpp_2m", "karras"
    else:
        ckpt, steps, cfg, sampler, sched = ckpts[0], 20, 6.5, "dpmpp_2m", "karras"

    default_neg = _style_negative_prompt(prompt, style=style)
    ref_name: str | None = None
    cn_name: str | None = None
    if reference_image is not None and Path(reference_image).is_file():
        ref_name = upload_image_to_comfy(Path(reference_image), base_url=base, timeout=30.0)
        if use_controlnet:
            cns = status.get("controlnets") or []
            # 严格校验架构兼容性：仅当使用 SDXL 基座时加载 SDXL ControlNet 权重
            if "xl" in ckpt.lower():
                sdxl_cns = [c for c in cns if "sdxl" in c.lower() or "xl" in c.lower()]
                if sdxl_cns:
                    cn_name = sdxl_cns[0]
            elif cns:
                cn_name = cns[0]
    wf = build_keyframe_workflow(
        prompt,
        negative or default_neg,
        seed=seed, width=width, height=height, steps=steps, cfg=cfg,
        sampler=sampler, scheduler=sched, ckpt=ckpt, lora=lora, lora_strength=lora_strength, vae=vae,
        reference_image_name=ref_name, denoise=denoise if (ref_name and not cn_name) else 1.0,
        controlnet_name=cn_name, control_strength=control_strength,
    )
    with acquire_gpu_lock(
        f"comfy-kf:{out_path.stem}",
        timeout_s=timeout_s,
        min_free_mib=4200,
        auto_release_services=True,
    ):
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
                release_comfy_vram(base, timeout=5.0)
                return out_path
    raise RuntimeError("ComfyUI 未返回图像输出")
