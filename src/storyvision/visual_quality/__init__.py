"""StoryVision V11.0 视觉质量增强独立插件包。

设计原则：
- 独立命名空间 `storyvision.visual_quality`，不侵入 Codex 负责的口型/TTS/音频混音模块。
- 所有 GPU 推理强制走跨进程文件锁 `/home/user/.cache/storyvision/gpu-inference.lock`。
- 严格区分三种风格：urban_live（现代都市真人）、anime_2d（二维手绘动画）、art_film（真人文艺电影）。
- 默认保留原始视频、原始帧率、原始帧数、原始时长与原始音频流。
"""

from storyvision.visual_quality.encoding import (
    VideoMeta,
    encode_lanczos_baseline,
    probe_video,
    resolve_source_color_matrix,
)
from storyvision.visual_quality.engine import (
    EnhancementResult,
    VisualQualityConfig,
    enhance_image,
    enhance_video,
)
from storyvision.visual_quality.gpu_lock import (
    DEFAULT_GPU_LOCK_PATH,
    GpuStatus,
    acquire_gpu_lock,
    ensure_vram_budget,
    inspect_gpu,
    recommend_tile_size,
    release_comfy_vram,
    release_tela_vram,
)
from storyvision.visual_quality.metrics import (
    VideoQualityMetrics,
    build_frame_comparison_grid,
    build_side_by_side_video,
    evaluate_video_quality,
)
from storyvision.visual_quality.models import DEFAULT_MODEL_DIR, MODEL_REGISTRY, SpandrelUpscaler
from storyvision.visual_quality.profiles import (
    STYLE_STRATEGIES,
    StyleStrategy,
    compute_target_dimensions,
    get_style_strategy,
    infer_style_from_hint,
)

__all__ = [
    "DEFAULT_GPU_LOCK_PATH",
    "DEFAULT_MODEL_DIR",
    "MODEL_REGISTRY",
    "STYLE_STRATEGIES",
    "EnhancementResult",
    "GpuStatus",
    "SpandrelUpscaler",
    "StyleStrategy",
    "VideoMeta",
    "VideoQualityMetrics",
    "VisualQualityConfig",
    "acquire_gpu_lock",
    "build_frame_comparison_grid",
    "build_side_by_side_video",
    "compute_target_dimensions",
    "encode_lanczos_baseline",
    "enhance_image",
    "enhance_video",
    "evaluate_video_quality",
    "get_style_strategy",
    "infer_style_from_hint",
    "inspect_gpu",
    "probe_video",
    "recommend_tile_size",
]
