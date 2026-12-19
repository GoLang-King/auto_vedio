"""借鉴 ComfyUI 工作流预设与视觉理解/画面增强补丁管线。

不改动 Tela + pi-H3 1.5 主渲染引擎，通过两层可组合补丁增强画质与一致性：
1. 条件与视觉理解补丁（注入导演分析与首帧/视频提示词，控制画风与一致性）；
2. 画面后处理补丁（导出阶段通过真实 FFmpeg 滤镜链应用微锐化、胶片颗粒、暗角与色彩分级）。
"""
from __future__ import annotations

import os
import urllib.error
import urllib.request
from typing import Any

WORKFLOW_PRESETS: dict[str, dict[str, Any]] = {
    "none": {
        "id": "none",
        "name": "标准默认（无额外视觉补丁）",
        "description": "保持 Tela + pi-H3 1.5 原生输出，不做额外风格滤镜叠加。",
        "prompt_boost": "",
        "ffmpeg_filter": "",
        "default_patches": [],
    },
    "cinema_film": {
        "id": "cinema_film",
        "name": "电影胶片工作流（35mm 颗粒 + 柔暗角）",
        "description": "强化真实光学景深、实用光源层次与 35mm 胶片细颗粒质感。",
        "prompt_boost": "35mm anamorphic cinema look, natural film halation, motivated practical light, fine organic grain, no plastic skin",
        "ffmpeg_filter": "unsharp=3:3:0.30:3:3:0.0,noise=alls=4:allf=t+u,vignette=PI/7",
        "default_patches": ["vlm_continuity_lock", "film_grain"],
    },
    "anime_cel": {
        "id": "anime_cel",
        "name": "手绘动画工作流（清晰墨线 + 纸纹赛璐璐）",
        "description": "强化二维手绘墨线轮廓、平涂柔和晕染与复古纸纹，抑制 3D 塑料高光。",
        "prompt_boost": "hand-drawn 2D cel animation, crisp ink linework, painted watercolor background, subtle paper grain, no 3D CGI plastic sheen",
        "ffmpeg_filter": "unsharp=5:5:0.45:5:5:0.0,eq=saturation=1.06:contrast=1.03",
        "default_patches": ["vlm_continuity_lock", "edge_sharpen"],
    },
    "noir_suspense": {
        "id": "noir_suspense",
        "name": "悬疑冷调工作流（高对比 + 暗部压深）",
        "description": "压低无关饱和度，突出单点暖光与冷青暗部，增强悬疑氛围。",
        "prompt_boost": "cinematic noir suspense, high-contrast directional shadow, slate-blue darks with warm practical key light, atmospheric depth",
        "ffmpeg_filter": "eq=contrast=1.08:saturation=0.88:brightness=-0.02,colorbalance=bs=0.025:rs=-0.015,vignette=PI/6",
        "default_patches": ["vlm_continuity_lock"],
    },
    "portrait_detail": {
        "id": "portrait_detail",
        "name": "人物神态精修工作流（眼神高光 + 细节锐化）",
        "description": "增强人物面部微表情、眼神反光与织物材质细节，减少平滑糊感。",
        "prompt_boost": "crisp catchlights in eyes, detailed natural cloth texture, expressive subtle micro-expressions, stable facial anatomy",
        "ffmpeg_filter": "unsharp=5:5:0.40:5:5:0.0,eq=contrast=1.04",
        "default_patches": ["vlm_continuity_lock", "edge_sharpen"],
    },
}

VISUAL_PATCHES: dict[str, dict[str, Any]] = {
    "vlm_continuity_lock": {
        "id": "vlm_continuity_lock",
        "name": "视觉理解风格锁定补丁",
        "description": "将参考片 VLM 提取的媒介、光影与调色特征自动锚定到每一镜，减少跨镜漂移。",
        "prompt_boost": "strictly maintain visual continuity of lighting direction, color script and texture across shots",
        "ffmpeg_filter": "",
    },
    "edge_sharpen": {
        "id": "edge_sharpen",
        "name": "细节微锐化补丁",
        "description": "轻度非锐化掩模增强轮廓与纹理清晰度，避免过锐振铃。",
        "prompt_boost": "",
        "ffmpeg_filter": "unsharp=5:5:0.35:5:5:0.0",
    },
    "film_grain": {
        "id": "film_grain",
        "name": "胶片微粒与暗角补丁",
        "description": "添加细微时间动态颗粒与温和暗角，统一画面质感。",
        "prompt_boost": "",
        "ffmpeg_filter": "noise=alls=3:allf=t+u,vignette=PI/7",
    },
    "color_punch": {
        "id": "color_punch",
        "name": "电影色彩对比增强补丁",
        "description": "适度提升明暗对比与色彩通透感。",
        "prompt_boost": "",
        "ffmpeg_filter": "eq=contrast=1.05:saturation=1.07",
    },
}


