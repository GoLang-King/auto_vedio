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
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from storyvision.core.pipeline.production import ProductionOptions, produce
from storyvision.core.taskstore import TaskStore

STATIC = Path(__file__).parent / "static"
ARTIFACTS = Path("./artifacts/web")

app = FastAPI(title="StoryVision", version="1.0.0")

_jobs: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


class CreateTask(BaseModel):
    title: str = ""
    story: str = Field(min_length=20)
    profile: str = "1080p"
    aspect: str = "9:16"
    ref_mode: str = "refmod"
    image_steps: int = 6
    max_shots: int = 8
    budget_cny: float | None = None
    enable_i2v: bool = True
    music_dir: str = ""


def _safe_id(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", raw)[:48] or f"task{int(time.time())}"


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


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    f = STATIC / "index.html"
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
    task_id = f"t{int(time.time())}"
    wd = _workdir(task_id)
    wd.mkdir(parents=True, exist_ok=True)
    (wd / "input").mkdir(exist_ok=True)
    (wd / "input" / "story.txt").write_text(body.story, encoding="utf-8")
    (wd / "input" / "request.json").write_text(
        body.model_dump_json(indent=2), encoding="utf-8")
    with _lock:
        _jobs[task_id] = {"status": "queued", "created": time.time(),
                          "title": body.title, "profile": body.profile}
    threading.Thread(target=_run_job, args=(task_id, body), daemon=True).start()
    return {"task_id": task_id, "workdir": str(wd)}


@app.get("/api/tasks")
def list_tasks() -> list[dict]:
    rows: list[dict] = []
    if ARTIFACTS.exists():
        for d in sorted(ARTIFACTS.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not d.is_dir():
                continue
            rep = _read_json(d / "logs" / "production_report.json") or {}
            job = _jobs.get(d.name, {})
            rows.append({
                "task_id": d.name,
                "title": rep.get("title") or job.get("title") or d.name,
                "status": job.get("status") or ("done" if rep else "unknown"),
                "qc": rep.get("qc"),
                "shots": rep.get("shots"),
                "final": rep.get("final"),
                "updated": int(d.stat().st_mtime),
            })
    return rows


@app.get("/api/tasks/{task_id}")
def task_detail(task_id: str) -> dict:
    wd = _workdir(task_id)
    if not wd.exists():
        raise HTTPException(404, "任务不存在")
    job = _jobs.get(task_id, {})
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
    threading.Thread(target=_run_job, args=(task_id, body), daemon=True).start()
    return {"task_id": task_id, "status": "resumed"}


@app.get("/api/tasks/{task_id}/file/{rel_path:path}")
def get_file(task_id: str, rel_path: str):
    wd = _workdir(task_id).resolve()
    target = (wd / rel_path).resolve()
    if not str(target).startswith(str(wd)):
        raise HTTPException(403, "越界访问")
    if not target.exists() or not target.is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(target)


@app.exception_handler(Exception)
def on_error(_req, exc):  # noqa: ANN001
    return JSONResponse(status_code=500, content={"error": str(exc)[:800]})


def main() -> None:  # pragma: no cover - 入口
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8080)
