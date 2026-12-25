"""StoryVision V12.0 三类电影级视频生成策略与本地/云端可扩展 Provider 抽象。

原则：
1. 不同视觉类型（真人写实电影 / 二维手绘动画 / 高真实感自然风景）使用各自经过真实 A/B
   验证的生图、视频推理、参考条件与后期增强策略，绝不一套参数通吃。
2. 提供清晰的 RemoteVideoProvider 协议与显式开关（默认关闭），用户可自主配置自有云端
   Endpoint；系统绝不擅自调用付费 API、产生费用或外传用户私有素材。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class ProductionStrategy:
    strategy_id: str
    label_zh: str
    keyframe_engine: str
    video_engine: str
    checkpoint: str
    lora: str
    steps: int
    quant: tuple[str, ...]
    native_wh: tuple[int, int]
    upscale_style: str
    color_pipeline: str
    positive_grammar: str
    negative_grammar: str
    allow_face_restore: bool
    recommended_shot_s: tuple[float, float]
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "label_zh": self.label_zh,
            "keyframe_engine": self.keyframe_engine,
            "video_engine": self.video_engine,
            "checkpoint": self.checkpoint,
            "lora": self.lora,
            "steps": self.steps,
            "quant": list(self.quant),
            "native_wh": list(self.native_wh),
            "upscale_style": self.upscale_style,
            "color_pipeline": self.color_pipeline,
            "positive_grammar": self.positive_grammar,
            "negative_grammar": self.negative_grammar,
            "allow_face_restore": self.allow_face_restore,
            "recommended_shot_s": list(self.recommended_shot_s),
            "notes": self.notes,
        }


STRATEGIES_V12: dict[str, ProductionStrategy] = {
    "realistic_cinema": ProductionStrategy(
        strategy_id="realistic_cinema",
        label_zh="真人写实电影策略（都市写实 / 真人文艺）",
        keyframe_engine="comfyui_sdxl_1_0_controlnet",
        video_engine="tela_ref2va_int4",
        checkpoint="minimax-h3-ref2va-int4.safetensors",
        lora="pika_h3_flex_ref2va_v1_bf16.safetensors:1.0:branch",
        steps=6,
        quant=("dit=w4a8", "text=w4a8", "vae-video-dec=int8"),
        native_wh=(864, 480),
        upscale_style="urban_live",
        color_pipeline="bt709_filmic_preserve_skin_and_shadow",
        positive_grammar=(
            "35mm cinema photography, natural skin pores and fabric weave, motivated practical lighting, "
            "subtle micro-expressions, grounded eye-line continuity, authentic depth of field"
        ),
        negative_grammar=(
            "plastic beauty filter, anime eyes, waxy skin, dead stare, extra fingers, "
            "warped jaw, oversharpened HDR halo, cartoon outlines, watermark"
        ),
        allow_face_restore=True,
        recommended_shot_s=(3.0, 5.2),
        notes="支持多参考图 <Picture 1> 人物定妆照 + <Picture 2> 场景锚点；文艺片可切 upscale_style=art_film 保留胶片暗部。",
    ),
    "handdrawn_anime": ProductionStrategy(
        strategy_id="handdrawn_anime",
        label_zh="二维手绘动画策略",
        keyframe_engine="comfyui_sdxl_2d_handdrawn",
        video_engine="tela_ref2va_int4",
        checkpoint="minimax-h3-ref2va-int4.safetensors",
        lora="pika_h3_flex_ref2va_v1_bf16.safetensors:1.0:branch",
        steps=6,
        quant=("dit=w4a8", "text=w4a8", "vae-video-dec=int8"),
        native_wh=(864, 480),
        upscale_style="anime_2d",
        color_pipeline="bt709_clean_cel_paper_grain",
        positive_grammar=(
            "hand-drawn 2D theatrical anime key animation, expressive ink linework, subtle watercolor paper grain, "
            "coherent cel shading, imaginative visual metaphor transitions, restrained color harmony"
        ),
        negative_grammar=(
            "3D CGI render, photorealistic human skin, Unreal Engine plastic gloss, "
            "muddy blurry lineart, frame flicker, watermark"
        ),
        allow_face_restore=False,
        recommended_shot_s=(2.0, 4.5),
        notes="严格禁止套用真人面部修复模型；超分采用 realesr-animevideov3 保护手绘线条。",
    ),
    "natural_landscape": ProductionStrategy(
        strategy_id="natural_landscape",
        label_zh="高真实感自然风景策略",
        keyframe_engine="comfyui_sdxl_landscape_optics",
        video_engine="tela_ref2va_int4",
        checkpoint="minimax-h3-ref2va-int4.safetensors",
        lora="pika_h3_flex_ref2va_v1_bf16.safetensors:1.0:branch",
        steps=6,
        quant=("dit=w4a8", "text=w4a8", "vae-video-dec=int8"),
        native_wh=(864, 480),
        upscale_style="landscape",
        color_pipeline="bt709_natural_dynamic_range",
        positive_grammar=(
            "documentary nature cinematography, true aerial perspective haze, coherent wind-driven foliage and cloud drift, "
            "physically accurate water ripples and specular reflections, calibrated tripod or slow dolly inertia"
        ),
        negative_grammar=(
            "game CGI terrain, neon oversaturated HDR, artificial sharpening halos, "
            "warped mountain geometry, static frozen water, face restore artifacts"
        ),
        allow_face_restore=False,
        recommended_shot_s=(4.0, 5.5),
        notes="严格禁止人脸修复、口型同步和过度 HDR；优先保护空气感与真实曝光过渡。",
    ),
}


def resolve_strategy(style_hint: str) -> ProductionStrategy:
    low = (style_hint or "").lower()
    if any(k in low for k in ("anime", "2d", "二维", "动画", "手绘")):
        return STRATEGIES_V12["handdrawn_anime"]
    if any(k in low for k in ("landscape", "nature", "风景", "自然", "山", "海", "森林", "草原")):
        return STRATEGIES_V12["natural_landscape"]
    return STRATEGIES_V12["realistic_cinema"]


@runtime_checkable
class RemoteVideoProvider(Protocol):
    """可扩展云端视频生成 Provider 协议（默认关闭，须用户显式授权与配置）。"""

    provider_id: str
    requires_explicit_user_consent: bool

    def is_configured(self) -> bool: ...
    def estimate_cost(self, duration_s: float, resolution: str) -> dict[str, Any]: ...
    def submit_job(self, payload: dict[str, Any], *, user_confirmed_upload: bool = False) -> dict[str, Any]: ...


@dataclass
class ExecutionRoutingDecision:
    mode: str  # local | remote
    strategy: ProductionStrategy
    provider_id: str
    user_consent_required: bool = False
    reason: str = ""
    hardware_limits: dict[str, Any] = field(default_factory=lambda: {
        "gpu_vram_gb": 8,
        "host_ram_gb": 23,
        "local_ref2va_validated": True,
        "local_4k_method": "native_hd_plus_tiled_ai_upscale",
    })

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "strategy": self.strategy.to_dict(),
            "provider_id": self.provider_id,
            "user_consent_required": self.user_consent_required,
            "reason": self.reason,
            "hardware_limits": self.hardware_limits,
        }


def decide_execution_route(
    style_hint: str,
    *,
    requested_mode: str = "local",
    remote_provider_id: str = "",
    user_confirmed_remote: bool = False,
) -> ExecutionRoutingDecision:
    strat = resolve_strategy(style_hint)
    if requested_mode == "remote":
        if not user_confirmed_remote or not remote_provider_id:
            return ExecutionRoutingDecision(
                mode="local",
                strategy=strat,
                provider_id="local_tela_ref2va",
                user_consent_required=True,
                reason="未获得用户显式付费/上传授权或未配置云端 Provider，已安全保持本地推理（绝不擅自调用付费 API）",
            )
        return ExecutionRoutingDecision(
            mode="remote",
            strategy=strat,
            provider_id=remote_provider_id,
            user_consent_required=False,
            reason=f"用户已显式选择云端 Provider: {remote_provider_id}",
        )
    return ExecutionRoutingDecision(
        mode="local",
        strategy=strat,
        provider_id="local_tela_ref2va",
        reason="使用本机经实测验证的 Tela Ref2VA INT4 + Pika H3 Flex (:branch) 本地推理策略",
    )
