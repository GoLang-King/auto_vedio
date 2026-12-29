"""StoryVision V15.0 — 跨镜头连续性状态机 (`SceneState` / `ShotState`) 与空场景人物污染检查。

严格执行任务书第 5、7 节要求：
1. 空场景母板入库前必须经过人物污染检测 (`verify_empty_scene_clean`)，防止含明显人物的图片冒充空场景；
2. 追踪跨镜头 `SceneState`（建筑结构、道具坐标、光源位置色温、180°轴线）与 `ShotState`
   （人物身份/服装/站位/朝向、道具归属、情绪、视线方向、动作完成状态、对白延续）；
3. 智能决定下一镜头的真实条件输入：正反打和景别切换严禁机械拿上一镜尾帧当下一镜首帧，
   而是切换为对应机位的空场景母板 + 锁定角色定妆照 + 状态继承提示词。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2


@dataclass
class SceneState:
    scene_id: str
    location_name: str
    empty_master_plate: str
    angle_plates: dict[str, str] = field(default_factory=dict)  # front / reverse / side / wide
    light_direction_and_temp: str = ""
    axis_180_rule: str = "Character A screen-left looking right; Character B screen-right looking left"
    prop_positions: dict[str, str] = field(default_factory=dict)
    background_events: list[str] = field(default_factory=list)
    ambient_soundscape: str = "rain"
    clean_plate_verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ShotState:
    shot_id: str
    scene_id: str
    framing: str
    camera_angle_key: str  # wide | front | reverse | side
    character_ids: list[str]
    wardrobe_by_char: dict[str, str] = field(default_factory=dict)
    position_and_facing: dict[str, str] = field(default_factory=dict)
    prop_ownership: dict[str, str] = field(default_factory=dict)
    emotion_end: dict[str, str] = field(default_factory=dict)
    eyeline_by_char: dict[str, str] = field(default_factory=dict)
    action_end_state: str = ""
    dialogue_carryover: str = ""
    rendered_video_path: str = ""
    end_frame_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def verify_empty_scene_clean(image_path: Path, *, max_face_width_ratio: float = 0.045) -> dict[str, Any]:
    """对空场景母板执行人物污染检测（YuNet 人脸检测），禁止含明显前景人物的图冒充空场景。"""
    p = Path(image_path)
    bgr = cv2.imread(str(p))
    if bgr is None:
        return {"clean": False, "reason": f"无法读取图片: {p}", "faces_detected": 0}
    h, w = bgr.shape[:2]
    try:
        from storyvision.visual_quality.identity_sface import SFaceIdentityEvaluator, models_available
        if not models_available():
            return {"clean": None, "reason": "yunet_model_unavailable", "faces_detected": 0}
        ev = SFaceIdentityEvaluator(score_threshold=0.52)
        res = ev.extract_primary_face(bgr)
        if not res.detected or not res.bbox:
            return {"clean": True, "faces_detected": 0, "max_face_width_ratio": 0.0}
        ratio = round(float(res.bbox[2]) / max(1.0, float(w)), 4)
        contaminated = ratio > max_face_width_ratio
        return {
            "clean": not contaminated,
            "faces_detected": res.face_count,
            "max_face_width_ratio": ratio,
            "reason": "foreground_person_detected_in_empty_plate" if contaminated else "clean_or_tiny_distant_passerby",
        }
    except Exception as exc:
        return {"clean": None, "reason": f"check_error:{exc}", "faces_detected": 0}


def plan_next_shot_conditioning(
    *,
    scene: SceneState,
    prev_shot: ShotState | None,
    next_shot_id: str,
    next_framing: str,
    next_angle_key: str,
    next_character_ids: list[str],
    character_portraits: dict[str, str],
    is_reverse_cut: bool = False,
) -> dict[str, Any]:
    """根据前镜结束状态与镜头切换类型，决定下一镜的真实参考条件与继承约束。

    铁律：
    - 正反打 (`is_reverse_cut=True`) 或景别/机位切换时，严禁把上一镜尾帧当下一镜首帧；
    - 仅当同机位、同景别、同角色连续动作接续时，才允许使用上一镜尾帧衔接。
    """
    same_setup = (
        prev_shot is not None
        and prev_shot.scene_id == scene.scene_id
        and prev_shot.camera_angle_key == next_angle_key
        and prev_shot.framing == next_framing
        and (not is_reverse_cut)
        and bool(prev_shot.end_frame_path)
        and Path(prev_shot.end_frame_path).is_file()
    )

    scene_plate = scene.angle_plates.get(next_angle_key) or scene.empty_master_plate
    refs: list[str] = []
    use_first_frame = False
    mode = "scene_plate_plus_character_refs"

    if same_setup and prev_shot is not None:
        refs.append(prev_shot.end_frame_path)
        use_first_frame = True
        mode = "continuous_action_from_prev_end_frame"
    elif scene_plate and Path(scene_plate).is_file():
        refs.append(scene_plate)
        use_first_frame = False

    for cid in next_character_ids:
        cp = character_portraits.get(cid)
        if cp and Path(cp).is_file() and cp not in refs:
            refs.append(cp)

    inherited_constraints: list[str] = [
        f"Scene lighting locked: {scene.light_direction_and_temp}",
        f"180-degree axis: {scene.axis_180_rule}",
    ]
    if prev_shot is not None:
        for cid in next_character_ids:
            if cid in prev_shot.wardrobe_by_char:
                inherited_constraints.append(f"{cid} wardrobe unchanged: {prev_shot.wardrobe_by_char[cid]}")
            if cid in prev_shot.eyeline_by_char:
                inherited_constraints.append(f"{cid} eyeline continuity: {prev_shot.eyeline_by_char[cid]}")
        if prev_shot.prop_ownership:
            inherited_constraints.append(f"Prop continuity: {prev_shot.prop_ownership}")
        if prev_shot.action_end_state:
            inherited_constraints.append(f"Continue seamlessly from previous beat: {prev_shot.action_end_state}")

    return {
        "shot_id": next_shot_id,
        "conditioning_mode": mode,
        "ref_paths": refs,
        "use_first_frame": use_first_frame,
        "rejected_naive_prev_tail_carry": bool(prev_shot is not None and not same_setup),
        "inherited_constraints": inherited_constraints,
    }
