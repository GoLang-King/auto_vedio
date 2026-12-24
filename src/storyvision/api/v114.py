"""StoryVision V11.4 统一 API 路由层。

暴露以下 V11.4 核心能力供 React 专业影视工作台与自动化验收调用：
- 领域架构与 Provider 清单 (/api/v114/architecture)
- 三工作台会话隔离、一键「重新开始」、回调守卫与 SSE 实时事件流 (/api/sessions/*)
- 23 类专业影视 Skill Registry 查询、动态路由与真实调用 (/api/skills/*)
- 分层 Prompt Engine、帧级检视、区间/单帧/镜头编辑、版本对比与撤销重做 (/api/prompts/*)
- 爬虫/开放素材/配乐搜索、代理池健康检查与显式降级追踪 (/api/resilience/*)
- 反向分镜分析与导演规划闭环 (/api/storyboard/reverse)
- Ref2VA / Tela 0.5.4 引擎状态查询 (/api/v114/engine)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from storyvision.adapters.resilience import DEGRADATION_POLICIES, get_resilience_router
from storyvision.core.director.local_storyboard import analyze as reverse_analyze
from storyvision.domains.contracts import architecture_manifest
from storyvision.domains.sessions import VALID_WORKBENCHES, get_session_manager
from storyvision.prompts.engine import get_prompt_engine
from storyvision.skills.registry import get_skill_registry

router = APIRouter(tags=["v11.4"])


# --- 1. Architecture & Engine ---

@router.get("/api/v114/architecture")
def api_architecture() -> dict[str, Any]:
    res = get_resilience_router()
    return {
        **architecture_manifest(),
        "degradation_policies": DEGRADATION_POLICIES,
        "proxy_pool": res.proxy_manager.status(),
        "search_providers": res.registry.list_all(),
        "skill_count": len(get_skill_registry().list_skills()),
    }


@router.get("/api/v114/engine")
def api_engine_status() -> dict[str, Any]:
    from storyvision.plugins.video_tela import TelaBackend, local_service_profile
    backend = TelaBackend()
    status = backend.service_status()
    profile = local_service_profile(backend.api_url)
    return {
        "active_checkpoint": profile.get("checkpoint"),
        "active_dwd_adapter": None,
        "loaded_profile_evidence": profile,
        "configured_defaults": {"checkpoint": backend.checkpoint, "dwd_adapter": backend.dwd_adapter, "steps": backend.steps},
        "default_steps": profile.get("steps"),
        "target_v114_spec": {
            "framework": "Tela 0.5.21",
            "main_model": "MiniMax H3 Ref2VA INT4",
            "accelerator": "Pika H3 Flex Ref2VA V1 (:branch, weight=1.0, steps=6)",
            "text_encoder": "Qwen3-VL 32B MiniMax H3 INT4",
            "quantization": "W4A8",
        },
        "service": status,
    }


# --- 2. Sessions & Restart Isolation ---

class SessionUpdateBody(BaseModel):
    project_id: str | None = None
    title: str | None = None
    draft: dict[str, Any] | None = None
    llm_context: list[dict[str, Any]] | None = None
    asset_refs: list[dict[str, Any]] | None = None
    storyboard: list[dict[str, Any]] | None = None
    prompt_state: dict[str, Any] | None = None
    timeline: list[dict[str, Any]] | None = None
    preview_url: str | None = None
    active_task_id: str | None = None


class SessionCallbackBody(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)
    workbench: str = Field(min_length=1, max_length=32)
    event_type: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)


@router.get("/api/sessions/{workbench}")
def api_get_session(workbench: str) -> dict[str, Any]:
    if workbench not in VALID_WORKBENCHES:
        raise HTTPException(400, f"无效工作台: {workbench}")
    mgr = get_session_manager()
    snap = mgr.get_active(workbench)
    return {"session": snap.to_dict(), "events": mgr.list_events(snap.session_id, limit=20)}


@router.post("/api/sessions/{workbench}/reset")
def api_reset_session(workbench: str) -> dict[str, Any]:
    if workbench not in VALID_WORKBENCHES:
        raise HTTPException(400, f"无效工作台: {workbench}")
    return get_session_manager().restart(workbench, reason="user_restart_button")


@router.put("/api/sessions/id/{session_id}")
def api_update_session(session_id: str, body: SessionUpdateBody) -> dict[str, Any]:
    mgr = get_session_manager()
    try:
        snap = mgr.update_state(session_id, **body.model_dump())
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"session": snap.to_dict()}


@router.post("/api/sessions/callback-guard")
def api_callback_guard(body: SessionCallbackBody) -> dict[str, Any]:
    if body.workbench not in VALID_WORKBENCHES:
        raise HTTPException(400, f"无效工作台: {body.workbench}")
    return get_session_manager().accept_callback(
        body.session_id, body.workbench, body.event_type, body.payload
    )


@router.get("/api/sessions/{session_id}/events")
def api_session_events_sse(session_id: str):
    mgr = get_session_manager()
    if mgr.get_by_id(session_id) is None:
        raise HTTPException(404, f"会话不存在: {session_id}")
    return StreamingResponse(
        mgr.stream_sse(session_id, max_seconds=15.0),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- 3. 23 Professional Film Skills Registry ---

class SkillInvokeBody(BaseModel):
    skill_id: str = Field(min_length=1, max_length=80)
    stage: str = "director"
    inputs: dict[str, Any] = Field(default_factory=dict)
    use_llm: bool = True


@router.get("/api/skills")
def api_list_skills(category: str | None = None, stage: str | None = None) -> dict[str, Any]:
    reg = get_skill_registry()
    items = reg.list_skills(category=category, stage=stage)
    return {"count": len(items), "skills": items, "recent_invocations": reg.recent_invocations(limit=20)}


@router.post("/api/skills/invoke")
def api_invoke_skill(body: SkillInvokeBody) -> dict[str, Any]:
    reg = get_skill_registry()
    try:
        rec = reg.invoke(body.skill_id, body.inputs, stage=body.stage, use_llm=body.use_llm)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"invocation": rec.to_dict()}


# --- 4. Hierarchical Prompt Engine & Editable Timeline ---

class BuildPromptTimelineBody(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    user_intent: str = Field(min_length=2, max_length=8000)
    style: str = "realistic_cinema"
    shots: list[dict[str, Any]] | None = None
    reference_assets: list[str] = Field(default_factory=list)
    engine: str = "ref2va"
    fps: int = Field(default=24, ge=12, le=60)
    use_llm: bool = False


class EditFrameBody(BaseModel):
    frame_index: int = Field(ge=0)
    description: str = Field(min_length=1, max_length=2000)
    is_keyframe: bool = True


class EditIntervalBody(BaseModel):
    shot_id: str = Field(min_length=1, max_length=64)
    start_s: float = Field(ge=0.0)
    end_s: float = Field(gt=0.0)
    prompt: str = Field(min_length=1, max_length=2000)


class EditShotBody(BaseModel):
    shot_id: str = Field(min_length=1, max_length=64)
    shot_prompt: str | None = None
    negative_prompt: str | None = None
    reference_assets: list[str] | None = None
    model_params: dict[str, Any] | None = None


@router.post("/api/prompts/build")
def api_prompts_build(body: BuildPromptTimelineBody) -> dict[str, Any]:
    eng = get_prompt_engine()
    return eng.build_project_plan(
        project_id=body.project_id,
        user_intent=body.user_intent,
        style=body.style,
        shots_input=body.shots,
        reference_assets=body.reference_assets,
        engine=body.engine,
        fps=body.fps,
        use_llm=body.use_llm,
    )


@router.get("/api/prompts/{project_id}")
def api_prompts_get(project_id: str, version: int | None = None) -> dict[str, Any]:
    try:
        return get_prompt_engine().get_timeline(project_id, version=version)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/api/prompts/{project_id}/frame/{frame_index}")
def api_prompts_inspect_frame(project_id: str, frame_index: int) -> dict[str, Any]:
    try:
        return get_prompt_engine().inspect_frame(project_id, frame_index)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/api/prompts/{project_id}/frame")
def api_prompts_edit_frame(project_id: str, body: EditFrameBody) -> dict[str, Any]:
    try:
        return get_prompt_engine().edit_frame(
            project_id, body.frame_index, body.description, is_keyframe=body.is_keyframe
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/api/prompts/{project_id}/interval")
def api_prompts_edit_interval(project_id: str, body: EditIntervalBody) -> dict[str, Any]:
    try:
        return get_prompt_engine().edit_interval(
            project_id, body.shot_id, body.start_s, body.end_s, body.prompt
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/api/prompts/{project_id}/shot")
def api_prompts_edit_shot(project_id: str, body: EditShotBody) -> dict[str, Any]:
    try:
        return get_prompt_engine().edit_shot_prompt(
            project_id,
            body.shot_id,
            shot_prompt=body.shot_prompt,
            negative_prompt=body.negative_prompt,
            reference_assets=body.reference_assets,
            model_params=body.model_params,
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/api/prompts/{project_id}/undo")
def api_prompts_undo(project_id: str) -> dict[str, Any]:
    try:
        return get_prompt_engine().undo(project_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/api/prompts/{project_id}/redo")
def api_prompts_redo(project_id: str) -> dict[str, Any]:
    try:
        return get_prompt_engine().redo(project_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/api/prompts/{project_id}/diff")
def api_prompts_diff(project_id: str, v_from: int = 1, v_to: int = 2) -> dict[str, Any]:
    try:
        return get_prompt_engine().diff_versions(project_id, v_from, v_to)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


# --- 5. Resilience Search & Proxy Pool ---

class ResilienceSearchBody(BaseModel):
    kind: str = Field(pattern="^(image|video|music)$")
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=6, ge=1, le=20)
    use_cache: bool = True
    allowed_providers: list[str] | None = None


@router.get("/api/resilience/status")
def api_resilience_status() -> dict[str, Any]:
    r = get_resilience_router()
    return {
        "proxies": r.proxy_manager.status(),
        "providers": r.registry.list_all(),
        "health": r.health.summary(),
        "degradation_policies": DEGRADATION_POLICIES,
    }


@router.post("/api/resilience/proxy/probe")
def api_resilience_probe() -> dict[str, Any]:
    r = get_resilience_router()
    return {"proxies": r.proxy_manager.probe_all()}


@router.post("/api/resilience/search")
def api_resilience_search(body: ResilienceSearchBody) -> dict[str, Any]:
    r = get_resilience_router()
    try:
        return r.search(body.kind, body.query, limit=body.limit, use_cache=body.use_cache, allowed_providers=body.allowed_providers)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


# --- 6. Reverse Storyboard -> Director Closed Loop ---

class ReverseStoryboardBody(BaseModel):
    video_path: str = Field(min_length=1, max_length=1000)
    project_id: str = Field(min_length=1, max_length=80)
    level: str = Field(default="medium", pattern="^(low|medium|high)$")
    style: str = "realistic_cinema"
    cleanup_review_frames: bool = False


@router.post("/api/storyboard/reverse")
def api_reverse_storyboard(body: ReverseStoryboardBody) -> dict[str, Any]:
    vid = Path(body.video_path)
    if not vid.is_file():
        raise HTTPException(404, f"参考视频不存在: {body.video_path}")
    out_dir = Path("./artifacts/web/reverse_storyboard") / body.project_id
    try:
        sb = reverse_analyze(
            vid, out_dir, level=body.level, cleanup_review_frames=body.cleanup_review_frames
        )
    except Exception as exc:
        raise HTTPException(400, f"反向分镜分析失败: {exc}") from exc
    cond = sb.get("generation_conditions") or {}
    timeline = get_prompt_engine().build_project_plan(
        project_id=body.project_id,
        user_intent=f"基于参考片 {vid.name} 的反向分镜节奏与视觉结构进行创作",
        style=body.style,
        shots_input=cond.get("director_shots") or None,
        reference_assets=[str(vid)],
        use_llm=False,
    )
    return {
        "storyboard": sb,
        "prompt_timeline": timeline,
    }


# --- 7. Prompt Edit -> Real Shot Regeneration & Master Export / Download ---

class RegenerateShotBody(BaseModel):
    shot_id: str = Field(min_length=1, max_length=64)
    duration_s: float = Field(default=3.0, ge=1.0, le=15.0)


@router.post("/api/prompts/{project_id}/regenerate-shot", status_code=202)
def api_regenerate_shot(project_id: str, body: RegenerateShotBody) -> dict[str, Any]:
    from storyvision.api.workbench_runtime import enqueue_render
    return enqueue_render(project_id, body.shot_id, "video")


@router.post("/api/prompts/{project_id}/export", status_code=202)
def api_export_project_master(project_id: str) -> dict[str, Any]:
    from storyvision.api.workbench_runtime import enqueue_export, ExportBody
    return enqueue_export(project_id, ExportBody())


@router.get("/api/prompts/{project_id}/file/{filename}")
def api_prompt_render_file(project_id: str, filename: str):
    from fastapi.responses import FileResponse
    from pathlib import Path as _Path

    if "/" in filename or ".." in filename or not filename.endswith(".mp4"):
        raise HTTPException(400, "非法文件名")
    from storyvision.api.workbench_runtime import project_dir
    p = project_dir(project_id) / filename
    if not p.is_file():
        raise HTTPException(404, "渲染文件不存在")
    from storyvision.api.workbench_runtime import media
    return media(project_id, filename)


@router.get("/api/prompts/{project_id}/download")
def api_prompt_download_master(project_id: str):
    from fastapi.responses import FileResponse
    from pathlib import Path as _Path

    from storyvision.api.workbench_runtime import project_dir
    p = project_dir(project_id) / f"{project_id}_master.mp4"
    if not p.is_file():
        raise HTTPException(404, "请先合成完整成片")
    from storyvision.api.workbench_runtime import read, digest
    selected = read(p.parent / "master-selection.json", {})
    if not selected or digest(p) != selected.get("sha256"):
        raise HTTPException(409, "历史成片缺少可信来源记录，不作为新生成结果提供")
    return FileResponse(p, media_type="video/mp4", filename=f"{project_id}_master.mp4")
