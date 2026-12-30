"""StoryVision V15.0 正式工作台 API 路由（模型路由、13项Skill、6层理解、独立审片、声音事件时间轴）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from storyvision.core.director.opencode_director import (
    get_director_model_state,
    set_director_model_profile,
)
from storyvision.v15.independent_review import independent_review_shot
from storyvision.v15.model_router import build_live_model_registry, route_model_for_shot
from storyvision.v15.performance_camera import CameraIntent
from storyvision.v15.skill_suite import V15_SKILLS, invoke_v15_skill
from storyvision.v15.social_drafts import (
    create_social_draft,
    list_social_drafts,
    probe_aitoearn_status,
    push_draft_to_aitoearn,
)
from storyvision.v15.sound_events import SoundEvent, build_sound_event_timeline_and_mix
from storyvision.v15.video_understanding import analyze_video_six_layers

router = APIRouter(prefix="/api/v15", tags=["v15.1"])


@router.get("/director/model")
def api_v15_get_director_model() -> dict[str, Any]:
    return get_director_model_state()


class SwitchDirectorModelBody(BaseModel):
    profile_id: str


@router.put("/director/model")
def api_v15_set_director_model(body: SwitchDirectorModelBody) -> dict[str, Any]:
    try:
        return set_director_model_profile(body.profile_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/drafts")
def api_v15_list_drafts() -> dict[str, Any]:
    return {
        "aitoearn": probe_aitoearn_status(),
        "drafts": list_social_drafts(),
    }


@router.get("/series")
def api_v15_series_registry() -> dict[str, Any]:
    from storyvision.v15.stateful_director_v152 import SERIES_REGISTRY
    return {"series": {k: v.to_dict() for k, v in SERIES_REGISTRY.items()}}


class WorkbenchProjectDraftBody(BaseModel):
    platform: str = "douyin"
    title: str = ""
    caption: str = ""
    hashtags: list[str] = Field(default_factory=list)


@router.post("/workbench/{pid}/draft")
def api_v15_create_draft_from_workbench_project(pid: str, body: WorkbenchProjectDraftBody) -> dict[str, Any]:
    from storyvision.api.workbench_runtime import project_dir, read
    if body.platform not in {"douyin", "xiaohongshu"}:
        raise HTTPException(400, "仅支持 douyin 或 xiaohongshu 平台")
    root = project_dir(pid)
    master_sel = read(root / "master-selection.json", {})
    mp4 = root / master_sel["file"] if master_sel.get("file") and (root / master_sel["file"]).is_file() else (root / f"{pid}_master.mp4")
    if not mp4.is_file():
        raise HTTPException(404, "当前项目尚未导出成片，请先点击『合成完整成片』")
    cover = root / f"{pid}_cover.jpg"
    meta = read(root / "project.json", {})
    plan = read(root / "director-plan.json", {})
    title = (body.title or meta.get("title") or (plan.get("bible") or {}).get("title") or pid).strip()
    caption = (body.caption or (plan.get("bible") or {}).get("logline") or title).strip()
    default_tags = ["沙雕动画", "虾仁动画", "搞笑日常"] if plan.get("v152_route") == "xiaren_2d" else ["灭霸小浣熊", "AI喜剧短剧", "写实CGI"]
    draft = create_social_draft(
        project_id=pid,
        platform=body.platform,  # type: ignore[arg-type]
        video_path=mp4,
        cover_path=cover if cover.is_file() else None,
        title=title,
        caption=caption,
        hashtags=body.hashtags or default_tags,
    )
    return push_draft_to_aitoearn(draft["draft_id"])


@router.post("/workbench/{pid}/takes/{take_id}/independent-review")
def api_v15_review_workbench_take(pid: str, take_id: str) -> dict[str, Any]:
    import json as _json
    from storyvision.api.workbench_runtime import project_dir, takes
    root = project_dir(pid)
    take = next((t for t in takes(pid) if t["take_id"] == take_id and t["kind"] == "video"), None)
    if not take:
        raise HTTPException(404, "未找到该视频镜头版本")
    vp = root / take["file"]
    if not vp.is_file():
        raise HTTPException(404, "视频文件不存在")
    res = independent_review_shot(
        vp,
        camera=CameraIntent(movement="static_tripod", framing="medium"),
        scene_type="ordinary_home_interior",
        has_character=True,
        intentional_still=False,
        require_audio=False,
    )
    out_d = res.to_dict()
    rdir = root / "v152_reviews"
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / f"{take_id}.json").write_text(_json.dumps(out_d, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return {"shot_id": take["shot_id"], "take_id": take_id, "review": out_d}


class CreateDraftBody(BaseModel):
    project_id: str
    platform: str = "douyin"
    video_path: str
    cover_path: str = ""
    title: str
    caption: str = ""
    hashtags: list[str] = Field(default_factory=list)
    ai_generated_declaration: str = "内容由 AI 辅助生成，仅供娱乐"
    review_passed: bool = True


@router.post("/drafts")
def api_v15_create_draft(body: CreateDraftBody) -> dict[str, Any]:
    if body.platform not in {"douyin", "xiaohongshu"}:
        raise HTTPException(400, "仅支持 douyin 或 xiaohongshu 平台")
    try:
        return create_social_draft(
            project_id=body.project_id,
            platform=body.platform,  # type: ignore[arg-type]
            video_path=Path(body.video_path),
            cover_path=Path(body.cover_path) if body.cover_path else None,
            title=body.title,
            caption=body.caption,
            hashtags=body.hashtags,
            ai_generated_declaration=body.ai_generated_declaration,
            review_passed=body.review_passed,
        )
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/drafts/{draft_id}/push-aitoearn")
def api_v15_push_draft(draft_id: str) -> dict[str, Any]:
    try:
        return push_draft_to_aitoearn(draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/models")
def api_v15_models(shot_category: str = "urban_live") -> dict[str, Any]:
    reg = build_live_model_registry()
    return {
        "registry": {k: v.to_dict() for k, v in reg.items()},
        "route": route_model_for_shot(shot_category),
    }


@router.get("/skills")
def api_v15_skills() -> dict[str, Any]:
    return {
        "count": len(V15_SKILLS),
        "skills": [
            {
                "skill_id": s.skill_id,
                "label_zh": s.label_zh,
                "input_keys": list(s.input_keys),
                "output_keys": list(s.output_keys),
            }
            for s in V15_SKILLS.values()
        ],
    }


class InvokeSkillBody(BaseModel):
    skill_id: str
    payload: dict[str, Any] = Field(default_factory=dict)


@router.post("/skills/invoke")
def api_v15_invoke_skill(body: InvokeSkillBody) -> dict[str, Any]:
    if body.skill_id not in V15_SKILLS:
        raise HTTPException(404, f"未知 V15 Skill: {body.skill_id}")
    log_p = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v15.0/skill_audit_log.jsonl")
    return invoke_v15_skill(body.skill_id, body.payload, audit_log_path=log_p)


class IndependentReviewBody(BaseModel):
    video_path: str
    framing: str = "medium"
    movement: str = "static_tripod"
    scene_type: str = "after_rain_city_street"
    has_character: bool = True
    intentional_still: bool = False
    require_audio: bool = False


@router.post("/review/independent")
def api_v15_independent_review(body: IndependentReviewBody) -> dict[str, Any]:
    vp = Path(body.video_path)
    if not vp.is_file():
        raise HTTPException(404, f"视频不存在: {body.video_path}")
    cam = CameraIntent(movement=body.movement, framing=body.framing)  # type: ignore[arg-type]
    res = independent_review_shot(
        vp,
        camera=cam,
        scene_type=body.scene_type,
        has_character=body.has_character,
        intentional_still=body.intentional_still,
        require_audio=body.require_audio,
    )
    return {"review": res.to_dict()}


class UnderstandVideoBody(BaseModel):
    video_path: str
    project_id: str = "ref_analysis"
    use_llm: bool = False


@router.post("/understand")
def api_v15_understand(body: UnderstandVideoBody) -> dict[str, Any]:
    vp = Path(body.video_path)
    if not vp.is_file():
        raise HTTPException(404, f"视频不存在: {body.video_path}")
    safe_pid = "".join(c for c in body.project_id if c.isalnum() or c in ("-", "_")) or "ref_analysis"
    out_dir = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v15.0/understanding") / safe_pid
    return analyze_video_six_layers(vp, out_dir=out_dir, use_llm=body.use_llm)


class SoundEventInput(BaseModel):
    event_id: str
    kind: str
    start_s: float
    duration_s: float
    description: str = ""
    speaker_id: str = ""
    speaker_name: str = ""
    text: str = ""
    emotion: str = "neutral"
    recipe: str = ""
    distance: str = "mid"


class SoundEventsMixBody(BaseModel):
    project_id: str = "v15_sound"
    total_duration_s: float = Field(default=8.0, ge=2.0, le=300.0)
    scene_type: str = "after_rain_city_street"
    music_mood: str = "none"
    music_seed: int = 1501
    characters: list[dict[str, Any]] = Field(default_factory=list)
    events: list[SoundEventInput] = Field(default_factory=list)


@router.post("/sound/events")
def api_v15_sound_events(body: SoundEventsMixBody) -> dict[str, Any]:
    safe_pid = "".join(c for c in body.project_id if c.isalnum() or c in ("-", "_")) or "v15_sound"
    out_dir = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v15.0/sound_projects") / safe_pid
    evs = [SoundEvent(**e.model_dump()) for e in body.events]
    return build_sound_event_timeline_and_mix(
        out_dir=out_dir,
        total_duration_s=body.total_duration_s,
        scene_type=body.scene_type,
        music_mood=body.music_mood,
        music_seed=body.music_seed,
        characters=body.characters,
        events=evs,
    )
