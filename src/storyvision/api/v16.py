"""StoryVision V16 HTTP 入口层：只做校验、授权与展示，全部调用 `V16StudioApplication` 应用层。

网页、Agent CLI (`scripts/storyvision_agent.py`) 与批处理共用同一应用层与同一数据目录。
"""

from __future__ import annotations

import concurrent.futures
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from storyvision.v16.media_service import SITES, history_bin, prepare_preview
from storyvision.v16 import VERSION, VERSION_DISPLAY
from storyvision.v16.asset_domain import AssetHubService, AssetType
from storyvision.v16.domain import VersionConflictError
from storyvision.v16.vault import redact_text
from storyvision.core.gpu_watchdog import get_gpu_watchdog, probe_service_health

from storyvision.api.diagnostics import failure_message, report_error

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v16", tags=["v16"])

_APP = None
_HUB: AssetHubService | None = None
_APP_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="v16-job")


def get_app():
    global _APP
    with _APP_LOCK:
        if _APP is None:
            from storyvision.v16.application import V16StudioApplication

            root = Path(os.environ.get("STORYVISION_ROOT", Path(__file__).resolve().parents[3]))
            data = os.environ.get("STORYVISION_V16_STATE")
            _APP = V16StudioApplication(root, Path(data) if data else None)
        return _APP


def get_asset_hub() -> AssetHubService:
    global _HUB
    app = get_app()
    with _APP_LOCK:
        if _HUB is None or _HUB.state_dir != app.data_dir:
            _HUB = AssetHubService(app.data_dir, v16_app=app)
        return _HUB


def _err(exc: Exception) -> HTTPException:
    if isinstance(exc, VersionConflictError):
        return HTTPException(409, {"code": "version_conflict", "message": str(exc), "expected": exc.expected, "actual": exc.actual})
    if isinstance(exc, KeyError):
        return HTTPException(404, {"code": "not_found", "message": redact_text(str(exc))})
    if isinstance(exc, ValueError):
        return HTTPException(422, {"code": "invalid_input", "message": redact_text(str(exc))})
    identifier = report_error(logger, "episode_request_failed", exc)
    return HTTPException(500, {"code": "internal_error", "message": failure_message(identifier), "request_id": identifier}, headers={"X-Request-ID": identifier})


def _submit_job(kind: str, episode_id: str, fn, *args, **kwargs) -> dict[str, Any]:
    job_id = "job16_" + uuid4().hex[:12]
    job = {"job_id": job_id, "kind": kind, "episode_id": episode_id, "status": "running", "result": None, "error": "", "created_at": time.time()}
    with _JOBS_LOCK:
        _JOBS[job_id] = job

    def _run():
        try:
            res = fn(*args, **kwargs)
            run = res.get("run") if isinstance(res, dict) else None
            if isinstance(run, dict) and run.get("status") == "failed":
                with _JOBS_LOCK:
                    _JOBS[job_id].update(status="failed", result=res, error=redact_text(str(run.get("error_text") or "生产失败"))[:800], finished_at=time.time())
                return
            with _JOBS_LOCK:
                _JOBS[job_id].update(status="succeeded", result=res, finished_at=time.time())
        except Exception as exc:  # noqa: BLE001
            identifier = report_error(logger, "episode_job_failed", exc, identifier=job_id, kind=kind)
            with _JOBS_LOCK:
                _JOBS[job_id].update(status="failed", error=failure_message(identifier, "任务执行"), finished_at=time.time(), request_id=identifier)

    _POOL.submit(_run)
    return {k: v for k, v in job.items() if k != "result"}


# ---------------------------------------------------------------- meta

@router.get("/version")
def version() -> dict[str, Any]:
    return {"version": VERSION, "version_display": VERSION_DISPLAY}


@router.get("/capabilities")
def capabilities() -> dict[str, Any]:
    caps = get_app().registry.discover_capabilities()
    caps["sources"] = [s for s in caps["sources"] if s["provider_id"] in SITES]
    return caps


@router.get("/stats")
def stats() -> dict[str, Any]:
    """供『仅下载』零副作用审计：项目数、剧集数、推理请求累计与下载任务数。"""
    app = get_app()
    eps = app.list_episodes()
    legacy_root = Path(os.environ.get("STORYVISION_WEB_DIR", "./artifacts/web")) / "workbench"
    legacy_projects = len([p for p in legacy_root.iterdir() if p.is_dir()]) if legacy_root.is_dir() else 0
    inference = sum(int(e["telemetry"].get("tts_requests", 0)) + int(e["telemetry"].get("shot_render_requests", 0)) for e in eps)
    with app.downloads._lock:  # noqa: SLF001
        dl_count = len(app.downloads._jobs)  # noqa: SLF001
    return {"v16_episodes": len(eps), "legacy_workbench_projects": legacy_projects, "inference_requests_total": inference, "direct_download_jobs": dl_count, "dag_runs": len(app.dag_store.list_runs(limit=500))}


