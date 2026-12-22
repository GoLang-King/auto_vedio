"""StoryVision V11.3 自动化影视质量评估引擎。

严格区分三类指标：
1. objective_metrics：客观技术指标（解码完整性、分辨率、帧率、帧数、黑帧/损坏帧、重复/冻结帧、
   曝光异常、色彩偏色、色彩空间标记）。
2. proxy_metrics：视觉算法代理指标（锐度、过锐振铃率、光流时序闪烁、运动连续性、跨镜头特征相似度）。
3. human_review_required：明确声明自动指标不可替代人工主观影视审美判断。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from storyvision.visual_quality.encoding import probe_video
from storyvision.visual_quality.metrics import evaluate_video_quality


@dataclass
class FullQualityReport:
    video_path: str
    passed: bool
    failed_checks: list[str]
    objective_metrics: dict[str, Any]
    proxy_metrics: dict[str, Any]
    human_review_required: bool = True
    disclaimer: str = "自动指标仅用于客观技术门禁与代理对比，不能替代真实播放与人工影视审美复核。"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def verify_decode_integrity(video_path: Path) -> tuple[bool, str]:
    """用 ffmpeg -xerror 全片无损解码校验，确保 0 解码错误。"""
    p = subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-i", str(video_path), "-f", "null", "-"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=300,
    )
    ok = p.returncode == 0 and not (p.stderr or "").strip()
    return ok, (p.stderr or "").strip()[:500]


def inspect_frame_anomalies(
    video_path: Path,
    *,
    ignore_edge_frames: int = 4,
    black_luma_thresh: float = 4.5,
    freeze_diff_thresh: float = 0.25,
) -> dict[str, Any]:
    """扫描视频全帧（或高密度抽样）检测黑帧、冻结/重复帧、曝光异常、色彩偏色与运动连续性。"""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频进行帧异常检测: {video_path}")

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    step = 1 if total_frames <= 420 else max(1, total_frames // 360)

    sampled = 0
    black_frames = 0
    overexposed_ratios: list[float] = []
    underexposed_ratios: list[float] = []
    color_cast_vals: list[float] = []
    duplicate_frames = 0
    motion_deltas: list[float] = []

    prev_small: np.ndarray | None = None
    idx = 0
    while True:
        ok, bgr = cap.read()
        if not ok:
            break
        if idx % step == 0:
            sampled += 1
            small = cv2.resize(bgr, (320, 180), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
            mean_luma = float(np.mean(gray))
            std_luma = float(np.std(gray))

            in_body = (idx >= ignore_edge_frames) and (total_frames == 0 or idx < max(ignore_edge_frames, total_frames - ignore_edge_frames))
            if in_body and mean_luma < black_luma_thresh and std_luma < 3.0:
                black_frames += 1

            overexposed_ratios.append(float(np.mean(gray >= 248.0)))
            underexposed_ratios.append(float(np.mean(gray <= 6.0)))

            # 色彩通道偏色度（B/G/R 均值相对灰轴最大偏移）
            ch_means = np.mean(small.astype(np.float32), axis=(0, 1))
            color_cast_vals.append(float(np.max(np.abs(ch_means - np.mean(ch_means)))))

            if prev_small is not None:
                diff = float(np.mean(np.abs(gray - prev_small)))
                motion_deltas.append(diff)
                if diff < freeze_diff_thresh:
                    duplicate_frames += 1
            prev_small = gray
        idx += 1
    cap.release()

    # 运动连续性：相邻帧差的标准差相对均值的变异系数越小说明运动越平顺
    mean_motion = float(np.mean(motion_deltas)) if motion_deltas else 0.0
    motion_jitter = float(np.std(motion_deltas)) if motion_deltas else 0.0

    return {
        "decoded_frames_scanned": idx,
        "sampled_frames": sampled,
        "black_frames": black_frames,
        "duplicate_or_frozen_frames": duplicate_frames,
        "duplicate_frame_ratio": round(duplicate_frames / max(1, sampled - 1), 4),
        "overexposed_pixel_ratio": round(float(np.mean(overexposed_ratios)) if overexposed_ratios else 0.0, 4),
        "underexposed_pixel_ratio": round(float(np.mean(underexposed_ratios)) if underexposed_ratios else 0.0, 4),
        "mean_color_cast": round(float(np.mean(color_cast_vals)) if color_cast_vals else 0.0, 2),
        "mean_interframe_motion": round(mean_motion, 3),
        "motion_continuity_jitter": round(motion_jitter, 3),
    }


def extract_visual_signature(image_path: Path) -> np.ndarray:
    """提取图像归一化多尺度视觉特征（HSV 色彩分布 + Lab 影调 + 空间边缘梯度直方图），用于跨镜头一致性定量计算。"""
    bgr = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if bgr is None:
        raise RuntimeError(f"无法读取图像特征: {image_path}")
    resized = cv2.resize(bgr, (256, 256), interpolation=cv2.INTER_AREA)

    hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)
    h_hist = cv2.calcHist([hsv], [0], None, [32], [0, 180]).flatten()
    s_hist = cv2.calcHist([hsv], [1], None, [16], [0, 256]).flatten()
    v_hist = cv2.calcHist([hsv], [2], None, [16], [0, 256]).flatten()

    lab = cv2.cvtColor(resized, cv2.COLOR_BGR2LAB)
    a_hist = cv2.calcHist([lab], [1], None, [16], [0, 256]).flatten()
    b_hist = cv2.calcHist([lab], [2], None, [16], [0, 256]).flatten()

    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    ang = (np.arctan2(gy, gx) + np.pi) * (180.0 / (2.0 * np.pi))
    mag = np.sqrt(gx * gx + gy * gy)
    edge_hist, _ = np.histogram(ang, bins=16, range=(0.0, 180.0), weights=mag)

    vec = np.concatenate([h_hist, s_hist, v_hist, a_hist, b_hist, edge_hist]).astype(np.float32)
    norm = float(np.linalg.norm(vec))
    return vec / max(norm, 1e-8)


def compute_cross_shot_consistency(image_paths: list[Path]) -> dict[str, Any]:
    """计算一组跨镜头关键帧之间的两两余弦特征相似度中位数与均值。"""
    if len(image_paths) < 2:
        raise ValueError("跨镜头一致性计算至少需要 2 张关键帧")
    sigs = [extract_visual_signature(p) for p in image_paths]
    sims: list[float] = []
    pairs: list[dict[str, Any]] = []
    for i in range(len(sigs)):
        for j in range(i + 1, len(sigs)):
            sim = float(np.clip(np.dot(sigs[i], sigs[j]), -1.0, 1.0))
            sims.append(sim)
            pairs.append({"a": image_paths[i].name, "b": image_paths[j].name, "cosine_similarity": round(sim, 4)})
    return {
        "num_shots": len(image_paths),
        "median_similarity": round(float(np.median(sims)), 4),
        "mean_similarity": round(float(np.mean(sims)), 4),
        "min_similarity": round(float(np.min(sims)), 4),
        "pairs": pairs,
    }


def evaluate_full_video(
    video_path: Path,
    *,
    min_width: int | None = None,
    min_height: int | None = None,
    min_duration_s: float | None = None,
    min_frames: int | None = None,
    require_bt709: bool = False,
) -> FullQualityReport:
    """执行完整影视质量自动化评估，返回严格分层的客观指标、代理指标与门禁结论。"""
    p = Path(video_path)
    decode_ok, decode_err = verify_decode_integrity(p)
    meta = probe_video(p)
    anomalies = inspect_frame_anomalies(p)
    vq = evaluate_video_quality(p)

    failed: list[str] = []
    if not decode_ok:
        failed.append(f"decode_error: {decode_err}")
    if anomalies["black_frames"] > 0:
        failed.append(f"black_frames={anomalies['black_frames']}")
    if min_width and meta.width < min_width:
        failed.append(f"width {meta.width} < {min_width}")
    if min_height and meta.height < min_height:
        failed.append(f"height {meta.height} < {min_height}")
    if min_duration_s and meta.duration_s < min_duration_s:
        failed.append(f"duration {meta.duration_s}s < {min_duration_s}s")
    if min_frames and meta.nb_frames < min_frames:
        failed.append(f"frames {meta.nb_frames} < {min_frames}")
    if require_bt709 and (meta.color_space or "").lower() != "bt709":
        failed.append(f"color_space={meta.color_space} != bt709")

    objective = {
        "decode_ok": decode_ok,
        "decode_error": decode_err,
        "width": meta.width,
        "height": meta.height,
        "fps": meta.fps,
        "nb_frames": meta.nb_frames,
        "duration_s": meta.duration_s,
        "bitrate_kbps": round(meta.video_bitrate / 1000.0, 1),
        "codec": meta.video_codec,
        "pix_fmt": meta.pix_fmt,
        "color_space": meta.color_space,
        "color_primaries": meta.color_primaries,
        "color_transfer": meta.color_transfer,
        "has_audio": meta.has_audio,
        "audio_codec": meta.audio_codec,
        "file_size_bytes": meta.file_size_bytes,
        **anomalies,
    }
    proxy = {
        "laplacian_sharpness": vq.laplacian_sharpness,
        "tenengrad_edge_density": vq.tenengrad_edge_density,
        "high_freq_halo_ratio": vq.high_freq_halo_ratio,
        "shadow_luma_p05": vq.shadow_luma_p05,
        "dynamic_range_p95_p05": vq.dynamic_range_p95_p05,
        "temporal_warped_l1": vq.temporal_warped_l1,
        "temporal_flicker_index": vq.temporal_flicker_index,
    }
    return FullQualityReport(
        video_path=str(p),
        passed=len(failed) == 0,
        failed_checks=failed,
        objective_metrics=objective,
        proxy_metrics=proxy,
    )


def save_quality_report(report: FullQualityReport, out_json: Path) -> Path:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return out_json
