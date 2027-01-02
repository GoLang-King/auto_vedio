"""StoryVision Web API：真实接通生产管线的最小管理界面后端。

设计约束：
- 任务在后台线程执行，进度从 `TaskStore` 实时读取，不是假进度条。
- 所有产物（关键帧/片段/成片/QC/混音/成本）都以静态文件提供，
  前端拿到的是磁盘上真实存在的文件。
- 断点续跑复用 `produce()` 的 tasks.db：同一 task_id 再跑一次会跳过已完成步骤。

启动：`storyvision-web` 或 `uvicorn storyvision.api.app:app --port 8080`
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import json
import logging
import os
from uuid import uuid4
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from storyvision import __version__
from storyvision.api.diagnostics import failure_message, report_error
from storyvision.core.pipeline.production import ProductionOptions, produce
from storyvision.core.taskstore import TaskStore
from storyvision.core.resources import ResourceBusy, ResourceScheduler, host_resources

STATIC = Path(__file__).parent / "static"
ARTIFACTS = Path(os.environ.get("STORYVISION_WEB_DIR", "./artifacts/web"))

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _start_crawler_guard()
    try:
        resume_pending()
        yield
    finally:
        _stop_gpu_watchdog()


app = FastAPI(title="StoryVision", version=__version__, lifespan=lifespan)

_jobs: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()
# Bound CPU work and pending requests. GPU stages use the cross-process lock.
_workers = ResourceScheduler(max_workers=2, max_pending=8)
_io_workers = _workers
_gpu_lock = threading.Lock()


@app.exception_handler(ResourceBusy)
async def resource_busy_handler(request: Request, exc: ResourceBusy):
    return JSONResponse(status_code=429, content={"detail": str(exc)}, headers={"Retry-After": "5"})


@app.get("/api/resources")
def resource_status():
    return {"host": host_resources(), "scheduler": _workers.status()}


def _submit_job(task_id, fn, *args):
    try:
        return _workers.submit(fn, *args)
    except ResourceBusy as exc:
        with _lock:
            _jobs[task_id].update(status="rejected", error=str(exc), updated_at=time.time())
        raise


def _start_crawler_guard() -> None:
    """Launch the startup anti-crawl policy monitor and GPU idle VRAM watchdog."""
    try:
        from storyvision.adapters.crawlers import guard

        guard.start_guard()
    except Exception as exc:  # noqa: BLE001 - monitoring must never block the web UI
        report_error(logger, "crawler_guard_start_failed", exc)
    try:
        from storyvision.core.gpu_watchdog import get_gpu_watchdog

        get_gpu_watchdog().start()
    except Exception as exc:  # noqa: BLE001
        report_error(logger, "gpu_watchdog_start_failed", exc)


def _stop_gpu_watchdog() -> None:
    try:
        from storyvision.core.gpu_watchdog import get_gpu_watchdog

        get_gpu_watchdog().stop()
    except Exception as exc:  # noqa: BLE001
        report_error(logger, "gpu_watchdog_stop_failed", exc)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    from fastapi.responses import Response

    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" fill="#0d9488"/><path d="M9 10h14v12H9z" fill="#fff" opacity=".18"/><path d="M13 12l8 4-8 4z" fill="#fff"/></svg>'
    return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


class CreateTask(BaseModel):
    title: str = ""
    story: str = Field(min_length=20, max_length=24000)
    profile: str = "1080p"
    aspect: str = "9:16"
    ref_mode: str = "refmod"
    image_steps: int = 6
    max_shots: int = 8
    budget_cny: float | None = None
    enable_i2v: bool = True
    music_dir: str = ""


def _safe_id(raw: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", raw):
        raise HTTPException(404, "任务 ID 无效")
    return raw


def _workdir(task_id: str) -> Path:
    return ARTIFACTS / _safe_id(task_id)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _run_job(task_id: str, body: CreateTask) -> None:
    wd = _workdir(task_id)
    try:
        with _lock:
            _jobs[task_id] = {**_jobs.get(task_id, {}), "status": "running",
                              "started": time.time(), "error": ""}
        opts = ProductionOptions(
            workdir=wd, task_id=task_id, profile=body.profile, aspect=body.aspect,
            width=864 if body.aspect == "16:9" else 480,
            height=480 if body.aspect == "16:9" else 864,
            ref_mode=body.ref_mode, image_steps=body.image_steps,
            max_shots=body.max_shots, budget_cny=body.budget_cny,
            enable_i2v=body.enable_i2v, music_dir=body.music_dir,
        )
        rep = produce(body.story, opts, title=body.title)
        with _lock:
            _jobs[task_id].update({
                "status": "done" if rep.qc_ok else "qc_failed",
                "finished": time.time(),
                "final": str(rep.final) if rep.final else "",
                "errors": rep.errors[:20],
            })
    except Exception as e:  # 任务失败不能让服务挂掉，状态如实写回
        with _lock:
            _jobs[task_id].update({"status": "failed", "error": str(e)[:800],
                                   "finished": time.time()})


@app.middleware("http")
async def local_writes(request: Request, call_next):
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
            return JSONResponse({"detail": "请求来源与工作台不一致"}, status_code=403)
    return await call_next(request)


class MaterialSegment(BaseModel):
    file: str = Field(min_length=1, max_length=180)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    caption: str = Field(default="", max_length=120)
    keep_whole: bool = False


class MaterialTask(BaseModel):
    topic: str = Field(min_length=1, max_length=100)
    library: str = Field(default="", max_length=2000)
    own: bool = False
    commons: bool = True
    planner: str = "template"
    reference_id: str = ""
    references: list[dict] = Field(default_factory=list, max_length=4)
    style_route: str = "auto"
    style_notes: str = Field(default="", max_length=3500)
    media_bin: str = ""
    audio_mode: Literal["auto", "track", "original", "mix"] = "auto"
    music_id: str = Field(default="", max_length=32)
    media_clip_ids: list[str] = Field(default_factory=list, max_length=48)
    aspect: Literal["9:16", "16:9", "1:1", "16:9-hd", "9:16-hd", "16:9-2k", "9:16-2k", "16:9-4k"] = "16:9-hd"
    selected_segments: list[MaterialSegment] = Field(default_factory=list, max_length=60)
    dewatermark: bool = True
    target_duration_s: float | None = Field(default=None, ge=3, le=600)


def _run_material(task_id: str, body: MaterialTask) -> None:
    from storyvision.adapters.assets.search import Asset
    from storyvision.adapters.crawlers import movies as movie_source
    from storyvision.adapters.crawlers.music import audio_selection
    from storyvision.core.pipeline.material_edit import edit_material, plan_edit
    wd = _workdir(task_id)
    now = time.time()
    with _lock:
        _jobs[task_id].update(status="running", started_at=now, updated_at=now, phase="正在准备素材与规划时间线…", progress_pct=15)
    try:
        from storyvision.api.studio import read_references
        from storyvision.core.director.routes import route_context
        refs = body.references or ([{"id": body.reference_id, "role": "overall"}] if body.reference_id else [])
        style = read_references(refs, body.style_notes)
        if not refs and body.style_route != "auto":
            style = {**(style or {}), "style_route": route_context(body.style_route)}
        audio = audio_selection(body.audio_mode, body.music_id)

        def _mat_progress(pct: int, msg: str) -> None:
            with _lock:
                _jobs[task_id].update(progress_pct=pct, phase=msg, updated_at=time.time())

        def _scale_plan_duration(plan_obj):
            if not body.target_duration_s or not plan_obj.beats:
                return plan_obj
            want = float(body.target_duration_s)
            cur = sum(float(b.seconds) for b in plan_obj.beats)
            if cur <= 0:
                return plan_obj
            ratio = want / cur
            for b in plan_obj.beats:
                new_sec = round(max(1.2, min(60.0, float(b.seconds) * ratio)), 2)
                b.seconds = new_sec
                if b.start_s is not None:
                    b.end_s = round(b.start_s + new_sec, 2)
            return plan_obj

        def make_brief(max_beats: int | None, available_media: list[dict]):
            try:
                p = plan_edit(body.topic, planner=body.planner, style=style,
                              max_beats=max_beats, available_media=available_media)
                return _scale_plan_duration(p)
            except Exception as exc:  # noqa: BLE001 - an unreachable LLM relay must not kill the edit
                if body.planner != "llm":
                    raise
                (wd / "planner_fallback.txt").write_text(
                    f"LLM 规划不可用，已回退为固定分段：{str(exc)[:500]}", "utf-8")
                p = plan_edit(body.topic, planner="template", style=style,
                              max_beats=max_beats, available_media=available_media)
                return _scale_plan_duration(p)

        extra_assets: list[Asset] = []
        for clip_id in body.media_clip_ids:
            rec = movie_source.resolve_clip(clip_id)
            snippet = str(rec.get("snippet") or rec.get("title") or "")
            extra_assets.append(Asset(
                title=str(rec.get("title") or "电影片段")[:120],
                provider="movie_clip", kind="video", license="user-selected",
                page=str(rec.get("source_url") or ""), author=str(rec.get("uploader") or ""),
                path=Path(rec["path"]), width=int(rec.get("width") or 0),
                height=int(rec.get("height") or 0), duration=float(rec.get("duration") or 0),
                keywords=snippet[:500],
            ))
        width, height = {
            "9:16": (480, 864), "16:9": (864, 480), "1:1": (640, 640),
            "16:9-hd": (1920, 1080), "9:16-hd": (1080, 1920),
            "16:9-2k": (2560, 1440), "9:16-2k": (1440, 2560),
            "16:9-4k": (3840, 2160),
        }[body.aspect]
        if extra_assets:
            # Downloaded movie clips selected in the UI become the edit source; each becomes one beat.
            # For music montages (audio_mode in {"track", "mix"}), keep frames clean instead of burning
            # raw VLM shot descriptions as subtitles.
            is_music_montage = audio["audio_mode"] in {"track", "mix"}
            available_media = [
                {"id": f"X{i:02}", "title": asset.title, "keywords": asset.keywords,
                 "caption_zh": "" if is_music_montage else str(movie_source.resolve_clip(body.media_clip_ids[i - 1]).get("snippet") or "")[:60]}
                for i, asset in enumerate(extra_assets, 1)
            ]
            plan = make_brief(len(extra_assets), available_media)
            report = edit_material(
                plan, wd, local=None, own=body.own, commons=False, width=width, height=height, reference_style=style,
                extra_assets=extra_assets, audio_mode=audio["audio_mode"], bgm_path=audio["bgm_path"],
                dewatermark=body.dewatermark, progress_cb=_mat_progress,
            )
        elif body.selected_segments:
            from storyvision.core.pipeline.material_edit import Beat, EditBrief
            local = Path(body.library) if body.library else None
            beats = [
                Beat(
                    query=(seg.caption or seg.file)[:120],
                    caption=seg.caption[:120],
                    seconds=max(0.8, min(60.0, round(seg.end - seg.start, 3))),
                    source_file=Path(seg.file).name,
                    start_s=seg.start,
                    end_s=seg.end,
                )
                for seg in body.selected_segments
            ]
            plan = EditBrief(title=body.topic.strip(), beats=beats)
            if not any(seg.keep_whole for seg in body.selected_segments):
                plan = _scale_plan_duration(plan)
            report = edit_material(
                plan, wd, local=local, own=body.own, commons=False, width=width, height=height, reference_style=style,
                audio_mode=audio["audio_mode"], bgm_path=audio["bgm_path"],
                dewatermark=body.dewatermark, progress_cb=_mat_progress,
            )
        else:
            local = Path(body.library) if body.library else None
            max_beats = None
            available_media = []
            if not body.commons:
                from storyvision.core.pipeline.media_index import index_local_media
                assets = index_local_media(local, own=body.own) if local else []
                max_beats = len(assets)
                import json
                index = json.loads((local / "assets.json").read_text("utf-8")) if local and (local / "assets.json").is_file() else {}
                available_media = [{"id": f"A{i:02}", "title": a.title, "keywords": a.keywords}
                                   | {"caption_zh": index.get(a.path.relative_to(local).as_posix(), {}).get("caption_zh", "")}
                                   for i, a in enumerate(assets, 1)]
            plan = make_brief(max_beats, available_media)
            report = edit_material(
                plan, wd, local=local, own=body.own, commons=body.commons, width=width, height=height, reference_style=style,
                audio_mode=audio["audio_mode"], bgm_path=audio["bgm_path"],
                dewatermark=body.dewatermark, progress_cb=_mat_progress,
            )
    except Exception as e:
        with _lock:
            _jobs[task_id].update(status="failed", error=str(e)[:800])
    else:
        with _lock:
            _jobs[task_id].update(status="done" if report["qc"] == "PASS" else "qc_failed")


_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}

_INTERNAL_ARTIFACT_DIRS = {
    "prompt_renders",
    "resilience_cache",
    "reverse_storyboard",
    "cache",
    "tmp",
    "logs",
    "backups",
}


def _serve_studio() -> HTMLResponse:
    dist_index = Path(os.environ.get("STORYVISION_FRONTEND_DIST", str(STATIC / "dist"))) / "index.html"
    if dist_index.is_file():
        return HTMLResponse(dist_index.read_text(encoding="utf-8"), headers=_NO_CACHE_HEADERS)
    raise HTTPException(503, "工作室尚未构建，请在 frontend 运行 npm run build")


@app.get("/novel", response_class=HTMLResponse)
@app.get("/materials", response_class=HTMLResponse)
def materials_page() -> HTMLResponse:
    return _serve_studio()


@app.get("/studio", response_class=HTMLResponse)
@app.get("/studio/{subpath:path}", response_class=HTMLResponse)
def v16_studio_spa(subpath: str = "") -> HTMLResponse:
    """V16 分页面工作台真实路由（支持刷新、深链接与浏览器前进后退）。"""
    return _serve_studio()


@app.get("/legacy", response_class=HTMLResponse)
@app.get("/legacy/materials", response_class=HTMLResponse)
def legacy_studio_page() -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/materials", status_code=307)


@app.post("/api/materials", status_code=202)
def create_material(body: MaterialTask) -> dict:
    from storyvision.api.studio import read_references
    from storyvision.core.director.routes import ROUTES
    if body.style_route != "auto" and body.style_route not in ROUTES:
        raise HTTPException(422, "风格路线无效")
    read_references(body.references or ([{"id": body.reference_id, "role": "overall"}] if body.reference_id else []),
                    body.style_notes)
    from storyvision.adapters.crawlers.base import CrawlerError
    from storyvision.adapters.crawlers import movies as movie_source
    from storyvision.adapters.crawlers.music import audio_selection
    try:
        audio = audio_selection(body.audio_mode, body.music_id)
    except CrawlerError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    body.audio_mode, body.music_id = audio["audio_mode"], audio["music_id"]
    if body.media_clip_ids:
        if body.media_bin:
            raise HTTPException(422, "已选电影片段与上传素材请二选一")
        unique_clips = list(dict.fromkeys(body.media_clip_ids))
        if len(unique_clips) < 2:
            raise HTTPException(422, "请至少选择 2 段已下载的电影片段用于自动剪辑")
        body.media_clip_ids = unique_clips
        for clip_id in unique_clips:
            try:
                movie_source.resolve_clip(clip_id)
            except CrawlerError as exc:
                raise HTTPException(exc.status_code, exc.message) from exc
    if body.selected_segments:
        if not body.media_bin and not body.library:
            raise HTTPException(422, "按片段剪辑需要先上传本地素材")
        for seg in body.selected_segments:
            if seg.end <= seg.start + 0.45:
                raise HTTPException(422, f"片段 {seg.file} 的出点必须大于入点至少 0.5 秒")
        if body.target_duration_s and any(seg.keep_whole for seg in body.selected_segments):
            total = sum(seg.end - seg.start for seg in body.selected_segments)
            if abs(total - body.target_duration_s) > 1 / 24:
                raise HTTPException(422, f"完整镜头总长 {total:.2f} 秒；不能按目标强行截断，可留空目标时长")
    if body.media_bin:
        from storyvision.api.material_bin import bin_path
        body.library = str(bin_path(body.media_bin).resolve())
    task_id = "m" + uuid4().hex[:16]
    wd = _workdir(task_id)
    wd.mkdir(parents=True, exist_ok=False)
    (wd / "material_request.json").write_text(body.model_dump_json(), "utf-8")
    with _lock:
        _jobs[task_id] = {"status": "queued", "title": body.topic, "started_at": time.time(), "updated_at": time.time(), "phase": "排队中", "progress_pct": 5}
    _submit_job(task_id, _run_material, task_id, body)
    return {"task_id": task_id}


@app.get("/api/materials/{task_id}")
def material_detail(task_id: str) -> dict:
    from storyvision.core.director.reference import build_reference_trace
    wd = _workdir(task_id)
    if not (wd / "material_request.json").is_file():
        raise HTTPException(404, "素材任务不存在")
    report = _read_json(wd / "report.json")
    edl = _read_json(wd / "edl.json")
    raw_req = _read_json(wd / "material_request.json") or {}
    with _lock:
        info = dict(_jobs.get(task_id, {}))
    status = info.setdefault("status", ("done" if report["qc"] == "PASS" else "qc_failed") if report else "interrupted")
    now = time.time()
    started_at = float(info.get("started_at") or now)
    elapsed_s = max(0.0, round(now - started_at, 1)) if status in {"queued", "running"} else 0.0
    n_items = len(raw_req.get("media_clip_ids") or []) or len(raw_req.get("selected_segments") or []) or 3
    est = max(14.0, 6.0 * n_items)
    raw_pct = int(info.get("progress_pct") or 10)
    if report:
        pct = 100
    elif status in {"queued", "running"}:
        # Trust real per-clip progress callback instead of letting dummy elapsed time jump ahead!
        pct = min(96, raw_pct) if raw_pct >= 18 else min(35, max(raw_pct, int(elapsed_s / est * 35)))
    else:
        pct = 0
    if status in {"queued", "running"}:
        if raw_pct >= 20 and elapsed_s >= 4.0:
            est_from_rate = elapsed_s * (100 - raw_pct) / max(10, raw_pct)
            eta_s = int(round(est_from_rate)) if est_from_rate >= 4 else -1
        else:
            rem_est = est - elapsed_s
            eta_s = int(round(rem_est)) if rem_est >= 4 else -1
    else:
        eta_s = 0
    return {**info, "report": report, "edl": edl,
            "target_duration_s": raw_req.get("target_duration_s"),
            "progress": {"active": status in {"queued", "running"}, "pct": pct, "elapsed_s": elapsed_s, "eta_s": eta_s,
                         "detail": info.get("phase") or ("剪辑导出中" if status == "running" else "")},
            "reference_trace": build_reference_trace((edl or {}).get("reference_style")),
            "audio": {"audio_mode": raw_req.get("audio_mode", "auto"),
                      "music_id": raw_req.get("music_id", ""),
                      "media_clip_ids": raw_req.get("media_clip_ids", [])}}


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return _serve_studio()


@app.get("/api/health")
def health() -> dict:
    from storyvision.plugins import autoload_plugins, registry
    from storyvision.core.config import load_config

    autoload_plugins()
    cfg = load_config()
    out: dict[str, Any] = {"ok": True, "config_path": str(Path("storyvision.yaml").resolve())}
    try:
        tela = registry.get("video_backend", "tela")()
        out["tela"] = {
            "bin": tela.tela_bin,
            "health": tela.health(),
            "mode": getattr(tela, "mode", "cli"),
            "api_url": getattr(tela, "api_url", None),
        }
        if getattr(tela, "mode", "") == "http":
            out["tela"].update({
                "ready": out["tela"]["health"],
                "service": tela.http_client().service_status(include_jobs=False),
            })
    except Exception as e:
        out["tela"] = {"error": str(e)}
    try:
        img = registry.get("image_backend", "tela")()
        out["image_backend"] = {"name": img.name, "health": img.health(),
                                "mode": getattr(img, "mode", "cli")}
    except Exception as e:
        out["image_backend"] = {"error": str(e)}
    try:
        tts = registry.get("tts_backend", "edge")()
        out["tts"] = {"name": getattr(tts, "name", "edge"), "health": tts.health()}
    except Exception as e:
        out["tts"] = {"error": str(e)}
    out["llm"] = {
        "base_url": cfg.get("llm", {}).get("base_url"),
        "model": cfg.get("llm", {}).get("model"),
    }
    out["ffmpeg"] = shutil.which("ffmpeg") is not None
    out["budget_cny"] = (cfg.get("pricing") or {}).get("budget_cny")
    return out


@app.get("/api/inference/status")
def inference_status() -> dict:
    """本地 Tela + pi-H3 1.5 推理服务真实状态（工作台状态面板数据源）。"""
    from storyvision.api.inference_status import collect_inference_status

    return collect_inference_status()


@app.post("/api/tasks")
def create_task(body: CreateTask) -> dict:
    task_id = "t" + uuid4().hex[:16]
    wd = _workdir(task_id)
    wd.mkdir(parents=True, exist_ok=True)
    (wd / "input").mkdir(exist_ok=True)
    (wd / "input" / "story.txt").write_text(body.story, encoding="utf-8")
    (wd / "input" / "request.json").write_text(
        body.model_dump_json(indent=2), encoding="utf-8")
    with _lock:
        _jobs[task_id] = {"status": "queued", "created": time.time(),
                          "title": body.title, "profile": body.profile}
    _submit_job(task_id, _run_job, task_id, body)
    return {"task_id": task_id, "workdir": str(wd)}


@app.get("/api/tasks")
def list_tasks() -> list[dict]:
    rows: list[dict] = []
    if ARTIFACTS.exists():
        def _safe_mtime(p: Path) -> float:
            try:
                return p.stat().st_mtime
            except OSError:
                return 0.0

        dirs = [p for p in ARTIFACTS.iterdir() if p.is_dir()]
        for d in sorted(dirs, key=_safe_mtime, reverse=True):
            if (
                not d.is_dir()
                or d.name.startswith(("_", "."))
                or d.name in _INTERNAL_ARTIFACT_DIRS
                or (d / "material_request.json").is_file()
            ):
                continue
            if not any((d / marker).is_file() for marker in ("input/request.json", "input/studio.json", "logs/production_report.json", "revision.json")):
                continue
            rep = _read_json(d / "logs" / "production_report.json") or {}
            rev = _read_json(d / "revision.json") or {}
            job = _jobs.get(d.name, {})
            title = rep.get("title") or job.get("title") or d.name
            if rev.get("shot_id") and "修订" not in title:
                title = f"{title} · {rev['shot_id']} 修订"
            rows.append({
                "task_id": d.name,
                "title": title,
                "status": job.get("status") or (("done" if rep.get("qc") == "PASS" else "qc_failed") if rep else "interrupted"),
                "qc": rep.get("qc"),
                "shots": rep.get("shots"),
                "final": rep.get("final"),
                "updated": int(d.stat().st_mtime),
            })
    return rows


@app.get("/api/tasks/{task_id}")
def task_detail(task_id: str) -> dict:
    wd = _workdir(task_id)
    job = _jobs.get(task_id, {})
    if not wd.exists() and not job:
        raise HTTPException(404, "任务不存在")
    tv = (wd / "input" / "request.json")
    req = _read_json(tv) or {}
    rep = _read_json(wd / "logs" / "production_report.json") or {}
    bible = _read_json(wd / "input" / "bible.json") or {}
    qc = _read_json(wd / "qc" / "qc_report.json") or {}
    mix = _read_json(wd / "logs" / "mix_report.json") or {}
    perf = _read_json(wd / "logs" / "performance.json") or {}
    cost = _read_json(wd / "cost" / "cost_ledger.json") or {}
    ident = _read_json(wd / "characters" / "identity.json") or {}
    res = _read_json(wd / "qc" / "resolution_report.json") or {}
    rev = _read_json(wd / "revision.json") or {}
    if rev.get("shot_id") and rep.get("title") and "修订" not in str(rep["title"]):
        rep = {**rep, "title": f"{rep['title']} · {rev['shot_id']} 修订"}

    stages: list[dict] = []
    try:
        if not (wd / "tasks.db").is_file():
            raise FileNotFoundError("任务未启动")
        ts = TaskStore(wd / "tasks.db")
        rows = ts.rows(task_id)
        if not rows:
            # 目录被改名/导入的场景：库里只有一个 task_id 时按它读，避免空白进度
            cur = ts.conn.execute("SELECT DISTINCT task_id FROM tasks LIMIT 2")
            ids = [r["task_id"] for r in cur.fetchall()]
            if len(ids) == 1:
                rows = ts.rows(ids[0])
        stages = [
            {"stage": r.stage, "shot": r.shot_id, "status": r.status,
             "elapsed": round(r.elapsed_s, 1), "output": r.output_path,
             "error": r.error[:200]}
            for r in rows
        ]
        ts.close()
    except Exception:
        pass

    def listing(sub: str, exts: tuple[str, ...], *, min_bytes: int = 1000) -> list[str]:
        d = wd / sub
        if not d.is_dir():
            return []
        return sorted(
            p.relative_to(wd).as_posix() for p in d.iterdir()
            if p.suffix.lower() in exts and p.stat().st_size >= min_bytes
        )

    return {
        "task_id": task_id,
        "request": req,
        "job": job,
        "report": rep,
        "bible": {
            "title": bible.get("title"),
            "logline": bible.get("logline"),
            "style": bible.get("style"),
            "characters": bible.get("characters", []),
            "scenes": bible.get("scenes", []),
            "shots": bible.get("shots", []),
        },
        "stages": stages,
        "assets": {
            "characters": listing("characters", (".png",)),
            "props": listing("props", (".png",)),
            "scenes": listing("scenes", (".png",)),
            "keyframes": listing("keyframes", (".png",)),
            "clips": listing("generated_clips", (".mp4",)),
            "final": listing("final", (".mp4",)),
            "cover": listing("cover", (".jpg", ".png")),
            "subtitles": listing("subtitles", (".ass", ".srt"), min_bytes=1),
            "audio": listing("audio", (".wav", ".mp3")),
        },
        "qc": qc,
        "mix": mix,
        "cost": cost.get("totals") if cost else None,
        # 磁盘上的档案存的是 sheets；兼容两种键名，前端不必感知历史格式
        "identity": {"characters": ident.get("characters") or ident.get("sheets") or []},
        "resolution": res,
        "performance": perf,
        "revision": rev or None,
    }


class ReworkBody(BaseModel):
    shot: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    motion: str = Field(min_length=1, max_length=3000)
    seed: int = Field(default=1234, ge=0, le=2147483647)


def _run_revision(source_id: str, revision: str, body: ReworkBody) -> None:
    from storyvision.core.pipeline.rework import revise_shot
    with _lock:
        _jobs[revision]["status"] = "running"
    try:
        report = revise_shot(_workdir(source_id), _workdir(revision),
                             body.shot, motion=body.motion, seed=body.seed)
    except Exception as e:
        with _lock:
            _jobs[revision].update(status="failed", error=str(e)[:800])
    else:
        with _lock:
            _jobs[revision].update(status="done" if report["qc"] == "PASS" else "qc_failed")


@app.post("/api/tasks/{task_id}/rework", status_code=202)
def create_revision(task_id: str, body: ReworkBody) -> dict:
    wd = _workdir(task_id)
    source = _read_json(wd / "logs/production_report.json")
    if not source:
        raise HTTPException(409, "请先完成原片")
    bible = _read_json(wd / "input/bible.json") or {}
    if body.shot not in {s.get("shot_id") for s in bible.get("shots", [])}:
        raise HTTPException(404, "镜头不存在")
    revision = "r" + uuid4().hex[:16]
    with _lock:
        _jobs[revision] = {"status": "queued", "title": f"{source.get('title', task_id)} · {body.shot} 修订"}
    _submit_job(revision, _run_revision, task_id, revision, body)
    return {"task_id": revision}


@app.post("/api/tasks/{task_id}/retry")
def retry(task_id: str) -> dict:
    """断点续跑：同一 task_id 再跑一次，已完成且产物存在的步骤自动跳过。"""
    wd = _workdir(task_id)
    if not wd.exists():
        raise HTTPException(404, "任务不存在")
    req = _read_json(wd / "input" / "request.json")
    story = (wd / "input" / "story.txt")
    if not req or not story.exists():
        raise HTTPException(400, "缺少原始请求，无法续跑")
    body = CreateTask(**{**req, "story": story.read_text(encoding="utf-8")})
    with _lock:
        if _jobs.get(task_id, {}).get("status") in {"queued", "running"}:
            raise HTTPException(409, "任务正在运行中，请等待当前执行完成")
        _jobs[task_id] = {**_jobs.get(task_id, {}), "status": "queued",
                          "started": time.time(), "error": ""}
    _submit_job(task_id, _run_job, task_id, body)
    return {"task_id": task_id, "status": "resumed"}


@app.get("/api/tasks/{task_id}/file/{rel_path:path}")
def get_file(task_id: str, rel_path: str):
    wd = _workdir(task_id).resolve()
    target = (wd / rel_path).resolve()
    if not target.is_relative_to(wd):
        raise HTTPException(403, "越界访问")
    # Do not expose input text, provider config, task databases, or raw logs.
    relative = target.relative_to(wd)
    material_files = {"material-edit.mp4", "credits.txt", "subtitle.srt", "edl.json",
                      "manifest.json", "qc.json", "report.json"}
    shown_dirs = {"props", "characters", "scenes", "keyframes", "generated_clips", "final", "cover", "subtitles", "audio", "takes"}
    shown_exts = {".mp4", ".png", ".jpg", ".webp", ".mp3", ".wav", ".srt", ".ass"}
    if relative.parts and relative.parts[0] == "takes" and target.suffix.lower() not in {".png", ".mp4"}:
        raise HTTPException(404, "产物不存在")
    if not (relative.as_posix() in material_files or
            (relative.parts and relative.parts[0] in shown_dirs and target.suffix.lower() in shown_exts)):
        raise HTTPException(404, "产物不存在")
    if not target.is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(target, headers={"X-Content-Type-Options": "nosniff"})


@app.exception_handler(Exception)
async def on_error(request: Request, exc: Exception):
    route = getattr(request.scope.get("route"), "path", "<unmatched>")
    request_id = report_error(logger, "unhandled_request", exc, method=request.method, route=route)
    message = failure_message(request_id)
    return JSONResponse(
        status_code=500, content={"detail": message, "error": message, "request_id": request_id},
        headers={"X-Request-ID": request_id},
    )


@app.get("/classic", response_class=HTMLResponse)
def classic_page():
    return HTMLResponse((STATIC / "index.html").read_text("utf-8"))


@app.get("/studio.js")
def studio_script():
    return FileResponse(STATIC / "studio.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/studio.css")
def studio_css():
    return FileResponse(STATIC / "studio.css", media_type="text/css",
                        headers={"Cache-Control": "no-cache"})


@app.get("/crawler.js")
def crawler_script():
    return FileResponse(STATIC / "crawler.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/crawler.css")
def crawler_css():
    return FileResponse(STATIC / "crawler.css", media_type="text/css",
                        headers={"Cache-Control": "no-cache"})


from storyvision.adapters.crawlers.base import CrawlerError
from storyvision.api.crawlers import router as crawler_router
from storyvision.api.studio import router as studio_router
from storyvision.api.material_bin import router as media_router

app.include_router(studio_router)
app.include_router(media_router)
app.include_router(crawler_router)


@app.exception_handler(CrawlerError)
def on_crawler_error(_req, exc: CrawlerError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


def main() -> None:  # pragma: no cover - 入口
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("STORYVISION_WEB_PORT", "8767")))

from storyvision.api.production import router as production_router, resume_pending  # noqa: E402
app.include_router(production_router)

try:
    from storyvision.visual_quality.api import router as visual_quality_router  # noqa: E402

    app.include_router(visual_quality_router)
except Exception:  # pragma: no cover - 视觉增强依赖未安装时不影响基础 Web 服务
    pass

from fastapi.staticfiles import StaticFiles

from storyvision.api.v114 import router as v114_router  # noqa: E402
from storyvision.api.v12 import router as v12_router  # noqa: E402
from storyvision.api.v15 import router as v15_router  # noqa: E402

app.include_router(v114_router)
app.include_router(v12_router)
app.include_router(v15_router)
from storyvision.api.workbench_runtime import router as workbench_router
app.include_router(workbench_router)
from storyvision.api.workflows import router as workflow_router
app.include_router(workflow_router)
from storyvision.api.workbench_sound import router as workbench_sound_router
app.include_router(workbench_sound_router)
from storyvision.api.v16 import router as v16_router  # noqa: E402
app.include_router(v16_router)

_DIST_DIR = Path(os.environ.get("STORYVISION_FRONTEND_DIST", str(STATIC / "dist")))
if (_DIST_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(_DIST_DIR / "assets")), name="v114_root_assets")
    app.mount("/app/assets", StaticFiles(directory=str(_DIST_DIR / "assets")), name="v114_assets")


@app.get("/app", include_in_schema=False)
@app.get("/app/{subpath:path}", include_in_schema=False)
def archived_workbench_url(request: Request, subpath: str = ""):
    from fastapi.responses import RedirectResponse

    target = "/" + subpath if subpath in {"materials", "novel", "production"} else "/studio"
    if request.url.query:
        target += "?" + request.url.query
    return RedirectResponse(target, status_code=307)