@router.get("/enhancers")
def enhancers() -> dict[str, Any]:
    return get_app().registry.enhancer_health()


class ToggleBody(BaseModel):
    enabled: bool


@router.put("/enhancers/{enhancer_id}")
def toggle_enhancer(enhancer_id: str, body: ToggleBody) -> dict[str, Any]:
    try:
        return get_app().registry.set_enhancer_enabled(enhancer_id, body.enabled)
    except Exception as exc:
        raise _err(exc) from exc


# ---------------------------------------------------------------- series

@router.get("/series")
def list_series() -> list[dict[str, Any]]:
    return get_app().list_series()


class SeriesPatch(BaseModel):
    patch: dict[str, Any] = Field(default_factory=dict)


@router.post("/series/{series_id}")
def update_series(series_id: str, body: SeriesPatch) -> dict[str, Any]:
    try:
        return get_app().create_or_update_series(series_id, body.patch).model_dump()
    except Exception as exc:
        raise _err(exc) from exc


class RollbackBody(BaseModel):
    target_version: int = Field(ge=1)


@router.post("/series/{series_id}/rollback")
def rollback_series(series_id: str, body: RollbackBody) -> dict[str, Any]:
    try:
        return get_app().rollback_series(series_id, body.target_version).model_dump()
    except Exception as exc:
        raise _err(exc) from exc


@router.get("/series/{series_id}/diff")
def diff_series(series_id: str, v_from: int, v_to: int) -> dict[str, Any]:
    try:
        return get_app().diff_series_versions(series_id, v_from, v_to)
    except Exception as exc:
        raise _err(exc) from exc


class PreferenceBody(BaseModel):
    episode_id: str
    action: str = Field(pattern="^(adopt_episode|adopt_series|reject_with_reason)$")
    target_kind: str
    target_value: str
    reason: str = ""


@router.post("/series/{series_id}/preferences")
def add_preference(series_id: str, body: PreferenceBody) -> dict[str, Any]:
    try:
        return get_app().record_preference_feedback(series_id=series_id, **body.model_dump())
    except Exception as exc:
        raise _err(exc) from exc


@router.delete("/series/{series_id}/preferences")
def clear_preference(series_id: str, feedback_id: str = "", clear_all: bool = False) -> dict[str, Any]:
    try:
        return get_app().undo_or_clear_preferences(series_id, feedback_id=feedback_id, clear_all=clear_all).model_dump()
    except Exception as exc:
        raise _err(exc) from exc


# ---------------------------------------------------------------- episodes

@router.get("/episodes")
def list_episodes() -> list[dict[str, Any]]:
    app = get_app()
    hidden = set(history_bin(app.data_dir, "episodes")["ids"])
    return [dict(e, in_trash=e["episode_id"] in hidden) for e in app.list_episodes()]


class ProposeBody(BaseModel):
    story_text: str = Field(min_length=8, max_length=20000)
    series_id: str = "xiaren_2d_series"
    title: str = ""
    scene_key: str = ""
    parent_episode_id: str = ""
    costume_overrides: dict[str, str] = Field(default_factory=dict)
    voice_overrides: dict[str, str] = Field(default_factory=dict)
    target_duration_s: float = Field(default=26.0, ge=8, le=90)


@router.post("/episodes")
def propose_episode(body: ProposeBody) -> dict[str, Any]:
    try:
        return get_app().create_episode_proposal(**body.model_dump())
    except Exception as exc:
        raise _err(exc) from exc


@router.get("/episodes/{episode_id}")
def get_episode(episode_id: str) -> dict[str, Any]:
    try:
        ep = get_app().get_episode(episode_id)
    except Exception as exc:
        raise _err(exc) from exc
    d = ep.model_dump()
    d["master_video_url"] = f"/api/v16/episodes/{episode_id}/media/{Path(ep.master_video_path).name}" if ep.master_video_path else ""
    d["all_approved"] = len(ep.approvals) == 4 and all(c.status == "approved" for c in ep.approvals.values())
    return d


class SwapBody(BaseModel):
    card_key: str = Field(pattern="^(makeup|modeling|style|voice)$")
    option_id: str
    expected_version: int | None = None


