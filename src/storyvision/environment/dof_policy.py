"""StoryVision V14.0-E — 摄影景深与背景虚化治理策略模块。

严格执行任务书第六节要求：
- 针对 8 类典型影视镜头分别制定真实光学景深方案（光圈 f-stop、焦段、对焦平面、背景清晰度下限）。
- 明确区分「合理的光学浅景深」与「模型无法生成环境细节造成的糊团/色块」。
- 绝不强制所有画面一刀切全景深或过度锐化，也绝不允许用背景虚化掩盖环境缺陷。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

ShotFramingType = Literal[
    "establishing",
    "full_body",
    "medium",
    "two_shot_dialogue",
    "medium_closeup",
    "emotional_closeup",
    "environmental_narrative",
    "natural_landscape",
]


@dataclass(frozen=True)
class DofPolicy:
    framing_type: ShotFramingType
    label_zh: str
    aperture_fstop: str
    recommended_lens_mm: tuple[int, int]
    focus_plane: str
    background_readability: str
    min_bg_to_fg_sharpness_ratio: float
    max_flat_blob_ratio: float
    positive_optics_clause: str
    negative_blur_clause: str
    allow_shallow_bokeh: bool

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["recommended_lens_mm"] = list(self.recommended_lens_mm)
        return d


DOF_POLICIES: dict[ShotFramingType, DofPolicy] = {
    "establishing": DofPolicy(
        framing_type="establishing",
        label_zh="环境建立镜头",
        aperture_fstop="f/8 - f/11",
        recommended_lens_mm=(24, 35),
        focus_plane="hyperfocal midground to far architecture",
        background_readability="sharp architectural structure, windows, road markings, and distant horizon",
        min_bg_to_fg_sharpness_ratio=0.55,
        max_flat_blob_ratio=0.22,
        positive_optics_clause=(
            "deep focus cinema lens 28mm at f/9, crisp architectural perspective from foreground pavement "
            "to far buildings, every window frame and street detail clearly resolved"
        ),
        negative_blur_clause=(
            "shallow depth of field, heavy bokeh, blurred background, out of focus buildings, "
            "portrait lens blur, dreamy haze, miniature tilt-shift"
        ),
        allow_shallow_bokeh=False,
    ),
    "full_body": DofPolicy(
        framing_type="full_body",
        label_zh="人物全景",
        aperture_fstop="f/5.6 - f/8",
        recommended_lens_mm=(28, 35),
        focus_plane="full subject grounded on floor/pavement with structural surroundings in clear focus",
        background_readability="full building facades, street furniture, and ground texture remain clearly readable",
        min_bg_to_fg_sharpness_ratio=0.48,
        max_flat_blob_ratio=0.25,
        positive_optics_clause=(
            "35mm cinema lens at f/7.1, deep natural depth of field keeping both the full-body figure "
            "and surrounding architecture, shopfronts, and ground textures sharp and structured"
        ),
        negative_blur_clause=(
            "shallow depth of field, creamy portrait bokeh, blurred street background, "
            "out-of-focus color blobs, isolated studio cutout"
        ),
        allow_shallow_bokeh=False,
    ),
    "medium": DofPolicy(
        framing_type="medium",
        label_zh="人物中景",
        aperture_fstop="f/5.6",
        recommended_lens_mm=(35, 50),
        focus_plane="subject torso/eyes with recognizable midground and background environment",
        background_readability="distinct architectural lines, doors, shelves, and street context clearly recognizable",
        min_bg_to_fg_sharpness_ratio=0.40,
        max_flat_blob_ratio=0.28,
        positive_optics_clause=(
            "40mm cinema lens at f/5.6, balanced cinema depth of field where the subject is crisp "
            "and the background room or street retains clear architectural geometry and identifiable objects"
        ),
        negative_blur_clause=(
            "extreme shallow depth of field, f/1.2 bokeh, featureless blurred background, "
            "melted neon blobs, portrait studio blur"
        ),
        allow_shallow_bokeh=False,
    ),
    "two_shot_dialogue": DofPolicy(
        framing_type="two_shot_dialogue",
        label_zh="双人对话",
        aperture_fstop="f/5.6 - f/6.3",
        recommended_lens_mm=(35, 50),
        focus_plane="both speakers and the shared physical space between them",
        background_readability="shared spatial layout, table/awning/walls clearly anchoring both characters",
        min_bg_to_fg_sharpness_ratio=0.42,
        max_flat_blob_ratio=0.28,
        positive_optics_clause=(
            "35mm two-shot cinema framing at f/6.3, sufficient depth of field keeping both characters "
            "and the shared architectural environment, doorway, and background props clearly grounded"
        ),
        negative_blur_clause=(
            "extreme shallow focus, washed out background blobs, disconnected portrait blur, "
            "ambiguous spatial background"
        ),
        allow_shallow_bokeh=False,
    ),
    "medium_closeup": DofPolicy(
        framing_type="medium_closeup",
        label_zh="人物近景",
        aperture_fstop="f/3.5 - f/4",
        recommended_lens_mm=(50, 65),
        focus_plane="subject eyes and shoulders with gentle optical falloff",
        background_readability="gentle optical softening only; wall structure, windows, and real props remain recognizable",
        min_bg_to_fg_sharpness_ratio=0.25,
        max_flat_blob_ratio=0.38,
        positive_optics_clause=(
            "50mm cinema lens at f/4, natural gentle optical falloff behind the subject while preserving "
            "recognizable architectural lines, doorframes, and real background objects without turning into abstract blobs"
        ),
        negative_blur_clause=(
            "extreme f/1.2 mushy blur, completely unreadable color blobs, missing background geometry, "
            "studio backdrop"
        ),
        allow_shallow_bokeh=True,
    ),
    "emotional_closeup": DofPolicy(
        framing_type="emotional_closeup",
        label_zh="情绪特写",
        aperture_fstop="f/2.8",
        recommended_lens_mm=(75, 85),
        focus_plane="subject eyes and micro-expressions",
        background_readability="narrative shallow optical falloff allowed, but lighting and tonal space must match the real scene",
        min_bg_to_fg_sharpness_ratio=0.14,
        max_flat_blob_ratio=0.55,
        positive_optics_clause=(
            "85mm cinema portrait lens at f/2.8, narrative shallow depth of field focused on the eyes "
            "with truthful optical falloff matching the established location lighting and geometry"
        ),
        negative_blur_clause=(
            "artificial gaussian blur filter, mismatched studio background, plastic skin smoothing"
        ),
        allow_shallow_bokeh=True,
    ),
    "environmental_narrative": DofPolicy(
        framing_type="environmental_narrative",
        label_zh="环境叙事镜头",
        aperture_fstop="f/8",
        recommended_lens_mm=(28, 40),
        focus_plane="key environmental textures, lived-in props, and spatial depth",
        background_readability="rich tactile surface detail across foreground, midground, and background",
        min_bg_to_fg_sharpness_ratio=0.52,
        max_flat_blob_ratio=0.22,
        positive_optics_clause=(
            "32mm observational cinema lens at f/8, deep tactile depth of field emphasizing surface wear, "
            "weathered concrete, wet pavement reflections, and authentic everyday objects across all planes"
        ),
        negative_blur_clause=(
            "shallow depth of field, heavy bokeh, blurred textures, smooth plastic surfaces, empty sterile room"
        ),
        allow_shallow_bokeh=False,
    ),
    "natural_landscape": DofPolicy(
        framing_type="natural_landscape",
        label_zh="自然风景",
        aperture_fstop="f/8 - f/11",
        recommended_lens_mm=(24, 50),
        focus_plane="hyperfocal natural terrain with true atmospheric perspective",
        background_readability="sharp geological strata, foliage structure, water ripples, and natural atmospheric haze",
        min_bg_to_fg_sharpness_ratio=0.55,
        max_flat_blob_ratio=0.20,
        positive_optics_clause=(
            "28mm documentary nature lens at f/10, hyperfocal sharp terrain and foliage from foreground rocks "
            "to distant ridges with truthful atmospheric haze rather than optical blur"
        ),
        negative_blur_clause=(
            "shallow depth of field, tilt-shift blur, artificial HDR halo, plastic foliage, blurry midground"
        ),
        allow_shallow_bokeh=False,
    ),
}


def resolve_dof_policy(shot_size_or_type: str) -> DofPolicy:
    """将中文/英文景别或镜头类型解析为对应摄影景深策略。"""
    low = (shot_size_or_type or "").strip().lower()
    if low in DOF_POLICIES:
        return DOF_POLICIES[low]  # type: ignore[index]
    if any(k in low for k in ("landscape", "nature", "风景", "自然", "航拍")):
        return DOF_POLICIES["natural_landscape"]
    if any(k in low for k in ("establish", "大远景", "远景", "建立", "空镜")):
        return DOF_POLICIES["establishing"]
    if any(k in low for k in ("env", "环境叙事", "材质", "道具")):
        return DOF_POLICIES["environmental_narrative"]
    if any(k in low for k in ("two", "双人", "对白", "对话", "正反打", "过肩")):
        return DOF_POLICIES["two_shot_dialogue"]
    if any(k in low for k in ("full", "wide", "全景")):
        return DOF_POLICIES["full_body"]
    if any(k in low for k in ("extreme", "emotion", "特写")):
        return DOF_POLICIES["emotional_closeup"]
    if any(k in low for k in ("close", "近景")):
        return DOF_POLICIES["medium_closeup"]
    return DOF_POLICIES["medium"]