def normalize_preset(preset_id: str | None) -> str:
    pid = (preset_id or "none").strip()
    return pid if pid in WORKFLOW_PRESETS else "none"


def normalize_patches(patch_ids: list[str] | None) -> list[str]:
    out: list[str] = []
    for pid in patch_ids or []:
        key = str(pid).strip()
        if key in VISUAL_PATCHES and key not in out:
            out.append(key)
    return out


def compile_patch_prompt(preset_id: str | None, patch_ids: list[str] | None = None) -> str:
    """将工作流预设与视觉补丁编译为可追加到提示词的统一指令。"""
    preset = WORKFLOW_PRESETS[normalize_preset(preset_id)]
    parts: list[str] = []
    if preset["prompt_boost"]:
        parts.append(preset["prompt_boost"])
    for pid in normalize_patches(patch_ids):
        boost = VISUAL_PATCHES[pid]["prompt_boost"]
        if boost and boost not in parts:
            parts.append(boost)
    return "; ".join(parts)


def compile_patch_ffmpeg_filter(preset_id: str | None, patch_ids: list[str] | None = None) -> str:
    """将工作流预设与视觉补丁编译为去重、安全的 FFmpeg 滤镜链。"""
    preset = WORKFLOW_PRESETS[normalize_preset(preset_id)]
    filters: list[str] = []
    seen_heads: set[str] = set()

    def _add(expr: str) -> None:
        for chunk in (expr or "").split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            head = chunk.split("=", 1)[0]
            if head in seen_heads:
                continue
            seen_heads.add(head)
            filters.append(chunk)

    _add(preset["ffmpeg_filter"])
    for pid in normalize_patches(patch_ids):
        _add(VISUAL_PATCHES[pid]["ffmpeg_filter"])
    return ",".join(filters)


def probe_comfyui_bridge() -> dict[str, Any]:
    """探测可选本地 ComfyUI 服务（版本与视觉/视频/补丁节点），并返回内建工作流预设与视觉补丁目录。"""
    import json

    url = os.getenv("STORYVISION_COMFYUI_URL", "http://127.0.0.1:8188").strip().rstrip("/")
    bridge: dict[str, Any] = {"url": url, "available": False, "status": "not_running", "version": "", "vision_nodes": []}
    if url:
        try:
            req = urllib.request.Request(f"{url}/system_stats", headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                if resp.status == 200:
                    stats = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    ver = str((stats.get("system") or {}).get("comfyui_version") or "")
                    bridge.update(available=True, status="ready", version=ver)
            if bridge["available"]:
                req2 = urllib.request.Request(f"{url}/object_info", headers={"Accept": "application/json"})
                with urllib.request.urlopen(req2, timeout=2.5) as resp2:
                    if resp2.status == 200:
                        info = json.loads(resp2.read().decode("utf-8", errors="ignore"))
                        bridge["total_nodes"] = len(info)
                        picks = [
                            k for k in info
                            if k in {
                                "CLIPVisionEncode", "CLIPVisionLoader", "TomePatchModel",
                                "ReplaceVideoLatentFrames", "ControlNetApplyAdvanced",
                                "ImageUpscaleWithModel", "InpaintModelConditioning", "Canny",
                            }
                        ]
                        bridge["vision_nodes"] = sorted(picks)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            pass
    return {
        "comfyui_bridge": bridge,
        "presets": list(WORKFLOW_PRESETS.values()),
        "patches": list(VISUAL_PATCHES.values()),
    }
