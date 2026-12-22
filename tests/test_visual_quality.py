"""StoryVision 视觉画质增强模块单元测试（纯 CPU 逻辑与安全隔离校验）。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from storyvision.visual_quality.encoding import probe_video
from storyvision.visual_quality.engine import VisualQualityConfig, enhance_video
from storyvision.visual_quality.gpu_lock import acquire_gpu_lock, recommend_tile_size
from storyvision.visual_quality.profiles import (
    compute_target_dimensions,
    get_style_strategy,
    infer_style_from_hint,
)


def _make_tiny_video(path: Path, *, width: int = 160, height: int = 96, fps: int = 24, dur: float = 0.5) -> Path:
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={fps}:duration={dur}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def test_style_strategies_isolation():
    live = get_style_strategy("urban_live")
    anime = get_style_strategy("anime_2d")
    art = get_style_strategy("art_film")

    assert live.primary_model != anime.primary_model
    assert anime.allow_face_restore is False
    assert art.preserve_shadows is True
    assert art.post_sharpen == 0.0


def test_infer_style_from_hint():
    assert infer_style_from_hint("B-cropped-refs.mp4") == "anime_2d"
    assert infer_style_from_hint("hand-drawn 2D anime scene") == "anime_2d"
    assert infer_style_from_hint("C-motion.mp4") == "art_film"
    assert infer_style_from_hint("A-motion.mp4") == "urban_live"


def test_compute_target_dimensions_preserves_aspect_ratio():
    # 640x352 (1.818:1) -> 720p & 1080p must keep aspect ratio without stretching
    w720, h720 = compute_target_dimensions(640, 352, "720p")
    assert h720 == 720
    assert abs((w720 / h720) - (640 / 352)) < 0.01
    assert w720 % 2 == 0 and h720 % 2 == 0

    w1080, h1080 = compute_target_dimensions(640, 352, "1080p")
    assert h1080 == 1080
    assert abs((w1080 / h1080) - (640 / 352)) < 0.01


def test_recommend_tile_size_respects_vram():
    assert recommend_tile_size(900) == 192
    assert recommend_tile_size(1400) == 384
    assert recommend_tile_size(2400) == 640
    assert recommend_tile_size(4000) == 768


def test_gpu_lock_reentrant_exclusion(tmp_path: Path):
    lock_file = tmp_path / "test-gpu.lock"
    with acquire_gpu_lock("unit-test", lock_path=lock_file, wait_for_tela_idle=False):
        assert lock_file.exists()
        with pytest.raises(TimeoutError):
            with acquire_gpu_lock("competitor", lock_path=lock_file, timeout_s=0.2, poll_interval_s=0.05, wait_for_tela_idle=False):
                pass


def test_enhance_video_preserves_original_and_timing(tmp_path: Path):
    src = _make_tiny_video(tmp_path / "src.mp4")
    src_meta = probe_video(src)

    # 禁止覆盖原文件
    with pytest.raises(ValueError):
        enhance_video(src, src, VisualQualityConfig(style="off", resolution="original"))

    # Lanczos 720p 对照必须保持帧率、帧数、时长与宽高比
    dst = tmp_path / "dst_720p.mp4"
    res = enhance_video(
        src,
        dst,
        VisualQualityConfig(style="urban_live", model_override="lanczos", resolution="720p", preset="veryfast"),
    )
    assert res.ok
    assert dst.exists()
    assert res.nb_frames_out == src_meta.nb_frames
    assert abs(res.duration_out_s - src_meta.duration_s) < 0.05
    assert abs(res.fps - src_meta.fps) < 0.01
    assert res.out_height == 720


def test_resolve_source_color_matrix_and_comfy_ref_graph():
    from storyvision.visual_quality.encoding import VideoMeta, resolve_source_color_matrix
    from storyvision.core.workflow.comfy_runner import build_keyframe_workflow, _style_negative_prompt

    sd_meta = VideoMeta(640, 352, "24/1", 24.0, 124, 5.167, "h264", "yuv420p", 800000, False, None, None, None, None, 500000)
    hd_meta = VideoMeta(1280, 704, "24/1", 24.0, 124, 5.167, "h264", "yuv420p", 2200000, False, None, "bt709", "bt709", "bt709", 1500000)
    assert resolve_source_color_matrix(sd_meta) == "bt601"
    assert resolve_source_color_matrix(hd_meta) == "bt709"

    # 真人负向词绝不能包含 photorealistic
    assert "photorealistic" not in _style_negative_prompt("contemporary urban live-action drama", style="urban_live").lower()
    assert "photorealistic" in _style_negative_prompt("hand-drawn 2D anime", style="anime_2d").lower()
    assert "hdr" in _style_negative_prompt("cinematic mountain lake sunrise", style="landscape").lower()
    land = get_style_strategy("landscape")
    assert land.allow_face_restore is False
    assert land.preserve_shadows is True
    assert infer_style_from_hint("高山湖泊日出航拍风景") == "landscape"
    assert compute_target_dimensions(1280, 704, "1440p")[1] == 1440
    assert compute_target_dimensions(1280, 704, "2160p")[1] == 2160

    # 参考图 + ControlNet 构图节点构建验证
    wf_cn = build_keyframe_workflow("test", reference_image_name="ref.png", controlnet_name="cn.safetensors")
    assert wf_cn["13"]["class_type"] == "ControlNetLoader"
    assert wf_cn["15"]["class_type"] == "ControlNetApplyAdvanced"
    wf_img = build_keyframe_workflow("test", reference_image_name="ref.png")
    assert wf_img["5"]["class_type"] == "VAEEncode"
    assert wf_img["6"]["inputs"]["denoise"] < 1.0
