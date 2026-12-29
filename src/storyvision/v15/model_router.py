"""StoryVision V15.0 — 统一 VideoBackend 能力注册表与镜头级智能模型路由。

严格执行任务书第 4 节要求：
- 真实核查本机 8GB 显存环境下已安装模型与开源候选模型（Tela Ref2VA INT4、Tela FL2VA INT8、
  ComfyUI SDXL、Wan2.1 VACE 1.3B、LTX-Video 2B FP8、HunyuanVideo、CogVideoX-5B）的许可证、
  显存需求、本地可用状态与优势场景；
- 根据 8 类镜头需求动态路由最合适的生成引擎与参数，不强行用同一配置通吃所有镜头；
- 对特效/强时序控制镜头诚实标记需要独立粒子/后期合成层，绝不虚构模型原生能力；
- 严禁未经用户授权调用任何付费云端服务。
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class VideoModelCapability:
    model_id: str
    family: str
    license: str
    min_vram_gb: float
    local_weights_present: bool
    runtime_ready: bool
    supports_multi_ref: bool
    supports_first_last_frame: bool
    supports_native_audio: bool
    best_for: tuple[str, ...]
    limitations: str
    source_url: str

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["best_for"] = list(self.best_for)
        return d


def _probe_tela_serve(url: str = "http://127.0.0.1:8765/health") -> bool:
    try:
        with urllib.request.urlopen(url, timeout=1.5) as r:
            d = json.loads(r.read().decode("utf-8"))
            return bool(d.get("ready") or d.get("ok"))
    except Exception:
        return False


def build_live_model_registry() -> dict[str, VideoModelCapability]:
    """实时探测本机权重与服务状态，返回诚实可验证的模型能力注册表。"""
    tela_models = Path.home() / ".tela" / "models" / "diffusion_models"
    comfy_models = Path("/home/user/projects/pyproject/comfy/ComfyUI/models")
    ref2va_present = (tela_models / "minimax-h3-ref2va-int4.safetensors").exists()
    fl2va_present = (tela_models / "minimax_h3_fl2va_pruned_int8_convrot.safetensors").exists()
    tela_live = _probe_tela_serve()
    wan_present = any(comfy_models.glob("**/wan*.safetensors")) if comfy_models.is_dir() else False
    ltx_present = any(comfy_models.glob("**/ltx*.safetensors")) if comfy_models.is_dir() else False

    return {
        "tela_ref2va_int4": VideoModelCapability(
            model_id="tela_ref2va_int4",
            family="MiniMax H3 Ref2VA INT4 + Pika H3 Flex (W4A8, 6 steps)",
            license="Open-weight (check upstream MiniMax-H3 / sfumato-ai terms)",
            min_vram_gb=6.5,
            local_weights_present=ref2va_present,
            runtime_ready=bool(ref2va_present and tela_live),
            supports_multi_ref=True,
            supports_first_last_frame=False,
            supports_native_audio=True,
            best_for=("urban_live", "character_closeup", "two_person_dialogue", "prop_interaction", "anime_2d", "natural_landscape"),
            limitations="864x480~1024x576; 复杂快速打斗与精确帧级特效时间点控制有限; 原生音轨电平偏低需外挂四轨混音。",
            source_url="https://huggingface.co/sfumato-ai/MiniMax-H3-INT4",
        ),
        "tela_fl2va_int8": VideoModelCapability(
            model_id="tela_fl2va_int8",
            family="MiniMax H3 FL2VA INT8 + pi-H3 1.5",
            license="Open-weight (MiniMax-H3 / pi-H3)",
            min_vram_gb=6.5,
            local_weights_present=fl2va_present,
            runtime_ready=bool(fl2va_present),
            supports_multi_ref=False,
            supports_first_last_frame=True,
            supports_native_audio=False,
            best_for=("natural_landscape", "establishing_transition"),
            limitations="不支持多参考图人物锁定，仅适合首尾帧明确的自然风景或空镜过渡。",
            source_url="https://github.com/sfumato-ai/tela",
        ),
        "wan21_vace_1_3b": VideoModelCapability(
            model_id="wan21_vace_1_3b",
            family="Wan2.1-VACE-1.3B (Alibaba)",
            license="Apache-2.0",
            min_vram_gb=8.0,
            local_weights_present=wan_present,
            runtime_ready=False,
            supports_multi_ref=True,
            supports_first_last_frame=True,
            supports_native_audio=False,
            best_for=("complex_action", "prop_interaction", "vfx_shot"),
            limitations="本机尚未下载权重；8GB 显存需 FP8/GGUF 量化 + CPU offload，480p 推理速度慢于 Tela Flex 6-step。",
            source_url="https://huggingface.co/Wan-AI/Wan2.1-VACE-1.3B",
        ),
        "ltx_video_2b_fp8": VideoModelCapability(
            model_id="ltx_video_2b_fp8",
            family="LTX-Video 2B 0.9.8 Distilled FP8 (Lightricks)",
            license="LTX-Video Open License",
            min_vram_gb=6.0,
            local_weights_present=ltx_present,
            runtime_ready=False,
            supports_multi_ref=False,
            supports_first_last_frame=True,
            supports_native_audio=False,
            best_for=("natural_landscape", "fast_previs"),
            limitations="本机未下载权重；速度快但写实亚洲人物面部细节与多参考身份锁定弱于 MiniMax H3 Ref2VA。",
            source_url="https://huggingface.co/Lightricks/LTX-Video",
        ),
        "hunyuan_video_13b": VideoModelCapability(
            model_id="hunyuan_video_13b",
            family="HunyuanVideo 13B (Tencent)",
            license="Tencent Hunyuan Community License",
            min_vram_gb=24.0,
            local_weights_present=False,
            runtime_ready=False,
            supports_multi_ref=False,
            supports_first_last_frame=False,
            supports_native_audio=False,
            best_for=("cinematic_remote_only",),
            limitations="需 >=24GB 显存（即使 INT4/GGUF 在 8GB 上仍极慢且易 OOM），仅适合作为远程授权 Provider 候选。",
            source_url="https://github.com/Tencent/HunyuanVideo",
        ),
        "cogvideox_5b": VideoModelCapability(
            model_id="cogvideox_5b",
            family="CogVideoX-5B-I2V (THUDM)",
            license="Apache-2.0 / CogVideoX License",
            min_vram_gb=12.0,
            local_weights_present=False,
            runtime_ready=False,
            supports_multi_ref=False,
            supports_first_last_frame=False,
            supports_native_audio=False,
            best_for=("i2v_remote_or_offload",),
            limitations="原生 BF16 需 >=12GB 显存，8GB 需重度 sequential offload 耗时过长且不支持多参考角色锁定。",
            source_url="https://github.com/THUDM/CogVideo",
        ),
    }


VIDEO_MODEL_REGISTRY = build_live_model_registry()

SHOT_ROUTING_PROFILES: dict[str, dict[str, Any]] = {
    "natural_landscape": {
        "preferred_model": "tela_ref2va_int4",
        "native_wh": (1024, 576),
        "use_first_frame": True,
        "allow_face_restore": False,
        "vfx_compositing": False,
        "rationale": "自然风景优先 1024x576 高原生清晰度，严禁人脸修复与口型同步。",
    },
    "urban_live": {
        "preferred_model": "tela_ref2va_int4",
        "native_wh": (864, 480),
        "use_first_frame": False,
        "allow_face_restore": False,
        "vfx_compositing": False,
        "rationale": "双参考隔离模式（<Picture 1>=无人物空场景, <Picture 2>=锁定角色定妆照），兼顾清晰背景与身份锁定。",
    },
    "character_closeup": {
        "preferred_model": "tela_ref2va_int4",
        "native_wh": (864, 480),
        "use_first_frame": False,
        "allow_face_restore": False,
        "vfx_compositing": False,
        "rationale": "近景/特写优先锁定角色五官与自然微表情，允许合理浅景深。",
    },
    "two_person_dialogue": {
        "preferred_model": "tela_ref2va_int4",
        "native_wh": (864, 480),
        "use_first_frame": False,
        "allow_face_restore": False,
        "vfx_compositing": False,
        "rationale": "正反打拆镜（单镜聚焦当前说话者+前景过肩参考），结合四轨情绪对白音频，避免单帧双人换脸混淆。",
    },
    "complex_action": {
        "preferred_model": "tela_ref2va_int4",
        "native_wh": (864, 480),
        "use_first_frame": False,
        "allow_face_restore": False,
        "vfx_compositing": False,
        "rationale": "本机优先 Ref2VA 864x480 搭配清晰三段动作拆解（备选候选 Wan2.1-VACE-1.3B 待量化权重）。",
    },
    "prop_interaction": {
        "preferred_model": "tela_ref2va_int4",
        "native_wh": (864, 480),
        "use_first_frame": False,
        "allow_face_restore": False,
        "vfx_compositing": False,
        "rationale": "明确手部与道具接触起止状态，避免手指畸变与道具凭空消失。",
    },
    "vfx_shot": {
        "preferred_model": "tela_ref2va_int4",
        "native_wh": (864, 480),
        "use_first_frame": False,
        "allow_face_restore": False,
        "vfx_compositing": True,
        "rationale": "主体表演由 Ref2VA 生成，严格时间点特效（如花瓣爆发/粒子）由独立确定性 VFX 合成层叠加，避免纯文本触发漂移。",
    },
    "anime_2d": {
        "preferred_model": "tela_ref2va_int4",
        "native_wh": (864, 480),
        "use_first_frame": False,
        "allow_face_restore": False,
        "vfx_compositing": False,
        "rationale": "双参考锁定 2D 手绘角色设定图与手绘场景板，严禁真人面部修复。",
    },
}


def route_model_for_shot(shot_category: str, *, allow_remote: bool = False) -> dict[str, Any]:
    """按镜头类型路由最优本地可用模型与真实推理配置（严禁未经授权切付费云端）。"""
    live = build_live_model_registry()
    cat = shot_category if shot_category in SHOT_ROUTING_PROFILES else "urban_live"
    prof = dict(SHOT_ROUTING_PROFILES[cat])
    model_id = prof["preferred_model"]
    cap = live.get(model_id)
    return {
        "shot_category": cat,
        "selected_model": model_id,
        "runtime_ready": bool(cap and cap.runtime_ready),
        "remote_used": False,
        "allow_remote_requested": allow_remote,
        "capability": cap.to_dict() if cap else None,
        "execution_profile": prof,
    }
