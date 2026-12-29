"""StoryVision V14.0-E — 环境优先提示词编译与多参考条件绑定模块。

解决根因审计中发现的四大提示词与参考图污染问题：
1. 人物提示词占满模型注意力 -> 将空间结构、地面材质、生活细节与景深光学放在独立高权重结构槽中；
2. 人物定妆照中的模糊背景污染正式镜头 -> 显式指定 <Picture 1> 为无人物空场景结构参考，<Picture 2> 为人物身份参考并声明“仅继承人物面容与服装，忽略其原始背景”；
3. 中英混杂与泛化词稀释模型注意力 -> 输出纯英文、具体可渲染的建筑/材质/物理描述，禁用 cinematic/8K/ultra detailed 堆砌；
4. 景深策略未进入正/负向提示词 -> 自动注入对应景别的 DofPolicy 光圈焦段与反虚化负向词。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from storyvision.environment.dof_policy import DofPolicy, resolve_dof_policy
from storyvision.environment.models import CameraAngleSpec, SceneEnvironmentSpec

BANNED_VAGUE_BUZZWORDS = (
    "8k",
    "4k ultra",
    "ultra detailed",
    "masterpiece",
    "best quality",
    "hyperrealistic",
    "award winning",
)


@dataclass
class CompiledEnvironmentPrompt:
    mode: str  # "empty_scene_image" | "character_in_scene_image" | "ref2va_video"
    framing_type: str
    dof_policy: dict[str, Any]
    positive_prompt: str
    negative_prompt: str
    reference_binding: list[dict[str, str]]
    environment_token_share: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "framing_type": self.framing_type,
            "dof_policy": self.dof_policy,
            "positive_prompt": self.positive_prompt,
            "negative_prompt": self.negative_prompt,
            "reference_binding": self.reference_binding,
            "environment_token_share": self.environment_token_share,
        }


def _clean_vague_words(text: str) -> str:
    out = text
    for bad in BANNED_VAGUE_BUZZWORDS:
        out = out.replace(bad, "").replace(bad.title(), "").replace(bad.upper(), "")
    return " ".join(out.split())


def compile_empty_scene_prompt(
    spec: SceneEnvironmentSpec,
    *,
    angle: CameraAngleSpec | None = None,
) -> CompiledEnvironmentPrompt:
    """编译「无人物空场景资产」生图提示词：优先锁定建筑结构、透视、材质磨损与生活痕迹。"""
    framing = angle.framing if angle else "establishing"
    dof: DofPolicy = resolve_dof_policy(framing)
    sp = spec.spatial_structure
    mat_clauses = "; ".join(
        f"{m.surface} ({m.material}, {m.wear_and_imperfection})" for m in spec.materials[:4]
    )
    lived_clauses = "; ".join(f"{d.item} at {d.placement}" for d in spec.lived_in_details[:3])
    angle_clause = angle.description_en if angle else f"Eye-level wide establishing view of {spec.location_context}"

    pos = _clean_vague_words(
        f"Documentary architectural location photograph, NO main portrait subject, empty uninhabited foreground and midground. "
        f"{angle_clause} "
        f"Architecture: {sp.architecture_layout}. "
        f"Ground geometry: {sp.ground_geometry}. "
        f"Depth layers: foreground {sp.foreground}; midground {sp.midground}; background {sp.background}. "
        f"Surface textures: {mat_clauses}. "
        f"Lived-in details: {lived_clauses}. "
        f"Lighting: {spec.lighting_physics.key_light}; {', '.join(spec.lighting_physics.practical_lights[:2])}; {spec.lighting_physics.contact_shadow_rule}. "
        f"Optics: {dof.positive_optics_clause}."
    )
    neg = _clean_vague_words(
        f"{dof.negative_blur_clause}, "
        f"close-up portrait, studio backdrop, empty smooth CG box, plastic surfaces, warped perspective, "
        f"gibberish dense neon text, oversaturated HDR, cartoon, anime, 3d render, watermark, subtitle"
    )
    return CompiledEnvironmentPrompt(
        mode="empty_scene_image",
        framing_type=dof.framing_type,
        dof_policy=dof.to_dict(),
        positive_prompt=pos,
        negative_prompt=neg,
        reference_binding=[],
        environment_token_share=1.0,
    )


def compile_character_in_scene_prompt(
    spec: SceneEnvironmentSpec,
    *,
    character_description_en: str,
    character_action_en: str,
    framing_type: str = "medium",
    has_scene_plate: bool = True,
) -> CompiledEnvironmentPrompt:
    """编译「人物融入真实场景」关键帧生图提示词，保证环境占比 >= 60% 并落实接触阴影与景深策略。"""
    dof = resolve_dof_policy(framing_type)
    sp = spec.spatial_structure
    mat_summary = ", ".join(f"{m.material} with {m.wear_and_imperfection}" for m in spec.materials[:3])
    lived_summary = ", ".join(d.item for d in spec.lived_in_details[:3])

    env_part = (
        f"Real-world location: {spec.location_context}, {spec.time_of_day}, {spec.weather}. "
        f"Structured architecture: {sp.architecture_layout}. "
        f"Ground and perspective: {sp.ground_geometry}. "
        f"Lived-in surroundings: {lived_summary}. "
        f"Real textures: {mat_summary}. "
        f"Lighting & shadows: {spec.lighting_physics.key_light}, {spec.lighting_physics.contact_shadow_rule}. "
        f"Optics: {dof.positive_optics_clause}."
    )
    char_part = (
        f"Subject grounded naturally off-center (rule-of-thirds) in {sp.character_zone}, natural three-quarter body stance "
        f"(never stiff dead-center passport pose): {character_description_en}, {character_action_en}. "
        f"Subject face and coat are lit strictly by the surrounding scene light ({spec.lighting_physics.key_light}, "
        f"{spec.lighting_physics.color_temperature}) with motivated side rim-light and clear ground contact shadows."
    )
    pos = _clean_vague_words(f"{env_part} {char_part}")
    neg = _clean_vague_words(
        f"{dof.negative_blur_clause}, "
        f"pasted cutout person, stiff dead-center passport photo pose, staring straight into camera, "
        f"floating feet, missing contact shadow, flat studio front flash lighting on face, "
        f"plastic skin, warped building lines, melting windows, anime, 3d render, watermark"
    )
    env_share = round(len(env_part.split()) / max(1, len(pos.split())), 3)
    bindings = (
        [{"slot": "controlnet_or_init_scene", "role": "empty_scene_spatial_anchor"}] if has_scene_plate else []
    )
    return CompiledEnvironmentPrompt(
        mode="character_in_scene_image",
        framing_type=dof.framing_type,
        dof_policy=dof.to_dict(),
        positive_prompt=pos,
        negative_prompt=neg,
        reference_binding=bindings,
        environment_token_share=env_share,
    )


def compile_ref2va_environment_video_prompt(
    spec: SceneEnvironmentSpec,
    *,
    character_description_en: str,
    action_start_en: str,
    action_process_en: str,
    action_end_en: str,
    framing_type: str = "medium",
    camera_motion_en: str = "steady calibrated tripod with subtle natural breathing",
    has_scene_ref: bool = True,
    has_character_ref: bool = True,
) -> CompiledEnvironmentPrompt:
    """编译 Ref2VA 多参考图视频生成提示词，显式隔离定妆照背景污染并锁定空场景结构。"""
    dof = resolve_dof_policy(framing_type)
    sp = spec.spatial_structure

    bindings: list[dict[str, str]] = []
    if has_scene_ref and has_character_ref:
        ref_clause = (
            "Strictly preserve the exact architectural layout, shopfronts, ground pavement, perspective lines, "
            "and lighting of the empty location in <Picture 1>. Place the person from <Picture 2> into this exact "
            "location, keeping their exact face, hair, and wardrobe while COMPLETELY IGNORING any background from <Picture 2>."
        )
        bindings = [
            {"slot": "<Picture 1>", "role": "empty_scene_spatial_anchor"},
            {"slot": "<Picture 2>", "role": "character_identity_only_ignore_bg"},
        ]
    elif has_scene_ref:
        ref_clause = (
            "Animate <Picture 1> directly while rigidly preserving all background buildings, window geometry, "
            "ground texture, perspective verticals, and lived-in street props without warping or blurring."
        )
        bindings = [{"slot": "<Picture 1>", "role": "grounded_scene_keyframe"}]
    else:
        ref_clause = "Maintain rigid architectural perspective and clear background details throughout the entire shot."

    env_part = (
        f"{ref_clause} "
        f"Environment: {spec.location_context}; {sp.architecture_layout}; {sp.ground_geometry}. "
        f"Framing & camera discipline: locked constant focal length and subject scale from start to end with zero unintended zoom-in or dolly creep; "
        f"all buildings, doorways, signs, and ground markings stay geometrically rigid with zero warping. "
        f"Lighting integration: subject face and clothing receive the exact directional color temperature and ambient bounce of the scene ({spec.lighting_physics.color_temperature}), never flat studio lighting. "
        f"Physics: {spec.lighting_physics.contact_shadow_rule}; {spec.lighting_physics.weather_physics}. "
        f"Optics: {dof.positive_optics_clause}. Camera: {camera_motion_en}."
    )
    char_part = (
        f"Subject (natural off-center rule-of-thirds staging, natural three-quarter posture, continuous physical body/hand motion, never frozen still photo): {character_description_en}. "
        f"Start: {action_start_en}. Action: {action_process_en}. End: {action_end_en}."
        if character_description_en.strip()
        else f"Environmental motion: Start: {action_start_en}. Progression: {action_process_en}. End: {action_end_en}."
    )
    pos = _clean_vague_words(f"{env_part} {char_part}")
    neg = _clean_vague_words(
        f"{dof.negative_blur_clause}, background morphing, melting buildings, sliding ground, "
        f"unintended zoom-in, camera push-in drift, frozen static mannequin pose, dead-center passport cutout, "
        f"floating shoes, sudden bokeh blur, flat studio front flash"
    )
    env_share = round(len(env_part.split()) / max(1, len(pos.split())), 3)
    return CompiledEnvironmentPrompt(
        mode="ref2va_video",
        framing_type=dof.framing_type,
        dof_policy=dof.to_dict(),
        positive_prompt=pos,
        negative_prompt=neg,
        reference_binding=bindings,
        environment_token_share=env_share,
    )
