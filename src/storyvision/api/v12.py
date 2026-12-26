"""StoryVision V12.0 电影级导演、策略、审片与帧级检视 API 路由。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from storyvision.core.audio.sound_studio_v12 import (
    DialogueLine,
    MixTrackGains,
    mux_video_with_soundtrack,
    produce_film_soundtrack,
)
from storyvision.core.director.film_director_v12 import plan_film_v12
from storyvision.domains.video_strategies import STRATEGIES_V12, decide_execution_route
from storyvision.prompts.engine import get_prompt_engine
from storyvision.visual_quality.auto_review import review_generated_video

router = APIRouter(prefix="/api/v12", tags=["v12.1"])


@router.get("/strategies")
def api_v12_strategies(style: str = "realistic_cinema", mode: str = "local") -> dict[str, Any]:
    decision = decide_execution_route(style, requested_mode=mode)
    return {
        "strategies": {k: v.to_dict() for k, v in STRATEGIES_V12.items()},
        "routing_decision": decision.to_dict(),
    }


@router.get("/reference-templates")
def api_v12_reference_templates() -> dict[str, Any]:
    tpl_path = Path("/home/user/projects/pyproject/auto_vedio/docs/v12.0/references/reusable_templates.json")
    if not tpl_path.is_file():
        return {"templates": {}, "available": False}
    data = json.loads(tpl_path.read_text("utf-8"))
    return {"available": True, "count": len(data), "templates": data}


class DirectorPlanV12Body(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=120)
    story_or_concept: str = Field(min_length=6, max_length=24000)
    style: str = "realistic_cinema"
    target_duration_s: float = Field(default=60.0, ge=12.0, le=360.0)
    reference_template_id: str | None = None
    use_llm: bool = True


@router.post("/director/plan")
def api_v12_director_plan(body: DirectorPlanV12Body) -> dict[str, Any]:
    """调用 11 角色专业 AI 导演系统动态规划变长多镜头，并同步写入 PromptEngine 时间轴。"""
    plan = plan_film_v12(
        title=body.title,
        story_or_concept=body.story_or_concept,
        style=body.style,
        target_duration_s=body.target_duration_s,
        reference_template_id=body.reference_template_id,
        use_llm=body.use_llm,
    )
    shots_for_engine = [
        {
            "shot_id": s["shot_id"],
            "duration_s": s["duration_s"],
            "description": s["video_prompt"],
            "camera": s["camera_motion"],
            "shot_size": s["shot_size"],
        }
        for s in plan["shots"]
    ]
    tl = get_prompt_engine().build_project_plan(
        project_id=body.project_id,
        user_intent=f"{body.title}: {body.story_or_concept[:500]}",
        style=body.style,
        shots_input=shots_for_engine,
        engine="ref2va",
        fps=24,
        use_llm=False,
    )
    return {"director_plan": plan, "prompt_timeline": tl}


class ReviewVideoBody(BaseModel):
    video_path: str = Field(min_length=1, max_length=1000)
    reference_image: str | None = None
    character_portrait: str | None = None
    character_portraits: dict[str, str] = Field(default_factory=dict, max_length=32)
    style: str = "realistic_cinema"
    require_audio: bool = False
    min_duration_s: float = Field(default=1.5, ge=0.5, le=600.0)


@router.post("/review/video")
def api_v12_review_video(body: ReviewVideoBody) -> dict[str, Any]:
    vp = Path(body.video_path)
    if not vp.is_file():
        raise HTTPException(404, f"视频文件不存在: {body.video_path}")
    ref = Path(body.reference_image) if body.reference_image else None
    portrait = Path(body.character_portrait) if body.character_portrait else None
    rep = review_generated_video(
        vp,
        reference_image=ref,
        character_portrait=portrait,
        character_portraits={role: Path(path) for role, path in body.character_portraits.items()},
        style=body.style,
        require_audio=body.require_audio,
        min_duration_s=body.min_duration_s,
    )
    return {"review": rep.to_dict()}


class DialogueLineInput(BaseModel):
    line_id: str = "L01"
    shot_id: str = "S01"
    speaker_id: str = "CHAR_01"
    speaker_name: str = "角色"
    text: str = Field(min_length=1, max_length=500)
    start_s: float = Field(default=0.3, ge=0.0)
    max_duration_s: float = Field(default=4.0, gt=0.2)
    gender_hint: str = ""
    is_narration: bool = False


class ProduceAudioBody(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    total_duration_s: float = Field(default=15.0, ge=2.0, le=600.0)
    style: str = "realistic_cinema"
    mood: str = "nostalgia"
    ambience_recipe: str = "rain"
    characters: list[dict[str, Any]] = Field(default_factory=list)
    dialogue_lines: list[DialogueLineInput] = Field(default_factory=list)
    foley_cues: list[dict[str, Any]] = Field(default_factory=list)
    music_file: str | None = None
    dialogue_db: float = 0.0
    ambience_db: float = -16.0
    foley_db: float = -12.0
    music_db: float = -14.0
    ducking_db: float = -10.5


@router.post("/audio/produce")
def api_v12_audio_produce(body: ProduceAudioBody) -> dict[str, Any]:
    """生成四轨影视声音工程（锁定角色中文TTS + SRT字幕 + 环境音 + 拟音 + 配乐 + 自动避让混音）。"""
    safe_pid = "".join(c for c in body.project_id if c.isalnum() or c in ("-", "_")) or "audio_proj"
    out_dir = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v12.1/audio_projects") / safe_pid
    lines = [
        DialogueLine(
            line_id=d.line_id,
            shot_id=d.shot_id,
            speaker_id=d.speaker_id,
            speaker_name=d.speaker_name,
            text=d.text,
            start_s=d.start_s,
            max_duration_s=d.max_duration_s,
            gender_hint=d.gender_hint,
            is_narration=d.is_narration,
        )
        for d in body.dialogue_lines
    ]
    gains = MixTrackGains(
        dialogue_db=body.dialogue_db,
        ambience_db=body.ambience_db,
        foley_db=body.foley_db,
        music_db=body.music_db,
        ducking_db=body.ducking_db,
    )
    m = produce_film_soundtrack(
        out_dir=out_dir,
        total_duration_s=body.total_duration_s,
        style=body.style,
        mood=body.mood,
        ambience_recipe=body.ambience_recipe,
        characters=body.characters,
        dialogue_lines=lines,
        foley_cues=body.foley_cues,
        music_file=Path(body.music_file) if body.music_file else None,
        gains=gains,
    )
    return {"sound_manifest": m}


@router.get("/audio/stream")
def api_v12_audio_stream(audio_path: str = Query(..., min_length=1)):
    """工作台多轨音频试听流。"""
    ap = Path(audio_path).resolve()
    allowed_roots = (
        Path("/home/user/projects/pyproject/auto_vedio/artifacts").resolve(),
        Path("/home/user/projects/pyproject/auto_vedio/docs").resolve(),
    )
    if not ap.is_file() or not any(ap.is_relative_to(r) for r in allowed_roots):
        raise HTTPException(404, "音频文件不存在或不在允许目录内")
    media_type = "audio/wav" if ap.suffix.lower() == ".wav" else "audio/mp4" if ap.suffix.lower() == ".m4a" else "audio/mpeg"
    return FileResponse(str(ap), media_type=media_type)


class MuxAudioBody(BaseModel):
    video_path: str = Field(min_length=1, max_length=1000)
    audio_path: str = Field(min_length=1, max_length=1000)
    out_path: str = Field(min_length=1, max_length=1000)


@router.post("/audio/mux")
def api_v12_audio_mux(body: MuxAudioBody) -> dict[str, Any]:
    vp = Path(body.video_path).resolve()
    ap = Path(body.audio_path).resolve()
    op = Path(body.out_path).resolve()
    allowed_root = Path("/home/user/projects/pyproject/auto_vedio/artifacts").resolve()
    if not vp.is_file() or not ap.is_file() or not op.is_relative_to(allowed_root):
        raise HTTPException(400, "输入视频/音频不存在或输出路径不在 artifacts 目录内")
    metrics = mux_video_with_soundtrack(vp, ap, op)
    return {"out_path": str(op), "audio_metrics": metrics}


@router.get("/frame-image")
def api_v12_extract_frame_image(
    video_path: str = Query(..., min_length=1),
    frame_index: int = Query(0, ge=0),
    fps: float = Query(24.0, gt=0.0, le=120.0),
):
    """按帧号从真实本地视频抽取单帧 JPEG，支持工作台拖动时间轴查看任意帧真实图片。"""
    vp = Path(video_path).resolve()
    allowed_roots = (
        Path("/home/user/projects/pyproject/auto_vedio/artifacts").resolve(),
        Path("/home/user/projects/pyproject/auto_vedio/docs").resolve(),
    )
    if not vp.is_file() or not any(vp.is_relative_to(r) for r in allowed_roots):
        raise HTTPException(404, "视频文件不存在或不在允许的产物目录内")
    ts = max(0.0, frame_index / fps)
    p = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-ss", f"{ts:.3f}", "-i", str(vp),
            "-frames:v", "1", "-vf", "scale=640:-2", "-f", "image2", "-vcodec", "mjpeg", "pipe:1",
        ],
        capture_output=True,
        timeout=15,
    )
    if p.returncode != 0 or not p.stdout:
        raise HTTPException(422, "无法抽取指定帧画面")
    return Response(content=p.stdout, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})
