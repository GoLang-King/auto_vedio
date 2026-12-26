"""StoryVision V12.1 — 四级独立自动审片与质量反馈闭环引擎。

严格执行 V12.1 第八节审片升级要求：
- 禁止仅用一个布尔值 `passed=True` 笼统宣称影片达到参考质量。
- 将审片拆分为四个独立等级：
  1. tier1_technical_integrity: 文件解码完整性、分辨率、时长、黑帧/冻结帧、音轨存在且非静音。
  2. tier2_visual_and_motion: 清晰度、时序闪烁、Farneback 光流运动、异常黑白跳变检测。
  3. tier3_character_and_scene_continuity: 真人采用 OpenCV YuNet+SFace 128D 人脸特征余弦相似度；
     动画采用手绘配色与线条密度连续性；场景采用梯度结构+ORB关键点匹配。
  4. tier4_narrative_acting_and_audio: 音轨内容非静音、对白/环境音完整性、人工复核状态分离。
- 明确区分 `automated_metrics`、`vlm_assessment` 与 `human_review` 三类结论来源。
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from storyvision.core.audio.sound_studio_v12 import probe_audio_metrics
from storyvision.visual_quality.identity_sface import (
    evaluate_anime_style_consistency,
    evaluate_video_character_identities,
    evaluate_video_character_identity,
)


@dataclass
class ShotReviewReport:
    video_path: str
    passed: bool  # 仅表示技术与基础自动化门禁通过，绝不等同于“达到参考电影质量”
    decode_errors: int
    duration_s: float
    width: int
    height: int
    fps: float
    frame_count: int
    black_frame_ratio: float
    frozen_frame_ratio: float
    mean_sharpness: float
    temporal_flicker: float
    mean_motion_flow: float
    ref_structural_match: float | None
    defects: list[dict[str, Any]] = field(default_factory=list)
    suggested_prompt_patch: str = ""
    scores_10: dict[str, float] = field(default_factory=dict)
    tiers: dict[str, dict[str, Any]] = field(default_factory=dict)
    audio_metrics: dict[str, Any] = field(default_factory=dict)
    identity_metrics: dict[str, Any] = field(default_factory=dict)
    review_provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_path": self.video_path,
            "passed": self.passed,
            "passed_meaning": "automated_gate_only_not_reference_parity",
            "decode_errors": self.decode_errors,
            "duration_s": self.duration_s,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "frame_count": self.frame_count,
            "black_frame_ratio": self.black_frame_ratio,
            "frozen_frame_ratio": self.frozen_frame_ratio,
            "mean_sharpness": self.mean_sharpness,
            "temporal_flicker": self.temporal_flicker,
            "mean_motion_flow": self.mean_motion_flow,
            "ref_structural_match": self.ref_structural_match,
            "defects": self.defects,
            "suggested_prompt_patch": self.suggested_prompt_patch,
            "scores_10": self.scores_10,
            "tiers": self.tiers,
            "audio_metrics": self.audio_metrics,
            "identity_metrics": self.identity_metrics,
            "review_provenance": self.review_provenance,
        }


def _count_decode_errors(video_path: Path) -> int:
    p = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video_path), "-f", "null", "-"],
        capture_output=True, text=True, timeout=120,
    )
    return len([ln for ln in p.stderr.splitlines() if ln.strip()])


def _structural_similarity_to_ref(frame_bgr: np.ndarray, ref_path: Path) -> float | None:
    """结合梯度结构相关 + ORB 局部特征匹配评估参考图场景结构一致性。"""
    ref = cv2.imread(str(ref_path))
    if ref is None:
        return None
    f_gray = cv2.cvtColor(cv2.resize(frame_bgr, (320, 180)), cv2.COLOR_BGR2GRAY)
    r_gray = cv2.cvtColor(cv2.resize(ref, (320, 180)), cv2.COLOR_BGR2GRAY)

    gx1 = cv2.Sobel(f_gray, cv2.CV_32F, 1, 0, ksize=3)
    gy1 = cv2.Sobel(f_gray, cv2.CV_32F, 0, 1, ksize=3)
    mag1 = np.hypot(gx1, gy1).flatten()
    gx2 = cv2.Sobel(r_gray, cv2.CV_32F, 1, 0, ksize=3)
    gy2 = cv2.Sobel(r_gray, cv2.CV_32F, 0, 1, ksize=3)
    mag2 = np.hypot(gx2, gy2).flatten()
    denom = float(np.linalg.norm(mag1) * np.linalg.norm(mag2)) + 1e-6
    grad_cos = float(np.dot(mag1, mag2) / denom)

    orb = cv2.ORB_create(nfeatures=300)
    kp1, des1 = orb.detectAndCompute(f_gray, None)
    kp2, des2 = orb.detectAndCompute(r_gray, None)
    orb_score = 0.0
    if des1 is not None and des2 is not None and len(kp1) >= 8 and len(kp2) >= 8:
        bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
        matches = bf.match(des1, des2)
        good = [m for m in matches if m.distance < 48]
        orb_score = min(1.0, len(good) / max(12.0, min(len(kp1), len(kp2)) * 0.25))

    return round(0.6 * grad_cos + 0.4 * orb_score, 4)


def review_generated_video(
    video_path: Path,
    *,
    reference_image: Path | None = None,
    character_portrait: Path | None = None,
    character_portraits: dict[str, Path] | None = None,
    style: str = "realistic_cinema",
    require_audio: bool = False,
    min_duration_s: float = 1.5,
    expected_wh: tuple[int, int] | None = None,
) -> ShotReviewReport:
    video_path = Path(video_path)
    if not video_path.is_file():
        raise FileNotFoundError(f"待审片视频不存在: {video_path}")

    decode_errs = _count_decode_errors(video_path)
    audio_metrics = probe_audio_metrics(video_path)

    cap = cv2.VideoCapture(str(video_path))
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    step = max(1, total_frames // 36) if total_frames > 36 else 1
    sampled_grays: list[np.ndarray] = []
    sampled_sats: list[tuple[float, float]] = []
    first_bgr: np.ndarray | None = None
    black_cnt = 0
    sharp_vals: list[float] = []

    idx = 0
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        if idx % step == 0:
            if first_bgr is None:
                first_bgr = frame.copy()
            small = cv2.resize(frame, (320, 180))
            g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            sampled_sats.append((round(idx / max(1.0, fps), 2), float(np.mean(hsv[:, :, 1]))))
            if float(g.mean()) < 6.0:
                black_cnt += 1
            sharp_vals.append(float(cv2.Laplacian(g, cv2.CV_64F).var()))
            sampled_grays.append(g)
        idx += 1
    cap.release()

    duration_s = round(idx / max(1.0, fps), 3)
    n_s = max(1, len(sampled_grays))
    black_ratio = round(black_cnt / n_s, 4)

    frozen_cnt = 0
    flow_mags: list[float] = []
    flicker_vals: list[float] = []
    for a, b in zip(sampled_grays, sampled_grays[1:]):
        diff = float(np.mean(np.abs(a.astype(np.float32) - b.astype(np.float32))))
        if diff < 0.35:
            frozen_cnt += 1
        flicker_vals.append(abs(float(a.mean()) - float(b.mean())))
        flow = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 2, 11, 2, 5, 1.1, 0)
        flow_mags.append(float(np.mean(np.hypot(flow[..., 0], flow[..., 1]))))

    frozen_ratio = round(frozen_cnt / max(1, len(sampled_grays) - 1), 4)
    mean_sharp = round(float(np.mean(sharp_vals)), 1) if sharp_vals else 0.0
    flicker = round(float(np.mean(flicker_vals)), 3) if flicker_vals else 0.0
    mean_flow = round(float(np.mean(flow_mags)), 3) if flow_mags else 0.0
    ref_match = (
        _structural_similarity_to_ref(first_bgr, reference_image)
        if (first_bgr is not None and reference_image and reference_image.is_file())
        else None
    )

    # 异常黑白跳变检测（主体为彩色影片时局部突然去色）
    med_sat = float(np.median([s for _, s in sampled_sats])) if sampled_sats else 0.0
    bw_jump_ts = [ts for ts, s in sampled_sats if med_sat > 30.0 and s < 10.0]

    # Tier 3 人物/风格一致性检测（按画风选择恰当模型，自然风景不做人脸检测）
    identity_metrics: dict[str, Any] = {}
    if style == "natural_landscape":
        identity_metrics = {"method": "skipped_natural_landscape", "passed": True}
    elif style == "handdrawn_anime":
        identity_metrics = evaluate_anime_style_consistency(
            video_path, reference_sheet=character_portrait or reference_image
        )
    elif character_portraits:
        identity_metrics = evaluate_video_character_identities(video_path, character_portraits)
    else:
        identity_metrics = evaluate_video_character_identity(
            video_path, reference_portrait=character_portrait
        )

    defects: list[dict[str, Any]] = []
    patches: list[str] = []

    # Tier 1: 技术完整性
    t1_issues: list[str] = []
    if decode_errs > 0:
        t1_issues.append(f"FFmpeg 解码错误 {decode_errs} 处")
        defects.append({"tier": 1, "type": "decode_error", "severity": "critical", "detail": t1_issues[-1]})
    if duration_s < min_duration_s:
        t1_issues.append(f"实测时长 {duration_s}s 低于最低要求 {min_duration_s}s")
        defects.append({"tier": 1, "type": "duration_short", "severity": "critical", "detail": t1_issues[-1]})
    if expected_wh and (w != expected_wh[0] or h != expected_wh[1]):
        t1_issues.append(f"实测 {w}x{h} != 要求 {expected_wh[0]}x{expected_wh[1]}")
        defects.append({"tier": 1, "type": "resolution_mismatch", "severity": "critical", "detail": t1_issues[-1]})
    if black_ratio > 0.15:
        t1_issues.append(f"黑帧比例 {black_ratio:.1%} 过高")
        defects.append({"tier": 1, "type": "black_frames", "severity": "high", "detail": t1_issues[-1]})
        patches.append("brighter balanced cinematic exposure, avoid dark crushed frames")
    if require_audio and (not audio_metrics.get("has_audio") or not audio_metrics.get("non_silent")):
        t1_issues.append(f"成片缺失有效非静音音轨: {audio_metrics}")
        defects.append({"tier": 1, "type": "missing_or_silent_audio", "severity": "critical", "detail": t1_issues[-1]})

    # Tier 2: 视觉与动作质量
    t2_issues: list[str] = []
    if frozen_ratio > 0.45:
        t2_issues.append(f"冻结帧比例 {frozen_ratio:.1%} 过高，动态不足")
        defects.append({"tier": 2, "type": "frozen_motion", "severity": "high", "detail": t2_issues[-1]})
        patches.append("clear continuous natural subject motion and gentle cinematic camera movement")
    if flicker > 12.0:
        t2_issues.append(f"帧间亮度闪烁 {flicker} 偏高")
        defects.append({"tier": 2, "type": "temporal_flicker", "severity": "medium", "detail": t2_issues[-1]})
        patches.append("temporally stable lighting, locked exposure, zero flicker")
    if mean_sharp < 12.0:
        t2_issues.append(f"画面清晰度 {mean_sharp} 偏低")
        defects.append({"tier": 2, "type": "low_sharpness", "severity": "medium", "detail": t2_issues[-1]})
        patches.append("crisp optical focus, fine natural textures, zero motion blur")
    if bw_jump_ts:
        t2_issues.append(f"检测到异常黑白去色跳变时间点: {bw_jump_ts[:6]}")
        defects.append({"tier": 2, "type": "abnormal_bw_jump", "severity": "high", "detail": t2_issues[-1]})
        patches.append("consistent color grading throughout shot, no sudden black-and-white desaturation")

    # Tier 3: 人物与场景连续性
    t3_issues: list[str] = []
    if ref_match is not None and ref_match < 0.22:
        t3_issues.append(f"与首帧/参考图结构匹配度偏低 ({ref_match})")
        defects.append({"tier": 3, "type": "ref_drift", "severity": "medium", "detail": t3_issues[-1]})
        patches.append("strictly preserve character identity, wardrobe, and scene layout from reference image")
    if (character_portrait or character_portraits) and identity_metrics.get("passed") is None:
        t3_issues.append("人物身份检测证据不足，需要重新采样或人工复核")
    if identity_metrics.get("passed") is False:
        t3_issues.append(f"人物/角色跨帧一致性未达阈值: {identity_metrics}")
        defects.append({"tier": 3, "type": "character_identity_drift", "severity": "high", "detail": t3_issues[-1]})
        patches.append("lock exact facial identity, hair, age, and wardrobe from Picture 1 reference sheet")

    # Tier 4: 剧情、表演与声音质量（自动化可测部分 + 明确标记需人工复核部分）
    t4_issues: list[str] = []
    if require_audio and not audio_metrics.get("non_silent"):
        t4_issues.append("缺少真实可听对白/环境音/配乐内容")

    tiers = {
        "tier1_technical_integrity": {
            "passed": len(t1_issues) == 0,
            "issues": t1_issues,
            "decode_errors": decode_errs,
            "resolution": f"{w}x{h}",
            "duration_s": duration_s,
            "has_non_silent_audio": bool(audio_metrics.get("non_silent")),
        },
        "tier2_visual_and_motion": {
            "passed": len(t2_issues) == 0,
            "issues": t2_issues,
            "mean_sharpness": mean_sharp,
            "temporal_flicker": flicker,
            "mean_motion_flow": mean_flow,
            "abnormal_bw_timestamps_s": bw_jump_ts,
        },
        "tier3_character_and_scene_continuity": {
            "passed": len(t3_issues) == 0,
            "issues": t3_issues,
            "ref_structural_match": ref_match,
            "identity_metrics": identity_metrics,
        },
        "tier4_narrative_acting_and_audio": {
            "automated_audio_passed": bool(audio_metrics.get("non_silent")) if require_audio else None,
            "human_visual_review_required": True,
            "issues": t4_issues,
            "note": "剧情连贯性、表演自然度与参考片主观观感差距必须结合人工抽帧复核确认，不得仅凭自动指标宣称达标。",
        },
    }

    has_critical = any(d["severity"] == "critical" for d in defects)
    has_high = any(d["severity"] == "high" for d in defects)
    passed = (not has_critical) and (not has_high)

    scores = {
        "technical_integrity": 9.5 if tiers["tier1_technical_integrity"]["passed"] else 4.0,
        "visual_sharpness": round(min(9.5, max(4.0, 5.0 + mean_sharp / 80.0)), 1),
        "motion_continuity": round(min(9.5, max(4.0, 8.8 - frozen_ratio * 6.0 - max(0.0, flicker - 4.0) * 0.25)), 1),
        "character_scene_consistency": round(
            min(9.5, max(4.0, 5.0 + (identity_metrics.get("median_sim_to_ref") or ref_match or 0.45) * 6.0)),
            1,
        ),
        "audio_mix_completeness": 9.0 if audio_metrics.get("non_silent") else 0.0,
    }

    return ShotReviewReport(
        video_path=str(video_path),
        passed=passed,
        decode_errors=decode_errs,
        duration_s=duration_s,
        width=w,
        height=h,
        fps=round(fps, 3),
        frame_count=idx,
        black_frame_ratio=black_ratio,
        frozen_frame_ratio=frozen_ratio,
        mean_sharpness=mean_sharp,
        temporal_flicker=flicker,
        mean_motion_flow=mean_flow,
        ref_structural_match=ref_match,
        defects=defects,
        suggested_prompt_patch=", ".join(patches),
        scores_10=scores,
        tiers=tiers,
        audio_metrics=audio_metrics,
        identity_metrics=identity_metrics,
        review_provenance={
            "automated_metrics": True,
            "vlm_assessment": "not_run_in_local_opencv_pass",
            "human_review": "pending_visual_contact_sheet_inspection",
        },
    )
