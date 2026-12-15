"""StoryVision Web API：真实接通生产管线的最小管理界面后端。

设计约束：
- 任务在后台线程执行，进度从 `TaskStore` 实时读取，不是假进度条。
- 所有产物（关键帧/片段/成片/QC/混音/成本）都以静态文件提供，
  前端拿到的是磁盘上真实存在的文件。
- 断点续跑复用 `produce()` 的 tasks.db：同一 task_id 再跑一次会跳过已完成步骤。

启动：`storyvision-web` 或 `uvicorn storyvision.api.app:app --port 8080`
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from storyvision.core.pipeline.production import ProductionOptions, produce
from storyvision.core.taskstore import TaskStore

STATIC = Path(__file__).parent / "static"
ARTIFACTS = Path(os.environ.get("STORYVISION_WEB_DIR", "./artifacts/web"))

app = FastAPI(title="StoryVision", version="1.0.0")

_jobs: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()
_workers = ThreadPoolExecutor(max_workers=1, thread_name_prefix="storyvision")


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


def _run_material(task_id: str, body: MaterialTask) -> None:
    from storyvision.core.pipeline.material_edit import edit_material, plan_edit
    wd = _workdir(task_id)
    with _lock:
        _jobs[task_id]["status"] = "running"
    try:
        from storyvision.api.studio import read_references
        from storyvision.core.director.routes import route_context
        refs = body.references or ([{"id": body.reference_id, "role": "overall"}] if body.reference_id else [])
        style = read_references(refs, body.style_notes)
        if not refs and body.style_route != "auto":
            style = {**(style or {}), "style_route": route_context(body.style_route)}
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
        plan = plan_edit(body.topic, planner=body.planner, style=style,
                         max_beats=max_beats, available_media=available_media)
        report = edit_material(plan, wd, local=local,
                               own=body.own, commons=body.commons, reference_style=style)
    except Exception as e:
        with _lock:
            _jobs[task_id].update(status="failed", error=str(e)[:800])
    else:
        with _lock:
            _jobs[task_id].update(status="done" if report["qc"] == "PASS" else "qc_failed")


@app.get("/materials", response_class=HTMLResponse)
def materials_page() -> HTMLResponse:
    return HTMLResponse((STATIC / "studio.html").read_text("utf-8"))


@app.post("/api/materials", status_code=202)
def create_material(body: MaterialTask) -> dict:
    from storyvision.api.studio import read_references
    from storyvision.core.director.routes import ROUTES
    if body.style_route != "auto" and body.style_route not in ROUTES:
        raise HTTPException(422, "风格路线无效")
    read_references(body.references or ([{"id": body.reference_id, "role": "overall"}] if body.reference_id else []),
                    body.style_notes)
    if body.media_bin:
        from storyvision.api.material_bin import bin_path
        body.library = str(bin_path(body.media_bin).resolve())
    task_id = "m" + uuid4().hex[:16]
    wd = _workdir(task_id)
    wd.mkdir(parents=True, exist_ok=False)
    (wd / "material_request.json").write_text(body.model_dump_json(), "utf-8")
    with _lock:
        _jobs[task_id] = {"status": "queued", "title": body.topic}
    _workers.submit(_run_material, task_id, body)
    return {"task_id": task_id}


@app.get("/api/materials/{task_id}")
def material_detail(task_id: str) -> dict:
    wd = _workdir(task_id)
    if not (wd / "material_request.json").is_file():
        raise HTTPException(404, "素材任务不存在")
    report = _read_json(wd / "report.json")
    with _lock:
        info = dict(_jobs.get(task_id, {}))
    info.setdefault("status", ("done" if report["qc"] == "PASS" else "qc_failed") if report else "interrupted")
    return {**info, "report": report, "edl": _read_json(wd / "edl.json")}


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    f = STATIC / "studio.html"
    if not f.exists():
        raise HTTPException(500, "前端文件缺失")
    return HTMLResponse(f.read_text(encoding="utf-8"))


@app.get("/api/health")
def health() -> dict:
    from storyvision.plugins import autoload_plugins, registry
    from storyvision.core.config import load_config

    autoload_plugins()
    cfg = load_config()
    out: dict[str, Any] = {"ok": True, "config_path": str(Path("storyvision.yaml").resolve())}
    try:
        tela = registry.get("video_backend", "tela")()
        out["tela"] = {"bin": tela.tela_bin, "health": tela.health()}
    except Exception as e:
        out["tela"] = {"error": str(e)}
    try:
        img = registry.get("image_backend", "tela")()
        out["image_backend"] = {"name": img.name, "health": img.health()}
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
    _workers.submit(_run_job, task_id, body)
    return {"task_id": task_id, "workdir": str(wd)}


@app.get("/api/tasks")
def list_tasks() -> list[dict]:
    rows: list[dict] = []
    if ARTIFACTS.exists():
        for d in sorted(ARTIFACTS.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not d.is_dir() or d.name.startswith("_") or (d / "material_request.json").is_file():
                continue
            rep = _read_json(d / "logs" / "production_report.json") or {}
            job = _jobs.get(d.name, {})
            rows.append({
                "task_id": d.name,
                "title": rep.get("title") or job.get("title") or d.name,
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

    def listing(sub: str, exts: tuple[str, ...]) -> list[str]:
        d = wd / sub
        if not d.is_dir():
            return []
        return sorted(
            str(p.relative_to(wd)) for p in d.iterdir()
            if p.suffix.lower() in exts and p.stat().st_size > 1000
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
            "keyframes": listing("keyframes", (".png",)),
            "clips": listing("generated_clips", (".mp4",)),
            "final": listing("final", (".mp4",)),
            "cover": listing("cover", (".jpg", ".png")),
            "subtitles": listing("subtitles", (".ass", ".srt")),
            "audio": listing("audio", (".wav", ".mp3")),
        },
        "qc": qc,
        "mix": mix,
        "cost": cost.get("totals") if cost else None,
        # 磁盘上的档案存的是 sheets；兼容两种键名，前端不必感知历史格式
        "identity": {"characters": ident.get("characters") or ident.get("sheets") or []},
        "resolution": res,
        "performance": perf,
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
    _workers.submit(_run_revision, task_id, revision, body)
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
        _jobs[task_id] = {**_jobs.get(task_id, {}), "status": "queued",
                          "started": time.time(), "error": ""}
    _workers.submit(_run_job, task_id, body)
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
    shown_dirs = {"characters", "scenes", "keyframes", "generated_clips", "final", "cover", "subtitles", "audio"}
    shown_exts = {".mp4", ".png", ".jpg", ".webp", ".mp3", ".wav", ".srt", ".ass"}
    if not (str(relative) in material_files or
            (relative.parts and relative.parts[0] in shown_dirs and target.suffix.lower() in shown_exts)):
        raise HTTPException(404, "产物不存在")
    if not target.is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(target, headers={"X-Content-Type-Options": "nosniff"})


@app.exception_handler(Exception)
def on_error(_req, exc):  # noqa: ANN001
    return JSONResponse(status_code=500, content={"error": str(exc)[:800]})


@app.get("/classic", response_class=HTMLResponse)
def classic_page():
    return HTMLResponse((STATIC / "index.html").read_text("utf-8"))


@app.get("/studio.js")
def studio_script():
    return FileResponse(STATIC / "studio.js", media_type="text/javascript")


@app.get("/studio.css")
def studio_css():
    return FileResponse(STATIC / "studio.css", media_type="text/css")


from storyvision.api.studio import router as studio_router
from storyvision.api.material_bin import router as media_router

app.include_router(studio_router)
app.include_router(media_router)


def main() -> None:  # pragma: no cover - 入口
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("STORYVISION_WEB_PORT", "8767")))