@router.post("/episodes/{episode_id}/cards/swap")
def swap_card(episode_id: str, body: SwapBody) -> dict[str, Any]:
    try:
        return get_app().swap_single_card_option(episode_id, card_key=body.card_key, option_id=body.option_id, expected_version=body.expected_version).model_dump()
    except Exception as exc:
        raise _err(exc) from exc


class ApprovalBody(BaseModel):
    decisions: dict[str, dict[str, Any]]
    approver_id: str = Field(min_length=1, max_length=80)
    is_test_approval: bool = False
    expected_version: int | None = None
    auto_continue: bool = True
    pilot_only: bool = False


@router.post("/episodes/{episode_id}/approvals")
def decide(episode_id: str, body: ApprovalBody) -> dict[str, Any]:
    app = get_app()
    try:
        res = app.decide_approvals(episode_id, decisions=body.decisions, approver_id=body.approver_id, is_test_approval=body.is_test_approval, expected_version=body.expected_version)
    except Exception as exc:
        raise _err(exc) from exc
    job = None
    if res["all_approved"] and body.auto_continue:
        # 一次确认后自动继续分镜与生产，不要求用户逐个环节手点
        job = _submit_job("auto_pipeline", episode_id, _plan_and_run, episode_id, body.pilot_only)
    return {**res, "auto_job": job}


def _plan_and_run(episode_id: str, pilot_only: bool = False) -> dict[str, Any]:
    app = get_app()
    ep = app.plan_causal_storyboard(episode_id)
    speaking = next((s for s in ep.shots if s.dialogue and s.speaker_id in s.visible_characters), None)
    if pilot_only and not speaking:
        raise ValueError("未发现可见对白镜头，不能生成口型先导")
    target = f"shot_render:{speaking.shot_id}" if pilot_only else ""
    out = app.run_episode_pipeline(episode_id, target_node_id=target, idempotency_key=f"auto:{episode_id}:{ep.optimistic_version}:{target}")
    return {"run": out["run"]}


@router.post("/episodes/{episode_id}/storyboard")
def storyboard(episode_id: str, force: bool = False) -> dict[str, Any]:
    return _submit_job("storyboard", episode_id, lambda: get_app().plan_causal_storyboard(episode_id, force_replan=force).model_dump(include={"episode_id", "shots", "optimistic_version"}))


class RunBody(BaseModel):
    target_node_id: str = ""
    idempotency_key: str = ""
    existing_run_id: str = ""


@router.post("/episodes/{episode_id}/run")
def run_pipeline(episode_id: str, body: RunBody) -> dict[str, Any]:
    app = get_app()
    if body.idempotency_key:
        prev = app.dag_store.find_idempotent_run(body.idempotency_key)
        if prev and prev["status"] in {"running", "succeeded"}:
            return {"job_id": "", "idempotent_reused": True, "run": prev}
    return _submit_job("run", episode_id, lambda: {"run": app.run_episode_pipeline(episode_id, **body.model_dump())["run"]})


class EditBody(BaseModel):
    shot_id: str = ""
    new_dialogue: str | None = None
    new_speaker_id: str | None = None
    new_prop_states: dict[str, dict[str, Any]] | None = None
    new_viewer_must_see: str | None = None
    new_subtitle_color: str | None = None
    expected_version: int | None = None


@router.post("/episodes/{episode_id}/edit")
def edit(episode_id: str, body: EditBody) -> dict[str, Any]:
    app = get_app()
    try:
        ep = app.get_episode(episode_id)
        app._check_optimistic_version(ep, body.expected_version)  # noqa: SLF001 — 并发旧写在入口即拦截
    except Exception as exc:
        raise _err(exc) from exc
    return _submit_job("edit", episode_id, lambda: {k: v for k, v in app.edit_shot_and_recompute_incrementally(episode_id, **body.model_dump()).items() if k != "episode"})


class InsertPauseBody(BaseModel):
    shot_id: str
    after_char_index: int = Field(default=5, ge=1, le=60)
    pause_ms: int = Field(default=500, ge=100, le=3000)
    target_node_id: str = ""
    expected_version: int | None = None


