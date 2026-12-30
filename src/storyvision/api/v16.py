"""StoryVision V16 HTTP 入口层：只做校验、授权与展示，全部调用 `V16StudioApplication` 应用层。

网页、Agent CLI (`scripts/storyvision_agent.py`) 与批处理共用同一应用层与同一数据目录。
"""

from __future__ import annotations

import concurrent.futures
import os
import re
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from storyvision.v16 import VERSION, VERSION_DISPLAY
from storyvision.v16.domain import VersionConflictError
from storyvision.v16.vault import redact_text

router = APIRouter(prefix="/api/v16", tags=["v16"])

_APP = None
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


def _err(exc: Exception) -> HTTPException:
    if isinstance(exc, VersionConflictError):
        return HTTPException(409, {"code": "version_conflict", "message": str(exc), "expected": exc.expected, "actual": exc.actual})
    if isinstance(exc, KeyError):
        return HTTPException(404, {"code": "not_found", "message": redact_text(str(exc))})
    if isinstance(exc, ValueError):
        return HTTPException(422, {"code": "invalid_input", "message": redact_text(str(exc))})
    return HTTPException(500, {"code": "internal_error", "message": redact_text(str(exc))[:600]})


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
            with _JOBS_LOCK:
                _JOBS[job_id].update(status="failed", error=redact_text(str(exc))[:800], finished_at=time.time())

    _POOL.submit(_run)
    return {k: v for k, v in job.items() if k != "result"}


# ---------------------------------------------------------------- meta

@router.get("/version")
def version() -> dict[str, Any]:
    return {"version": VERSION, "version_display": VERSION_DISPLAY}


@router.get("/capabilities")
def capabilities() -> dict[str, Any]:
    return get_app().registry.discover_capabilities()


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
    return get_app().list_episodes()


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
        return app.dag_store.update_run(run_id, cancel_requested=1)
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
def list_jobs() -> list[dict[str, Any]]:
    with _JOBS_LOCK:
        return [{k: v for k, v in j.items() if k != "result"} for j in sorted(_JOBS.values(), key=lambda x: x["created_at"], reverse=True)[:40]]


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
        ep.bound_extracted_assets[body.role_tag] = rec["file_path"]
        app._save_episode(ep, bump_version=True)  # noqa: SLF001
        series = app.get_series(ep.series_id, ep.pinned_series_version)
        card = {"character_makeup": "makeup", "environment_plate": "style", "color_style_board": "style"}[body.role_tag]
        app._build_or_refresh_four_approval_cards(app.get_episode(episode_id), series, only_card=card)  # noqa: SLF001
        return app.get_episode(episode_id).model_dump(include={"episode_id", "optimistic_version", "bound_extracted_assets", "approvals"})
    except Exception as exc:
        raise _err(exc) from exc


# ---------------------------------------------------------------- sourcing / download / extraction

@router.get("/sources")
def sources(kind: str = "") -> list[dict[str, Any]]:
    return get_app().registry.list_sources(kind)


class SearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    kind: str = Field(default="video", pattern="^(image|video|reference)$")
    selected_sources: list[str] = Field(default_factory=list, max_length=12)
    limit_per_source: int = Field(default=8, ge=1, le=20)


@router.post("/search")
def search(body: SearchBody) -> dict[str, Any]:
    from storyvision.v16.sourcing_extraction import unified_federated_search

    try:
        return unified_federated_search(get_app().registry, query=body.query, kind=body.kind, selected_sources=body.selected_sources, limit_per_source=body.limit_per_source)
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
    """为抖音 / B站 / YouTube / 开放库提供支持 HTTP Range 拖动播放的同源预览流（0 项目副作用，不写项目库）。"""
    import hashlib as _hashlib

    from storyvision.v16.sourcing_extraction import PROXY_URL, validate_external_url_safe

    app = get_app()
    if url.startswith("/api/"):
        # 本机语义库路径直接返回对应文件
        m = re.search(r"/vault/(va_[a-f0-9]+)/", url)
        if m:
            rec = app.vault.get(m.group(1))
            if rec and Path(rec["file_path"]).is_file():
                return FileResponse(rec["file_path"])
        raise HTTPException(404, "本地预览源不存在")

    cache_dir = app.data_dir / "preview_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = _hashlib.sha256(f"{provider}:{url}".encode("utf-8")).hexdigest()[:16]
    cached_mp4 = cache_dir / f"prev_{provider}_{key}.mp4"
    if cached_mp4.is_file() and cached_mp4.stat().st_size > 1024:
        return FileResponse(cached_mp4, media_type="video/mp4")

    prov = (provider or "").lower()
    try:
        if prov == "douyin" or "douyin.com" in url:
            from storyvision.adapters.crawlers import douyin
            import urllib.request as _ureq

            cands = [stream_url] if stream_url and stream_url.startswith("http") else []
            if not cands:
                resolved = douyin.resolve_url(url)
                cands = list(resolved.get("stream_urls") or [])
            last_err = ""
            for cu in cands:
                try:
                    validate_external_url_safe(cu)
                    opener = _ureq.build_opener(_ureq.ProxyHandler({}))
                    req = _ureq.Request(cu, headers={"Referer": "https://www.douyin.com/", "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"})
                    tmp = cached_mp4.with_suffix(".part")
                    with opener.open(req, timeout=25) as resp, tmp.open("wb") as fh:
                        total = 0
                        while total < 45 * 1024 * 1024:
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            fh.write(chunk)
                            total += len(chunk)
                    if tmp.is_file() and tmp.stat().st_size > 1024:
                        tmp.replace(cached_mp4)
                        return FileResponse(cached_mp4, media_type="video/mp4")
                except Exception as e:
                    last_err = str(e)
            raise RuntimeError(f"抖音预览流拉取失败: {last_err}")

        # B站 / YouTube / Internet Archive：用 yt-dlp 缓存轻量 ≤480p 预览片，使 HTML5 <video> 原生支持播放推进与进度条拖动！
        import yt_dlp

        validate_external_url_safe(url)
        out_tmpl = str(cache_dir / f"prev_{provider}_{key}.%(ext)s")
        fmt = "bv*[height<=480]+ba/b[height<=480]/b" if prov == "bilibili" else "best[height<=480][ext=mp4]/best[height<=480]/best"
        ydl_opts: dict[str, Any] = {
            "format": fmt,
            "outtmpl": out_tmpl,
            "merge_output_format": "mp4",
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 20,
            "max_filesize": 60 * 1024 * 1024,
        }
        if prov in {"youtube", "internet_archive_video"} and PROXY_URL:
            ydl_opts["proxy"] = PROXY_URL
        if prov == "bilibili":
            ydl_opts["http_headers"] = {"Referer": "https://www.bilibili.com/"}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        matches = sorted(cache_dir.glob(f"prev_{provider}_{key}.*"), key=lambda p: p.stat().st_size, reverse=True)
        matches = [m for m in matches if not m.name.endswith(".part")]
        if not matches:
            raise RuntimeError("未获取到可播放预览流")
        if matches[0] != cached_mp4:
            matches[0].replace(cached_mp4)
        return FileResponse(cached_mp4, media_type="video/mp4")
    except Exception as exc:
        raise _err(exc) from exc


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
