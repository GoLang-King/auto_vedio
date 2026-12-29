"""StoryVision V15.0 — 独立 100 分审片与有界自动重拍闭环引擎。

严格执行任务书第 10 节要求：
1. 7 维度 100 分评价体系：
   - visual_environment_realism: 20
   - narrative_and_emotion: 20（自动化仅提供可测客观依据，主观叙事与情绪保持 NEEDS_HUMAN_REVIEW 绝不自动伪造满分）
   - character_consistency: 15
   - performance_and_physics: 15
   - prompt_and_intent_adherence: 10
   - cinematography_and_editing: 10
   - audio_and_sync: 10
2. 自适应镜头类型：静止表演镜头不强制高光流；有意推镜不误判推镜漂移；自然风景跳过人脸评估。
3. 保留 PASS / REJECT / NEEDS_HUMAN_REVIEW / UNDETERMINED 状态，绝不将未知项自动转为通过。
4. 独立拒收条件（不可被其他高分抵消）+ 针对性修复动作推荐 + 重试预算上限。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from storyvision.core.audio.sound_studio_v12 import probe_audio_metrics
from storyvision.environment.quality_gate import review_environment_video
from storyvision.v15.performance_camera import CameraIntent, estimate_camera_vs_subject_motion
from storyvision.visual_quality.identity_sface import evaluate_video_character_identity

VerdictType = Literal["PASS", "REJECT", "NEEDS_HUMAN_REVIEW", "UNDETERMINED"]

WEIGHTS_100: dict[str, float] = {
    "visual_environment_realism": 20.0,
    "narrative_and_emotion": 20.0,
    "character_consistency": 15.0,
    "performance_and_physics": 15.0,
    "prompt_and_intent_adherence": 10.0,
    "cinematography_and_editing": 10.0,
    "audio_and_sync": 10.0,
}


@dataclass
class IndependentReviewResult:
    video_path: str
    verdict: VerdictType
    automated_score_80: float  # 80 分客观自动化可测部分（不含 20 分需人工/独立多模态审片的主观叙事分）
    narrative_human_slot_20: float | None  # 未人工/独立审片前保持 None，不自动给满分
    dimension_scores: dict[str, float | None]
    hard_rejections: list[dict[str, Any]] = field(default_factory=list)
    recommended_fix_actions: list[dict[str, str]] = field(default_factory=list)
    camera_motion_analysis: dict[str, Any] = field(default_factory=dict)
    environment_summary: dict[str, Any] = field(default_factory=dict)
    identity_summary: dict[str, Any] = field(default_factory=dict)
    audio_summary: dict[str, Any] = field(default_factory=dict)
    retry_budget_remaining: int = 2

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def independent_review_shot(
    video_path: Path,
    *,
    camera: CameraIntent | None = None,
    scene_type: str = "after_rain_city_street",
    reference_scene_plate: Path | None = None,
    character_portrait: Path | None = None,
    has_character: bool = True,
    intentional_still: bool = False,
    require_audio: bool = True,
    retry_budget_remaining: int = 2,
) -> IndependentReviewResult:
    """对真实生成视频执行独立 100 分评价体系与自适应拒收判定。"""
    vp = Path(video_path)
    cam = camera or CameraIntent()
    env_rep = review_environment_video(
        vp,
        framing_type=cam.framing,
        scene_type=scene_type,
        reference_scene_plate=reference_scene_plate,
        has_character=has_character,
        allow_zoom=cam.zoom_expected or cam.movement in ("dolly_in", "dolly_out"),
    )
    motion = estimate_camera_vs_subject_motion(vp)
    audio = probe_audio_metrics(vp)
    identity = (
        evaluate_video_character_identity(vp, reference_portrait=character_portrait)
        if has_character and scene_type != "natural_landscape"
        else {"method": "skipped_no_character", "passed": True}
    )

    hard_rejects: list[dict[str, Any]] = []
    fixes: list[dict[str, str]] = []

    # 1. 视觉与环境真实性 (20)
    s_env = round(20.0 * (env_rep.total_score_100 / 100.0), 2)
    for v in env_rep.veto_triggered:
        # 静止表演镜头自动豁免 stiff_static_motion，绝不模板化误杀
        if intentional_still and v["veto"] == "stiff_static_motion":
            continue
        # 若背景仿射缩放正常（非真实相机推镜，而是人物自然走近镜头），不误判推镜漂移
        if v["veto"] == "unintended_scale_zoom_drift" and motion.get("available"):
            if abs(float(motion.get("cumulative_bg_scale", 1.0)) - 1.0) < 0.08:
                continue
        hard_rejects.append({"code": v["veto"], "detail": v["detail"]})
        fixes.append({"action": "swap_reference" if "blur" in v["veto"] else "adjust_prompt", "reason": v["detail"]})

    # 2. 叙事与情绪 (20)：保留 None 待人工/独立评审，绝不自动伪造满分
    s_narrative = None

    # 3. 人物一致性 (15)
    if not has_character or scene_type == "natural_landscape":
        s_char = 15.0
    elif identity.get("passed") is False:
        med = identity.get("median_sim_to_ref") or 0.0
        s_char = round(15.0 * max(0.2, min(1.0, med / 0.45)), 2)
        hard_rejects.append({"code": "character_identity_drift", "detail": f"SFace 跨帧身份一致性失败: {identity}"})
        fixes.append({"action": "swap_reference", "reason": "更换高清晰正脸/3/4角锁定定妆照并验证预检分数"})
    else:
        intra = identity.get("median_intra_video_sim") or 0.85
        s_char = round(15.0 * min(1.0, max(0.5, float(intra))), 2)

    # 4. 表演与物理动作 (15)
    subj_m = float(motion.get("subject_independent_motion_med", 0.0)) if motion.get("available") else 0.0
    if intentional_still:
        s_perf = 13.5 if subj_m < 1.2 else 9.0
    else:
        s_perf = round(15.0 * min(1.0, max(0.35, 0.45 + subj_m * 0.65)), 2)

    # 5. 提示词与导演意图遵循 (10)
    s_intent = 8.5 if not hard_rejects else 5.0

    # 6. 摄影与剪辑 (10)：对比 CameraIntent 与 RANSAC 背景运动实测
    cam_ok = True
    if motion.get("available"):
        obs = motion.get("observed_camera_motion", "")
        if cam.movement == "static_tripod" and obs == "dolly_in_or_zoom_in" and not cam.zoom_expected:
            cam_ok = False
            hard_rejects.append({"code": "camera_intent_mismatch", "detail": f"要求固定机位，但背景仿射测得 {obs} (scale={motion.get('cumulative_bg_scale')})"})
            fixes.append({"action": "adjust_camera_params", "reason": "收紧固定机位约束并更换随机种子重拍"})
    s_cine = 9.0 if cam_ok else 4.5

    # 7. 声音与音画同步 (10)
    if require_audio:
        if not audio.get("has_audio") or not audio.get("non_silent"):
            s_audio = 0.0
            hard_rejects.append({"code": "missing_or_silent_audio", "detail": f"缺少有效非静音音轨: {audio}"})
            fixes.append({"action": "redub_audio", "reason": "使用声音事件时间轴重新合成四轨立体声音轨并封装"})
        else:
            s_audio = 8.8
    else:
        s_audio = 8.0 if audio.get("non_silent") else 5.0

    dim_scores: dict[str, float | None] = {
        "visual_environment_realism": s_env,
        "narrative_and_emotion": s_narrative,
        "character_consistency": s_char,
        "performance_and_physics": s_perf,
        "prompt_and_intent_adherence": s_intent,
        "cinematography_and_editing": s_cine,
        "audio_and_sync": s_audio,
    }
    auto_80 = round(sum(v for v in dim_scores.values() if v is not None), 2)

    if hard_rejects:
        verdict: VerdictType = "REJECT"
    elif auto_80 >= 62.0:
        verdict = "NEEDS_HUMAN_REVIEW"  # 自动化通过，但保留 20 分叙事/情绪待人工视觉复核确认
    else:
        verdict = "UNDETERMINED"

    return IndependentReviewResult(
        video_path=str(vp),
        verdict=verdict,
        automated_score_80=auto_80,
        narrative_human_slot_20=None,
        dimension_scores=dim_scores,
        hard_rejections=hard_rejects,
        recommended_fix_actions=fixes,
        camera_motion_analysis=motion,
        environment_summary={"score_100": env_rep.total_score_100, "bg_fg": env_rep.metrics.get("bg_to_fg_ratio"), "temp_cont": env_rep.metrics.get("temporal_bg_continuity_med")},
        identity_summary=identity,
        audio_summary=audio,
        retry_budget_remaining=retry_budget_remaining,
    )
