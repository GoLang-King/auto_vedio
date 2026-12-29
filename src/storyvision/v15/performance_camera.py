"""StoryVision V15.0 — 人物表演事件系统、摄影意图系统与相机/主体运动分离估计算法。

彻底替代 V14.2 的全局模板化强制构图与单一光流规则：
1. 三分法、居中、侧脸、静止镜头均由具体镜头叙事目的决定，允许具有叙事意义的静止表演镜头；
2. 通过背景特征点仿射变换（RANSAC）真实分离全局摄影机运动（推/拉/摇/移）与前景人物位移，
   禁止仅凭人脸宽度变化一刀切误判推镜漂移；
3. 根据镜头摄影意图（CameraIntent）自适应判定运镜是否合格。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np

CameraMovementType = Literal[
    "static_tripod",
    "dolly_in",
    "dolly_out",
    "tracking_follow",
    "pan",
    "lateral_truck",
    "handheld",
    "pov",
    "shot_reverse_shot",
]


@dataclass
class PerformanceEvent:
    character_id: str
    character_desc_en: str
    motivation: str
    emotion_start: str
    emotion_end: str
    eyeline_target: str
    prep_action_en: str
    execute_action_en: str
    settle_action_en: str
    breath_and_pause: str = "natural subtle breathing with brief realistic beat"
    prop_contact_en: str = ""
    reaction_to: str = ""
    intentional_still: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CameraIntent:
    movement: CameraMovementType = "static_tripod"
    framing: str = "medium"  # establishing | full_body | medium | two_shot_dialogue | medium_closeup | emotional_closeup
    composition_rule: str = "motivated_by_story"  # centered_confrontation | rule_of_thirds | over_the_shoulder | symmetrical_stillness
    lens_mm: int = 35
    aperture_fstop: str = "f/5.6"
    eyeline_axis: str = "screen_left_to_right"
    zoom_expected: bool = False
    pan_expected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compile_intent_driven_prompt(
    *,
    scene_context_en: str,
    lighting_en: str,
    camera: CameraIntent,
    performance: PerformanceEvent | None = None,
    has_empty_scene_ref: bool = True,
    has_character_ref: bool = True,
    vfx_note_en: str = "",
) -> dict[str, str]:
    """根据具体镜头意图编译无模板化、尊重静镜与运镜意图的真实推理提示词。"""
    if has_empty_scene_ref and has_character_ref:
        ref_clause = (
            "Preserve the exact architectural layout, materials, and lighting of <Picture 1>. "
            "Place the person from <Picture 2> into this space keeping their exact face, hair, and wardrobe "
            "while completely ignoring the background of <Picture 2>."
        )
    elif has_empty_scene_ref:
        ref_clause = "Animate <Picture 1> preserving architectural geometry, textures, and lighting physics."
    else:
        ref_clause = "Maintain coherent real-world space, perspective, and lighting."

    comp_map = {
        "centered_confrontation": "centered symmetrical framing for direct emotional weight",
        "over_the_shoulder": "over-the-shoulder two-person framing preserving spatial axis",
        "symmetrical_stillness": "quiet balanced tripod composition holding narrative tension",
        "rule_of_thirds": "natural off-center rule-of-thirds staging with clear spatial depth",
    }
    comp_clause = comp_map.get(camera.composition_rule, "grounded naturalistic cinema composition")

    cam_map = {
        "static_tripod": "locked steady tripod camera, constant focal length",
        "dolly_in": "smooth intentional slow dolly-in toward the subject",
        "dolly_out": "smooth intentional slow dolly-out revealing the surrounding space",
        "tracking_follow": "calibrated lateral tracking camera matching subject walking pace",
        "pan": "smooth horizontal tripod pan following the eyeline",
        "lateral_truck": "steady lateral crab-dolly movement showing foreground-background parallax",
        "handheld": "subtle documentary handheld camera breathing",
        "pov": "grounded first-person perspective camera",
        "shot_reverse_shot": "motivated over-the-shoulder reverse-angle framing preserving 180-degree eyeline axis",
    }
    cam_clause = cam_map.get(camera.movement, "steady cinema camera")

    if performance is not None:
        if performance.intentional_still:
            motion_clause = (
                f"Quiet intentional stillness: {performance.prep_action_en}; "
                f"subtle micro-shift: {performance.execute_action_en}; {performance.breath_and_pause}. "
                f"Emotion shifts from {performance.emotion_start} to {performance.emotion_end}, gazing toward {performance.eyeline_target}."
            )
        else:
            prop_part = f" Prop interaction: {performance.prop_contact_en}." if performance.prop_contact_en else ""
            motion_clause = (
                f"Prep: {performance.prep_action_en}. Action: {performance.execute_action_en}. "
                f"Settle: {performance.settle_action_en}.{prop_part} "
                f"Emotion: {performance.emotion_start} -> {performance.emotion_end}, eyeline: {performance.eyeline_target}."
            )
        subj_clause = f"Subject ({performance.character_desc_en}): {motion_clause}"
    else:
        subj_clause = "Environment-led natural physical motion without stray foreground characters."

    vfx_part = f" Practical visual effect: {vfx_note_en}." if vfx_note_en else ""
    pos = (
        f"{ref_clause} Location: {scene_context_en}. Lighting: {lighting_en}. "
        f"Optics: {camera.lens_mm}mm cinema lens at {camera.aperture_fstop}, {comp_clause}, {cam_clause}. "
        f"{subj_clause}{vfx_part}"
    )

    neg_parts = [
        "plastic skin, studio front flash mismatched with environment, warped buildings, melting windows, extra fingers, watermark",
    ]
    if not camera.zoom_expected and camera.movement in ("static_tripod", "shot_reverse_shot"):
        neg_parts.append("unintended camera zoom-in, focal length creep")
    if camera.framing in ("establishing", "full_body", "medium", "two_shot_dialogue"):
        neg_parts.append("heavy portrait bokeh, featureless blurred background color blobs")
    return {"positive_prompt": " ".join(pos.split()), "negative_prompt": ", ".join(neg_parts)}


def estimate_camera_vs_subject_motion(
    video_path: Path,
    *,
    sample_count: int = 12,
) -> dict[str, Any]:
    """利用外圈背景稀疏特征点仿射变换（RANSAC）真实分离全局相机运动（缩放/平移）与前景主体运动。"""
    cap = cv2.VideoCapture(str(video_path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    step = max(1, total // max(2, sample_count))
    grays: list[np.ndarray] = []
    idx = 0
    while True:
        ok, fr = cap.read()
        if not ok or fr is None:
            break
        if idx % step == 0:
            grays.append(cv2.cvtColor(cv2.resize(fr, (320, 180)), cv2.COLOR_BGR2GRAY))
        idx += 1
    cap.release()
    if len(grays) < 2:
        return {"available": False, "reason": "insufficient_frames"}

    h, w = grays[0].shape
    bg_mask = np.ones((h, w), dtype=np.uint8) * 255
    bg_mask[int(h * 0.22) : int(h * 0.85), int(w * 0.28) : int(w * 0.72)] = 0

    cum_scale = 1.0
    pan_xs: list[float] = []
    pan_ys: list[float] = []
    subj_residuals: list[float] = []

    for ga, gb in zip(grays, grays[1:]):
        pts_a = cv2.goodFeaturesToTrack(ga, maxCorners=120, qualityLevel=0.02, minDistance=8, mask=bg_mask)
        dx, dy, sc = 0.0, 0.0, 1.0
        if pts_a is not None and len(pts_a) >= 8:
            pts_b, status, _ = cv2.calcOpticalFlowPyrLK(ga, gb, pts_a, None)
            if pts_b is not None and status is not None:
                good_a = pts_a[status.flatten() == 1]
                good_b = pts_b[status.flatten() == 1]
                if len(good_a) >= 6:
                    M, _ = cv2.estimateAffinePartial2D(good_a, good_b, method=cv2.RANSAC, ransacReprojThreshold=2.5)
                    if M is not None:
                        sc = float(np.hypot(M[0, 0], M[0, 1]))
                        dx, dy = float(M[0, 2]), float(M[1, 2])
                        if 0.88 <= sc <= 1.12:
                            cum_scale *= sc
                        pan_xs.append(dx)
                        pan_ys.append(dy)

        # 用整帧光流减去背景平移量，得到真实的前景主体独立运动幅度
        flow = cv2.calcOpticalFlowFarneback(ga, gb, None, 0.5, 2, 11, 2, 5, 1.1, 0)
        subj_fx = flow[int(h * 0.22) : int(h * 0.85), int(w * 0.28) : int(w * 0.72), 0] - dx
        subj_fy = flow[int(h * 0.22) : int(h * 0.85), int(w * 0.28) : int(w * 0.72), 1] - dy
        subj_residuals.append(float(np.mean(np.hypot(subj_fx, subj_fy))))

    total_pan_x = round(float(np.sum(pan_xs)), 2) if pan_xs else 0.0
    total_pan_y = round(float(np.sum(pan_ys)), 2) if pan_ys else 0.0
    med_subj_motion = round(float(np.median(subj_residuals)), 4) if subj_residuals else 0.0
    cum_scale_r = round(cum_scale, 4)

    # 判断实际观测到的相机运动类型
    if abs(cum_scale_r - 1.0) > 0.09:
        observed_cam = "dolly_in_or_zoom_in" if cum_scale_r > 1.0 else "dolly_out_or_zoom_out"
    elif abs(total_pan_x) > 14.0:
        observed_cam = "pan_or_track_horizontal"
    elif abs(total_pan_y) > 12.0:
        observed_cam = "tilt_vertical"
    else:
        observed_cam = "static_or_subtle_handheld"

    return {
        "available": True,
        "cumulative_bg_scale": cum_scale_r,
        "total_bg_pan_x_px": total_pan_x,
        "total_bg_pan_y_px": total_pan_y,
        "subject_independent_motion_med": med_subj_motion,
        "observed_camera_motion": observed_cam,
    }
