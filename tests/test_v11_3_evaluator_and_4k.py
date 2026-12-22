"""V11.3 自动化影视质量评估引擎与 4K 断点续渲染流水线测试套件。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from storyvision.visual_quality.evaluator import (
    compute_cross_shot_consistency,
    evaluate_full_video,
    extract_visual_signature,
    inspect_frame_anomalies,
    save_quality_report,
    verify_decode_integrity,
)
from storyvision.visual_quality.pipeline_4k import Shot4KSpec, run_resumable_production_pipeline
from storyvision.visual_quality.profiles import compute_target_dimensions, get_style_strategy, infer_style_from_hint


def _gen_test_video(path: Path, *, width: int = 320, height: int = 180, fps: int = 24, dur: float = 1.0, pattern: str = "testsrc2") -> Path:
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"{pattern}=size={width}x{height}:rate={fps}:duration={dur}",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def _gen_black_video(path: Path, *, width: int = 160, height: int = 96, fps: int = 24, dur: float = 1.0) -> Path:
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r={fps}:d={dur}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def test_decode_integrity_passes_valid_video(tmp_path: Path):
    v = _gen_test_video(tmp_path / "ok.mp4")
    ok, err = verify_decode_integrity(v)
    assert ok is True
    assert err == ""


def test_decode_integrity_fails_corrupt_file(tmp_path: Path):
    bad = tmp_path / "corrupt.mp4"
    bad.write_bytes(b"not a valid mp4 stream 1234567890")
    ok, err = verify_decode_integrity(bad)
    assert ok is False
    assert len(err) > 0


def test_black_frame_detector_catches_black_video(tmp_path: Path):
    blk = _gen_black_video(tmp_path / "black.mp4")
    res = inspect_frame_anomalies(blk, ignore_edge_frames=2)
    assert res["black_frames"] > 0
    assert res["duplicate_or_frozen_frames"] > 0


def test_normal_video_has_zero_black_frames_and_nonzero_motion(tmp_path: Path):
    v = _gen_test_video(tmp_path / "motion.mp4")
    res = inspect_frame_anomalies(v, ignore_edge_frames=2)
    assert res["black_frames"] == 0
    assert res["mean_interframe_motion"] > 0.5


def test_evaluate_full_video_enforces_thresholds(tmp_path: Path):
    v = _gen_test_video(tmp_path / "small.mp4", width=320, height=180, dur=1.0)
    rep_ok = evaluate_full_video(v, min_width=320, min_height=180, min_duration_s=0.9, min_frames=20, require_bt709=True)
    assert rep_ok.passed is True
    assert rep_ok.human_review_required is True

    rep_fail = evaluate_full_video(v, min_width=1920, min_height=1080, min_duration_s=15.0, min_frames=360)
    assert rep_fail.passed is False
    assert any("width" in f for f in rep_fail.failed_checks)
    assert any("duration" in f for f in rep_fail.failed_checks)
    assert any("frames" in f for f in rep_fail.failed_checks)


def test_save_quality_report_json(tmp_path: Path):
    v = _gen_test_video(tmp_path / "rep.mp4")
    rep = evaluate_full_video(v)
    out_j = save_quality_report(rep, tmp_path / "sub" / "report.json")
    data = json.loads(out_j.read_text(encoding="utf-8"))
    assert data["passed"] is True
    assert "objective_metrics" in data and "proxy_metrics" in data


def test_cross_shot_consistency_identical_higher_than_different(tmp_path: Path):
    # 生成两组合成图：一致色板 vs 差异色板
    img_a1 = tmp_path / "a1.png"
    img_a2 = tmp_path / "a2.png"
    img_b = tmp_path / "b.png"
    base = np.full((128, 128, 3), (40, 90, 140), dtype=np.uint8)
    cv2.rectangle(base, (20, 20), (100, 100), (180, 200, 220), 2)
    cv2.imwrite(str(img_a1), base)
    base2 = np.clip(base.astype(np.int32) + 5, 0, 255).astype(np.uint8)
    cv2.imwrite(str(img_a2), base2)
    diff = np.full((128, 128, 3), (230, 30, 20), dtype=np.uint8)
    cv2.circle(diff, (64, 64), 45, (10, 250, 10), -1)
    cv2.imwrite(str(img_b), diff)

    sig = extract_visual_signature(img_a1)
    assert abs(float(np.linalg.norm(sig)) - 1.0) < 1e-4

    same_res = compute_cross_shot_consistency([img_a1, img_a2])
    diff_res = compute_cross_shot_consistency([img_a1, img_b])
    assert same_res["median_similarity"] > diff_res["median_similarity"]


def test_cross_shot_consistency_requires_two_images(tmp_path: Path):
    p = tmp_path / "only1.png"
    cv2.imwrite(str(p), np.zeros((64, 64, 3), dtype=np.uint8))
    with pytest.raises(ValueError):
        compute_cross_shot_consistency([p])


def test_resumable_pipeline_interrupt_and_resume_lanczos(tmp_path: Path):
    c1 = _gen_test_video(tmp_path / "c1.mp4", width=160, height=96, dur=0.5)
    c2 = _gen_test_video(tmp_path / "c2.mp4", width=160, height=96, dur=0.5)
    shots = [
        Shot4KSpec("s1", c1, style="landscape", model_override="lanczos"),
        Shot4KSpec("s2", c2, style="landscape", model_override="lanczos"),
    ]
    work = tmp_path / "work"
    out = tmp_path / "final_1080p.mp4"

    # 第一轮：第 1 镜后模拟中断
    r1 = run_resumable_production_pipeline(shots, work, out, target_resolution="1080p", stop_after_shots=1)
    assert r1["status"] == "interrupted_checkpoint_saved"
    assert r1["completed_count"] == 1
    assert (work / "checkpoint.json").is_file()

    # 第二轮：断点恢复，s1 必须被跳过，仅处理 s2 并合成完整视频
    r2 = run_resumable_production_pipeline(shots, work, out, target_resolution="1080p")
    assert r2["status"] == "completed"
    assert r2["resumed_shots"] == ["s1"]
    assert r2["processed_this_run"] == ["s2"]
    assert out.is_file()
    assert r2["quality_evaluation"]["objective_metrics"]["width"] == 1920
    assert r2["quality_evaluation"]["objective_metrics"]["height"] == 1080


@pytest.mark.parametrize(
    "target,exp_h",
    [("480p", 480), ("720p", 720), ("1080p", 1080), ("1440p", 1440), ("2160p", 2160)],
)
def test_all_five_resolution_tiers_preserve_aspect(target: str, exp_h: int):
    w, h = compute_target_dimensions(1280, 704, target)
    assert h == exp_h
    assert abs((w / h) - (1280 / 704)) < 0.01


@pytest.mark.parametrize(
    "hint,expected",
    [
        ("高山云海日出航拍", "landscape"),
        ("ocean waves coastal sunset", "landscape"),
        ("hand-drawn 2D cel animation", "anime_2d"),
        ("observational art film rain", "art_film"),
        ("contemporary urban live-action", "urban_live"),
    ],
)
def test_infer_style_routes_accurately(hint: str, expected: str):
    assert infer_style_from_hint(hint) == expected


@pytest.mark.parametrize("style_name", ["urban_live", "anime_2d", "art_film", "landscape", "off"])
def test_all_style_strategies_defined(style_name: str):
    st = get_style_strategy(style_name)
    assert st.name == style_name
    assert st.crf_h264 >= 14