@router.post("/episodes/{episode_id}/insert-pause")
def insert_pause(episode_id: str, body: InsertPauseBody) -> dict[str, Any]:
    """在一句对白指定字后插入精确静音（默认 500ms），增量重算该句干声、口形、该镜头与总装导出。"""
    app = get_app()
    try:
        ep = app.get_episode(episode_id)
        app._check_optimistic_version(ep, body.expected_version)  # noqa: SLF001
        target = next((s for s in ep.shots if s.shot_id == body.shot_id), None)
        if not target or not target.dialogue.strip():
            raise ValueError(f"{body.shot_id} 无有效对白，不能插入句中停顿")
        idx = min(max(1, body.after_char_index), max(1, len(target.dialogue) - 1))
        ep.telemetry["rework_count"] = int(ep.telemetry.get("rework_count", 0)) + 1
        app._save_episode(ep, bump_version=True)  # noqa: SLF001
    except Exception as exc:
        raise _err(exc) from exc

    def _do():
        before_sha = ep.master_video_sha256
        out = app.run_episode_pipeline(
            episode_id,
            target_node_id=body.target_node_id,
            insert_pause_map={body.shot_id: (idx, body.pause_ms)},
        )
        after_ep = app.get_episode(episode_id)
        return {
            "run": out["run"],
            "pause_applied": {"shot_id": body.shot_id, "after_char_index": idx, "pause_ms": body.pause_ms},
            "before_master_sha256": before_sha,
            "after_master_sha256": after_ep.master_video_sha256,
        }

    return _submit_job("insert_pause", episode_id, _do)


@router.get("/episodes/{episode_id}/dag")
def dag(episode_id: str) -> dict[str, Any]:
    app = get_app()
    try:
        ep = app.get_episode(episode_id)
    except Exception as exc:
        raise _err(exc) from exc
    nodes = app.build_episode_dag_nodes(ep)
    runs = app.dag_store.list_runs(episode_id, limit=10)
    return {
        "nodes": [{"node_id": n.node_id, "node_type": n.node_type, "label_zh": n.label_zh, "depends_on": n.depends_on, "model_params": n.model_params, "estimated_cost_s": n.estimated_cost_s} for n in nodes],
        "latest_run": runs[0] if runs else None,
        "runs": runs,
    }


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    r = get_app().dag_store.get_run(run_id)
    if not r:
        raise HTTPException(404, "运行记录不存在")
    return r


@router.post("/runs/{run_id}/{action}")
def control_run(run_id: str, action: str) -> dict[str, Any]:
    app = get_app()
    r = app.dag_store.get_run(run_id)
    if not r:
        raise HTTPException(404, "运行记录不存在")
    if action == "pause":
        return app.dag_store.update_run(run_id, pause_requested=1)
    if action == "cancel":
        res = app.dag_store.update_run(run_id, cancel_requested=1)
        try:
            get_gpu_watchdog().unload_now(reason=f"run_cancelled:{run_id}", force=False)
        except Exception:
            pass
        return res
    if action == "resume":
        return _submit_job("resume", r["episode_id"], lambda: {"run": app.run_episode_pipeline(r["episode_id"], existing_run_id=run_id, target_node_id=r["target_node_id"])["run"]})
    raise HTTPException(422, "action 仅支持 pause/cancel/resume")


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    with _JOBS_LOCK:
        j = _JOBS.get(job_id)
        if not j:
            raise HTTPException(404, "任务不存在或服务已重启")
        return dict(j)


