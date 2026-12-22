"""风格专用画质策略与分辨率目标规划。

三种核心视觉风格（严格隔离，绝不混用）：
- urban_live (A 现代都市真人)：自然皮肤纹理、发丝、衣物材质、建筑层次，拒绝塑料磨皮与广告过锐。
- anime_2d   (B 二维手绘动画)：精细线条、手绘笔触、纸面质感、低饱和色块稳定，严禁人脸修复与3D化。
- art_film   (C 真人文艺电影)：暗部层次、自然光影、空间纵深、胶片颗粒与克制色彩，严禁商业锐化与HDR化。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

StyleProfileName = Literal["auto", "urban_live", "anime_2d", "art_film", "landscape", "off"]
ResolutionTarget = Literal["original", "480p", "720p", "1080p", "1440p", "2160p", "custom"]


@dataclass(frozen=True)
class StyleStrategy:
    name: str
    label_zh: str
    primary_model: str
    fallback_model: str
    denoise_weight: float | None  # 仅对支持 wdn 插值的模型生效 (0.0=强去噪, 1.0=保留细节)
    temporal_blend: float         # 光流运动补偿时序稳定强度 (0.0~0.35)
    temporal_occlusion_thresh: float
    post_sharpen: float           # 轻量末端微锐化 (0.0 表示关闭)
    film_grain_sigma: float       # 有机细颗粒标准差 (像素值 0~255 量纲，极克制)
    allow_face_restore: bool      # B 动画严格为 False
    face_restore_weight: float    # 0.0~1.0 (高值=更贴近原脸，防身份漂移/塑料脸)
    preserve_shadows: bool        # C 文艺片保护暗部与低反差
    crf_h264: int
    crf_h265: int
    notes: str

    def to_dict(self) -> dict:
        return asdict(self)


STYLE_STRATEGIES: dict[str, StyleStrategy] = {
    "urban_live": StyleStrategy(
        name="urban_live",
        label_zh="现代都市真人（A）",
        primary_model="RealESRGAN_x2plus",
        fallback_model="realesr-general-x4v3",
        denoise_weight=0.72,
        temporal_blend=0.18,
        temporal_occlusion_thresh=14.0,
        post_sharpen=0.12,
        film_grain_sigma=1.1,
        allow_face_restore=True,
        face_restore_weight=0.75,
        preserve_shadows=False,
        crf_h264=16,
        crf_h265=18,
        notes="突出自然皮肤纹理、发丝与衣物/街景细节；低权重防塑料磨皮；保留原始肤色与光照。",
    ),
    "anime_2d": StyleStrategy(
        name="anime_2d",
        label_zh="二维手绘动画（B）",
        primary_model="realesr-animevideov3",
        fallback_model="RealCUGAN_up2x_conservative",
        denoise_weight=None,
        temporal_blend=0.14,
        temporal_occlusion_thresh=12.0,
        post_sharpen=0.0,
        film_grain_sigma=0.6,
        allow_face_restore=False,
        face_restore_weight=1.0,
        preserve_shadows=False,
        crf_h264=15,
        crf_h265=17,
        notes="专注手绘线条精度、色块稳定与纸面质感；严格禁用真人面部修复，防止3D化与过锐白边。",
    ),
    "art_film": StyleStrategy(
        name="art_film",
        label_zh="真人文艺电影（C）",
        primary_model="realesr-general-x4v3",
        fallback_model="RealESRGAN_x2plus",
        denoise_weight=0.55,
        temporal_blend=0.22,
        temporal_occlusion_thresh=16.0,
        post_sharpen=0.0,
        film_grain_sigma=1.8,
        allow_face_restore=False,
        face_restore_weight=0.85,
        preserve_shadows=True,
        crf_h264=15,
        crf_h265=17,
        notes="保留暗部层次、自然景深与克制色彩；通过去噪插值与细腻胶片颗粒避免商业广告锐化感。",
    ),
    "landscape": StyleStrategy(
        name="landscape",
        label_zh="自然风景摄影（D）",
        primary_model="RealESRGAN_x2plus",
        fallback_model="realesr-general-x4v3",
        denoise_weight=0.75,
        temporal_blend=0.20,
        temporal_occlusion_thresh=15.0,
        post_sharpen=0.06,
        film_grain_sigma=0.8,
        allow_face_restore=False,
        face_restore_weight=1.0,
        preserve_shadows=True,
        crf_h264=15,
        crf_h265=17,
        notes="强化山脉、植被、水面反光、云层与空气透视的真实摄影纹理；严格禁用人脸修复、口型同步与过度HDR。",
    ),
    "off": StyleStrategy(
        name="off",
        label_zh="关闭画质增强",
        primary_model="none",
        fallback_model="none",
        denoise_weight=None,
        temporal_blend=0.0,
        temporal_occlusion_thresh=0.0,
        post_sharpen=0.0,
        film_grain_sigma=0.0,
        allow_face_restore=False,
        face_restore_weight=1.0,
        preserve_shadows=False,
        crf_h264=16,
        crf_h265=18,
        notes="不运行 AI 超分，仅在需要时做高质量编码或原样保留。",
    ),
}


def get_style_strategy(style: str) -> StyleStrategy:
    key = (style or "auto").strip().lower()
    if key in STYLE_STRATEGIES:
        return STYLE_STRATEGIES[key]
    aliases = {
        "a": "urban_live",
        "live": "urban_live",
        "live_action": "urban_live",
        "urban": "urban_live",
        "b": "anime_2d",
        "anime": "anime_2d",
        "2d": "anime_2d",
        "c": "art_film",
        "art": "art_film",
        "cinema": "art_film",
        "film": "art_film",
        "d": "landscape",
        "nature": "landscape",
        "scenery": "landscape",
        "aerial": "landscape",
        "none": "off",
        "disabled": "off",
    }
    if key in aliases:
        return STYLE_STRATEGIES[aliases[key]]
    raise ValueError(f"未知画质风格策略: {style}，可选: {list(STYLE_STRATEGIES)}")


def infer_style_from_hint(hint: str = "", *, mean_luma: float | None = None, edge_flatness: float | None = None) -> str:
    """根据提示词/文件名或画面统计自动选择最合适的风格策略。"""
    low = (hint or "").lower()
    if any(k in low for k in ("anime", "2d", "cel", "hand-drawn", "illustration", "动画", "手绘", "漫画", "国漫", "b-cropped", "b-motion")):
        return "anime_2d"
    if any(k in low for k in ("landscape", "mountain", "ocean", "forest", "lake", "waterfall", "meadow", "aerial", "nature", "sunrise", "sunset", "风景", "山脉", "海洋", "森林", "湖泊", "草原", "航拍", "自然")):
        return "landscape"
    if any(k in low for k in ("art film", "observational", "arthouse", "文艺", "胶片", "overcast", "c-motion")):
        return "art_film"
    if any(k in low for k in ("urban", "live-action", "都市", "真人", "a-motion")):
        return "urban_live"
    if edge_flatness is not None and edge_flatness > 0.58:
        return "anime_2d"
    if mean_luma is not None and mean_luma < 82.0:
        return "art_film"
    return "urban_live"


def compute_target_dimensions(
    src_w: int,
    src_h: int,
    target: str = "720p",
    *,
    custom_width: int | None = None,
    custom_height: int | None = None,
) -> tuple[int, int]:
    """严格按原始宽高比计算目标分辨率（2 像素对齐，绝不拉伸变形）。"""
    if src_w <= 0 or src_h <= 0:
        raise ValueError(f"无效源分辨率: {src_w}x{src_h}")

    def _even(v: float) -> int:
        return max(2, int(round(v / 2.0)) * 2)

    key = (target or "720p").strip().lower()
    if key == "original":
        return _even(src_w), _even(src_h)
    if key == "custom":
        if custom_width and custom_height:
            # 保持原比例内接，防止拉伸变形
            scale = min(custom_width / src_w, custom_height / src_h)
            return _even(src_w * scale), _even(src_h * scale)
        if custom_width:
            scale = custom_width / src_w
            return _even(custom_width), _even(src_h * scale)
        if custom_height:
            scale = custom_height / src_h
            return _even(src_w * scale), _even(custom_height)
        raise ValueError("custom 分辨率需要提供 custom_width 或 custom_height")

    short_map = {"480p": 480, "720p": 720, "1080p": 1080, "1440p": 1440, "2160p": 2160, "4k": 2160}
    if key not in short_map:
        raise ValueError(f"未知分辨率档位: {target}，可选 original/480p/720p/1080p/1440p/2160p/custom")
    target_short = short_map[key]
    src_short = min(src_w, src_h)
    scale = target_short / float(src_short)
    return _even(src_w * scale), _even(src_h * scale)