@router.get("/jobs")
def list_jobs(episode_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
    if not 1 <= limit <= 40:
        raise HTTPException(422, "任务列表数量必须为 1 到 40")
    with _JOBS_LOCK:
        matching = (j for j in _JOBS.values() if episode_id is None or j["episode_id"] == episode_id)
        latest = sorted(matching, key=lambda j: j["created_at"], reverse=True)[:limit]
        return [{k: v for k, v in j.items() if k != "result"} for j in latest]



class LipEvalBody(BaseModel):
    label: str = "lipsync_eval"
    calibrate_shift: bool = False


@router.post("/episodes/{episode_id}/lipsync-eval")
def lipsync_eval(episode_id: str, body: LipEvalBody) -> dict[str, Any]:
    import json as _json

    from storyvision.v16.clock_lipsync import evaluate_exported_mp4_lipsync_independently, run_shifted_audio_failure_calibration

    app = get_app()
    ep = app.get_episode(episode_id)
    if not ep.master_video_path:
        raise HTTPException(409, "尚未导出成片")
    rois = _json.loads((app._episode_dir(episode_id) / "mouth_rois.json").read_text("utf-8"))  # noqa: SLF001
    out = app._episode_dir(episode_id) / "lipsync_eval"  # noqa: SLF001

    def _do():
        rep = evaluate_exported_mp4_lipsync_independently(Path(ep.master_video_path), rois, out, label=body.label)
        if body.calibrate_shift:
            rep["negative_shift_calibration"] = run_shifted_audio_failure_calibration(Path(ep.master_video_path), rois, out)
        return rep

    return _submit_job("lipsync_eval", episode_id, _do)


_SAFE = re.compile(r"^[A-Za-z0-9_.\-]+$")


@router.get("/episodes/{episode_id}/media/{name}")
def episode_media(episode_id: str, name: str, download: int = 0):
    app = get_app()
    if not _SAFE.match(name) or not _SAFE.match(episode_id):
        raise HTTPException(422, "文件名无效")
    base = app._episode_dir(episode_id)  # noqa: SLF001
    for cand in [base / name, *base.glob(f"lipsync_eval/{name}"), *base.glob(f"dag_artifacts/**/{name}")]:
        if cand.is_file():
            return FileResponse(cand, filename=name if download else None)
    raise HTTPException(404, "媒体不存在")


@router.get("/episodes/{episode_id}/card-media/{name}")
def card_media(episode_id: str, name: str):
    app = get_app()
    if not _SAFE.match(name):
        raise HTTPException(422, "文件名无效")
    p = app._episode_dir(episode_id) / "approval_cards" / name  # noqa: SLF001
    if not p.is_file():
        raise HTTPException(404, "卡片媒体不存在")
    return FileResponse(p)


class BindBody(BaseModel):
    character_id: str = Field(default="", max_length=100)
    role_tag: str = Field(pattern="^(character_makeup|environment_plate|color_style_board)$")
    vault_id: str
    expected_version: int | None = None


@router.post("/episodes/{episode_id}/bind-asset")
def bind_asset(episode_id: str, body: BindBody) -> dict[str, Any]:
    app = get_app()
    try:
        ep = app.get_episode(episode_id)
        app._check_optimistic_version(ep, body.expected_version)  # noqa: SLF001
        rec = app.vault.get(body.vault_id)
        if not rec:
            raise KeyError(body.vault_id)
        series = app.get_series(ep.series_id, ep.pinned_series_version)
        key = body.role_tag
        if key == "character_makeup":
            if series.route_kind == "xiaren_2d":
                raise ValueError("二维木偶请在定妆卡换装。照片不会直接替换木偶。")
            if body.character_id not in {c.character_id for c in series.characters}:
                raise ValueError("请选择此定妆对应的角色")
            if ep.approvals["makeup"].locked or ep.approvals["modeling"].locked:
                raise ValueError("请先解锁定妆与建模卡")
            ep.character_costume_overrides[body.character_id] = "approved_reference"
            key += ":" + body.character_id
        ep.bound_extracted_assets[key] = rec["file_path"]
        for card in (("makeup", "modeling") if body.role_tag == "character_makeup" else ("style",)):
            app._build_or_refresh_four_approval_cards(ep, series, only_card=card)
        app._save_episode(ep, bump_version=True)
        return ep.model_dump(include={"episode_id", "optimistic_version", "bound_extracted_assets", "approvals"})
    except Exception as exc:
        raise _err(exc) from exc


# ---------------------------------------------------------------- sourcing / download / extraction

@router.get("/sources")
def sources(kind: str = "") -> list[dict[str, Any]]:
    return [r for r in get_app().registry.list_sources("video" if kind == "image" else kind) if r["provider_id"] in SITES]


class SearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    kind: str = Field(default="video", pattern="^(image|video|reference)$")
    selected_sources: list[str] = Field(default_factory=list, max_length=12)
    limit_per_source: int = Field(default=8, ge=1, le=20)


@router.post("/search")
def search(body: SearchBody) -> dict[str, Any]:
    from storyvision.v16.sourcing_extraction import unified_federated_search

    if not body.selected_sources or set(body.selected_sources) - SITES.keys():
        raise HTTPException(422, "请选择抖音、B站或 YouTube")
    query = body.query.strip()
    match = re.search(r"https?://[^\s，。！、]+", query)
    providers = list(dict.fromkeys(body.selected_sources))
    if match:
        from urllib.parse import urlsplit
        query = match.group().rstrip(".,;!?")
        host = urlsplit(query).hostname or ""
        providers = [p for p in providers if any(host == h or host.endswith("." + h) for h in SITES[p])]
        if not providers:
            raise HTTPException(422, "请勾选链接对应的平台")
    try:
        return unified_federated_search(get_app().registry, query=query, kind="video" if body.kind == "image" else body.kind, selected_sources=providers, limit_per_source=body.limit_per_source)
    except Exception as exc:
        raise _err(exc) from exc


class DownloadBody(BaseModel):
    url: str = Field(min_length=1, max_length=4000)
    provider: str
    title: str = ""
    kind: str = "video"
    quality: str = Field(default="720p", pattern="^(480p|720p|1080p|original)$")
    stream_url: str = ""
    stream_urls: list[str] = Field(default_factory=list, max_length=12)


@router.post("/downloads")
def start_download(body: DownloadBody) -> dict[str, Any]:
    """仅下载：不创建项目、不采用素材、不触发任何推理。"""
    if body.provider not in {*SITES, "local_semantic_vault"}:
        raise HTTPException(422, "下载仅支持抖音、B站与 YouTube 视频及已保存的本地文件")
    app = get_app()
    override = None
    if body.provider == "local_semantic_vault":
        m = re.search(r"/vault/(va_[a-f0-9]+)/", body.url)
        rec = app.vault.get(m.group(1)) if m else None
        override = Path(rec["file_path"]) if rec else None
    try:
        return app.downloads.start_download(**body.model_dump(), vault_file_override=override)
    except Exception as exc:
        raise _err(exc) from exc


@router.get("/downloads/{dl_id}")
def get_download(dl_id: str) -> dict[str, Any]:
    j = get_app().downloads.get_job(dl_id)
    if not j:
        raise HTTPException(404, "下载任务不存在")
    return j


@router.post("/downloads/{dl_id}/{action}")
def control_download(dl_id: str, action: str) -> dict[str, Any]:
    try:
        if action == "cancel":
            return get_app().downloads.cancel_job(dl_id)
        if action == "retry":
            return get_app().downloads.retry_job(dl_id)
    except Exception as exc:
        raise _err(exc) from exc
    raise HTTPException(422, "action 仅支持 cancel/retry")


@router.get("/downloads/{dl_id}/file")
def download_file(dl_id: str):
    j = get_app().downloads.get_job(dl_id)
    if not j or j["status"] != "completed" or not Path(j["file_path"]).is_file():
        raise HTTPException(404, "文件未就绪")
    return FileResponse(j["file_path"], filename=j["filename"])


@router.get("/downloads/{dl_id}/preview")
def download_preview(dl_id: str):
    j = get_app().downloads.get_job(dl_id)
    if not j or j["status"] != "completed" or not Path(j["file_path"]).is_file():
        raise HTTPException(404, "文件未就绪")
    return FileResponse(j["file_path"])


@router.get("/preview-stream")
def preview_stream(url: str, provider: str = "bilibili", stream_url: str = ""):
    try:
        path = prepare_preview(get_app().data_dir / "preview_cache", provider, url, stream_url)
        return FileResponse(path, media_type="video/mp4")
    except ValueError as exc:
        raise HTTPException(422, "预览源不可用，请核对来源或改用仅下载") from exc
    except Exception as exc:
        raise HTTPException(502, "平台未返回可播放流，请检查网络与登录状态") from exc


class HistoryChange(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    restore: bool = False


@router.get("/history-bin/{scope}")
def get_bin(scope: str):
    try:
        return history_bin(get_app().data_dir, scope)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/history-bin/{scope}")
def change_bin(scope: str, body: HistoryChange):
    try:
        return history_bin(get_app().data_dir, scope, body.ids, body.restore)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class ExtractBody(BaseModel):
    download_id: str = ""
    video_path: str = ""
    origin_platform: str
    origin_url: str = ""
    license_scope: str = Field(min_length=2, max_length=200)
    in_s: float = Field(default=0.0, ge=0)
    out_s: float | None = None
    crop_norm: list[float] | None = None
    title_prefix: str = ""


@router.post("/extract")
def extract(body: ExtractBody) -> dict[str, Any]:
    from storyvision.v16.sourcing_extraction import extract_production_assets_from_video

    app = get_app()
    vp = ""
    if body.download_id:
        j = app.downloads.get_job(body.download_id)
        if not j or j["status"] != "completed":
            raise HTTPException(409, "下载尚未完成")
        vp = j["file_path"]
        origin_url = body.origin_url or j["source_url"]
    else:
        vp = body.video_path
        origin_url = body.origin_url
    if not vp or not Path(vp).is_file():
        raise HTTPException(404, "视频文件不存在")
    out = app.data_dir / "extractions" / ("ex_" + uuid4().hex[:10])
    return _submit_job(
        "extract",
        "",
        extract_production_assets_from_video,
        video_path=Path(vp),
        origin_platform=body.origin_platform,
        origin_url=origin_url,
        license_scope=body.license_scope,
        out_dir=out,
        vault=app.vault,
        in_s=body.in_s,
        out_s=body.out_s,
        crop_norm=body.crop_norm,
        title_prefix=body.title_prefix,
    )


@router.get("/vault")
def vault_list() -> list[dict[str, Any]]:
    return get_app().vault.list_all(100)


@router.get("/vault/{vault_id}/{which}")
def vault_file(vault_id: str, which: str):
    rec = get_app().vault.get(vault_id)
    if not rec:
        raise HTTPException(404, "素材不存在")
    p = Path(rec["thumb_path"] if which == "thumb" else rec["file_path"])
    if not p.is_file():
        raise HTTPException(404, "文件缺失")
    return FileResponse(p)


# ---------------------------------------------------------------- V16.1 Asset Center Domain APIs

def _parse_asset_type(raw: str) -> AssetType:
    try:
        return AssetType(raw.strip().lower())
    except ValueError as exc:
        raise HTTPException(422, f"不支持的素材类型: {raw}") from exc


@router.get("/assets/catalog")
def assets_catalog() -> dict[str, Any]:
    """返回全部 7 类 AssetType 与每个 Provider 的真实能力声明，驱动前端动态渲染。"""
    return get_asset_hub().catalog()


@router.get("/assets/providers")
def assets_providers(asset_type: str = "") -> list[dict[str, Any]]:
    hub = get_asset_hub()
    if asset_type.strip():
        at = _parse_asset_type(asset_type)
        return [p.capability_dict() for p in hub.registry.list_for_type(at)]
    return [p.capability_dict() for p in hub.registry.list_all()]


class AssetSearchBody(BaseModel):
    asset_type: str
    query: str = Field(default="", max_length=1000)
    selected_providers: list[str] = Field(default_factory=list, max_length=16)
    limit_per_provider: int = Field(default=8, ge=1, le=20)
    mood: str = Field(default="", max_length=60)
    category: str = Field(default="", max_length=60)


@router.post("/assets/search")
def assets_search(body: AssetSearchBody) -> dict[str, Any]:
    at = _parse_asset_type(body.asset_type)
    try:
        return get_asset_hub().search(
            at,
            query=body.query,
            selected_providers=body.selected_providers or None,
            limit_per_provider=body.limit_per_provider,
            mood=body.mood,
            category=body.category,
        )
    except Exception as exc:
        raise _err(exc) from exc


@router.get("/assets/items")
def assets_list(
    asset_type: str = "",
    query: str = "",
    mood: str = "",
    category: str = "",
    character_id: str = "",
    limit: int = 80,
) -> list[dict[str, Any]]:
    at = _parse_asset_type(asset_type) if asset_type.strip() else None
    rows = get_asset_hub().repo.list(asset_type=at, query=query, mood=mood, category=category, character_id=character_id, limit=limit)
    return [r.to_dict() for r in rows]


@router.get("/assets/items/{asset_id}")
def assets_get(asset_id: str) -> dict[str, Any]:
    item = get_asset_hub().repo.get(asset_id)
    if not item:
        raise HTTPException(404, "素材不存在")
    return item.to_dict()


@router.delete("/assets/items/{asset_id}")
def assets_delete(asset_id: str) -> dict[str, Any]:
    ok = get_asset_hub().repo.delete(asset_id)
    if not ok:
        raise HTTPException(404, "素材不存在")
    return {"deleted": True, "asset_id": asset_id}


@router.get("/assets/items/{asset_id}/file")
def assets_item_file(asset_id: str, download: int = 0):
    item = get_asset_hub().repo.get(asset_id)
    if not item or not item.local_path or not Path(item.local_path).is_file():
        raise HTTPException(404, "素材文件不存在")
    p = Path(item.local_path)
    return FileResponse(p, media_type=item.mime_type or None, filename=p.name if download else None)


@router.get("/assets/items/{asset_id}/subfile/{name}")
def assets_item_subfile(asset_id: str, name: str):
    if not _SAFE.match(name) or not _SAFE.match(asset_id):
        raise HTTPException(422, "文件名无效")
    hub = get_asset_hub()
    item = hub.repo.get(asset_id)
    if not item:
        raise HTTPException(404, "素材不存在")
    p = hub.repo.storage_dir_for(item.asset_type) / f"{asset_id}_shots" / name
    if not p.is_file():
        raise HTTPException(404, "派生文件不存在")
    return FileResponse(p)


@router.post("/assets/import-local")
async def assets_import_local(
    request: Request,
    asset_type: str,
    name: str = "upload.bin",
    title: str = "",
    creator: str = "",
    mood: str = "",
    category: str = "",
    character_id: str = "",
) -> dict[str, Any]:
    at = _parse_asset_type(asset_type)
    raw = await request.body()
    if not raw:
        raise HTTPException(422, "上传文件为空")
    try:
        item = get_asset_hub().import_local_file(
            at,
            filename=name,
            raw_bytes=raw,
            title=title,
            creator=creator,
            mood=mood,
            category=category,
            character_id=character_id,
        )
        return item.to_dict()
    except Exception as exc:
        raise _err(exc) from exc


class RemoteAssetDownloadBody(BaseModel):
    asset_type: str
    provider_id: str
    url: str = Field(min_length=4, max_length=4000)
    title: str = ""
    creator: str = ""
    license: str = ""
    license_url: str = ""
    mood: str = ""
    category: str = ""


@router.post("/assets/download-remote")
def assets_download_remote(body: RemoteAssetDownloadBody) -> dict[str, Any]:
    at = _parse_asset_type(body.asset_type)
    try:
        item = get_asset_hub().download_remote_asset(
            at,
            provider_id=body.provider_id,
            url=body.url,
            title=body.title,
            creator=body.creator,
            license_note=body.license,
            license_url=body.license_url,
            mood=body.mood,
            category=body.category,
        )
        return item.to_dict()
    except Exception as exc:
        raise _err(exc) from exc


class NovelPasteBody(BaseModel):
    title: str = ""
    text: str = Field(min_length=12, max_length=600000)
    use_llm: bool = False


@router.post("/assets/novel/paste")
def assets_novel_paste(body: NovelPasteBody) -> dict[str, Any]:
    try:
        item = get_asset_hub().import_novel_text(body.title, body.text, use_llm=body.use_llm)
        return item.to_dict()
    except Exception as exc:
        raise _err(exc) from exc


@router.post("/assets/novel/{asset_id}/analyze")
def assets_novel_analyze(asset_id: str, use_llm: bool = True) -> dict[str, Any]:
    from storyvision.v16.asset_domain import analyze_novel_structure

    hub = get_asset_hub()
    item = hub.repo.get(asset_id)
    if not item or item.asset_type != AssetType.NOVEL:
        raise HTTPException(404, "小说资产不存在")
    chapters = item.metadata.get("chapters") or []
    analysis = analyze_novel_structure(chapters, use_llm=use_llm)
    item.metadata["analysis"] = analysis
    hub.repo.save(item)
    return item.to_dict()


@router.post("/assets/movie/{asset_id}/index")
def assets_movie_index(asset_id: str) -> dict[str, Any]:
    try:
        return get_asset_hub().index_movie(asset_id).to_dict()
    except Exception as exc:
        raise _err(exc) from exc


@router.post("/assets/movie/{asset_id}/find-character")
async def assets_movie_find_character(asset_id: str, request: Request, threshold: float = 0.363) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        raise HTTPException(422, "请上传指定人物正脸参考图")
    try:
        return get_asset_hub().find_character_in_movie(asset_id, raw, threshold=threshold)
    except Exception as exc:
        raise _err(exc) from exc


class AudioProcessBody(BaseModel):
    start_s: float = Field(default=0.0, ge=0.0)
    end_s: float | None = Field(default=None, gt=0.0)
    volume_db: float = Field(default=0.0, ge=-24.0, le=18.0)


@router.post("/assets/audio/{asset_id}/edit")
def assets_audio_edit(asset_id: str, body: AudioProcessBody) -> dict[str, Any]:
    try:
        return get_asset_hub().process_audio(asset_id, start_s=body.start_s, end_s=body.end_s, volume_db=body.volume_db).to_dict()
    except Exception as exc:
        raise _err(exc) from exc


class ImageProcessBody(BaseModel):
    mode: str = Field(default="crop", pattern="^(crop|cutout|subject_extract|bind|approve)$")
    crop_norm: list[float] | None = None
    character_id: str = ""
    approval_status: str = ""


@router.post("/assets/image/{asset_id}/process")
def assets_image_process(asset_id: str, body: ImageProcessBody) -> dict[str, Any]:
    try:
        return get_asset_hub().process_image_or_portrait(
            asset_id,
            mode=body.mode,
            crop_norm=body.crop_norm,
            character_id=body.character_id,
            approval_status=body.approval_status,
        ).to_dict()
    except Exception as exc:
        raise _err(exc) from exc


# ---------------------------------------------------------------- V16.1 System Health & GPU Watchdog

@router.get("/system/health")
def system_health() -> dict[str, Any]:
    return probe_service_health()


@router.get("/gpu/status")
def gpu_status() -> dict[str, Any]:
    return get_gpu_watchdog().status()


@router.post("/gpu/unload")
def gpu_unload(reason: str = "manual_ui_request", force: bool = False) -> dict[str, Any]:
    return get_gpu_watchdog().unload_now(reason=reason, force=force)
