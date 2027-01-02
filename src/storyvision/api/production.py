"""Local autonomous production, using Studio's durable render stages."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
from threading import RLock
from time import time
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from storyvision.core.file_lock import lock_fd
from storyvision.api import production_media, studio
from storyvision.core.director.routes import ROUTES

router = APIRouter()
router.include_router(production_media.router)
_jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="asset-production")
_lock = RLock()
_active: set[Path] = set()
_CONTROL = "production_job.json"
_NEXT = {"prompts": "keyframes", "frames": "clips", "clips": "export"}
_TERMINAL = {"done", "qc_failed", "failed", "canceled"}


class ProductionInput(BaseModel):
    title: str = Field(default="", max_length=100)
    concept: str = Field(default="", max_length=40000)
    input_kind: Literal["concept", "prompt", "script", "storyboard", "media"] = "concept"
    cinematography: str = Field(default="", max_length=500)
    asset_cap: int | None = Field(default=None, ge=4, le=600)
    draft_id: str = Field(default="", max_length=25)
    reference_role: Literal["overall", "lighting", "camera", "grade"] = "overall"
    brief: str = Field(default="", max_length=2800)
    style: str = "drama"
    seconds: float = Field(default=5, ge=3, le=1200)
    aspect: Literal["16:9", "9:16"] = "16:9"
    profile: Literal["480p", "720p", "1080p", "1440p", "2160p"] = "1080p"
    keyframe_backend: Literal["tela", "comfyui"] = "tela"
    native_hd: bool = False
    visual_quality_style: Literal["auto", "urban_live", "anime_2d", "art_film", "landscape", "off"] = "auto"
    sound: Literal["ambient", "silent", "uploaded"] = "ambient"
    palette_guide: bool = False
    reference_ids: list[str] = Field(default_factory=list, max_length=4)
    # Repeated submissions from the same browser must not create new GPU work.
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")


def _read(path: Path) -> dict:
    return json.loads(path.read_text("utf-8"))


def _control(wd: Path) -> dict:
    return _read(wd / _CONTROL)


def _save(wd: Path, state: dict, **fields) -> None:
    state.update(fields, updated_at=time())
    studio._save(wd / _CONTROL, state)


def _project(task_id: str) -> Path:
    from storyvision.api.app import _workdir
    wd = _workdir(task_id)
    if not (wd / _CONTROL).is_file():
        raise HTTPException(404, "制作项目不存在")
    return wd.resolve()


def _references(body: studio.PlanInput, *, digest: bool = False):
    from storyvision.core.director.reference import merge_references
    items = []
    hashes = []
    for item in body.references:
        ref = studio._ref(item["id"])
        if not (ref / "analysis.json").is_file():
            raise HTTPException(409, "参考片还未分析完成")
        items.append((item["id"], _read(ref / "analysis.json"), "overall"))
        if digest:
            from storyvision.core.pipeline.takes import file_sha
            hashes.append(file_sha(ref / "source.video"))
    merged = merge_references(items, f"Project medium: {ROUTES[body.style_route].medium}. " + body.notes)
    if merged:
        merged["reference_only_sha256"] = hashes
    return merged


def _retake_failed_clips(wd: Path) -> list[str]:
    from storyvision.core.pipeline.takes import archive
    gate_path = wd / "logs/delivery_gate.json"
    if not gate_path.is_file():
        return []
    gate = _read(gate_path)
    cfg_path = wd / "input/studio.json"
    plan = _read(wd / "input/plan.json")
    allowed = {s["shot_id"] for s in plan["bible"]["shots"]}
    ids = sorted({f["shot_id"] for f in gate.get("findings", [])
                  if f["shot_id"] in allowed and f["code"] in {"frozen_clip", "clip_unreadable", "reference_visual_copy"}})
    if not ids:
        return ids
    cfg = _read(cfg_path)
    seeds = cfg.setdefault("shot_seeds", {})
    for sid in ids:
        if (wd / "generated_clips" / f"{sid}.mp4").is_file():
            archive(wd, "shot", sid, reason="自动制作：未通过完整解码或冻结检查")
        key = f"clip:{sid}"
        base = int.from_bytes(sha256(f"{wd.name}:retry:{sid}".encode()).digest()[:4], "big")
        seeds[key] = (int(seeds.get(key, base)) + 1) % (2 ** 31)
    studio._save(cfg_path, cfg)
    return ids


def _execute(wd: Path) -> None:
    while True:
        with _lock:
            state = _control(wd)
            if state["desired"] != "run":
                _save(wd, state, status="paused" if state["desired"] == "pause" else "canceled")
                return
            info = studio._state(wd)
            found = info["status"]
            if found in {"done", "qc_failed"}:
                _save(wd, state, status=found, phase="complete", error="")
                return
            phase = _NEXT.get(found, "plan")
            _save(wd, state, status="running", phase=phase)
        expected = {"plan": "prompts", "keyframes": "frames", "clips": "clips", "export": "done"}[phase]
        for attempt in range(2):
            try:
                if phase == "plan":
                    cfg = _read(wd / "input/studio.json")
                    cfg["story"] = (wd / "input/story.txt").read_text("utf-8")
                    body = studio.PlanInput.model_validate(cfg)
                    ref = _references(body, digest=True)
                    ref = production_media.prepare(wd, cfg.get("production_reference_role", "overall"),
                                                   cfg.get("notes", ""), ref)
                    studio._run_plan(wd, body, ref)
                    if studio._state(wd)["status"] == "prompts":
                        plan = _read(wd / "input/plan.json")
                        bible = plan["bible"]
                        assets = sum(len(bible.get(k, [])) for k in ("characters", "scenes", "props"))
                        planned = assets + 2 * len(bible.get("shots", []))
                        budget = cfg.get("production_asset_cap")
                        if budget is not None and planned > budget:
                            studio._save(wd / "studio_state.json", {"status": "draft_failed",
                                         "error": f"分镜需 {planned} 项必要资产，超过本项目上限 {budget}；未开始 GPU 推理"})
                        else:
                            with _lock:
                                _save(wd, _control(wd), planned_assets=planned)
                else:
                    plan = _read(wd / "input/plan.json")
                    studio._save(wd / "studio_state.json", {
                        "status": "running", "phase": phase, "resume": found,
                        "owner": os.getpid(), "started_at": time(), "updated_at": time(),
                    })
                    studio._run_stage(wd, phase, plan, found)
                result = studio._state(wd)
                if result["status"] == expected or (phase == "export" and result["status"] == "qc_failed"):
                    break
                raise RuntimeError(result.get("error") or f"{phase}: {result['status']}")
            except Exception as exc:
                detail = str(exc)[:850]
                with _lock:
                    state = _control(wd)
                    failures = (state.get("failures", []) + [
                        {"phase": phase, "attempt": attempt + 1, "error": detail, "at": time()}
                    ])[-20:]
                    _save(wd, state, failures=failures, error=detail)
                    if state["desired"] != "run":
                        break
                    if attempt != 0:
                        _save(wd, state, status="failed")
                        return
                    if phase == "keyframes":
                        qc_path = wd / "logs/production_image_qc.json"
                        if qc_path.is_file():
                            ids = [sid for sid, row in _read(qc_path).items() if row["status"] == "fail"]
                            cfg_path = wd / "input/studio.json"
                            cfg = _read(cfg_path)
                            seeds = cfg.setdefault("shot_seeds", {})
                            for sid in ids:
                                key = f"keyframe:{sid}"
                                seeds[key] = (int(seeds.get(key, uuid4().int % (2 ** 31))) + 1) % (2 ** 31)
                            studio._save(cfg_path, cfg)
                    if phase == "clips":
                        ids = _retake_failed_clips(wd)
                        if ids:
                            failures[-1]["retake_only"] = ids
                            _save(wd, state, failures=failures)
        with _lock:
            state = _control(wd)
            if state["desired"] == "run":
                _save(wd, state, error="")


def _leased(wd: Path) -> None:
    try:
        with (wd / ".production-controller.lock").open("a") as fh:
            try:
                lock_fd(fh.fileno(), blocking=False)
            except BlockingIOError:
                return
            _execute(wd)
    except Exception as exc:
        with _lock:
            _save(wd, _control(wd), status="failed", error=str(exc)[:850])
    finally:
        with _lock:
            _active.discard(wd)
            # Covers resume arriving after pause is saved but before worker cleanup.
            if (wd / _CONTROL).is_file():
                state = _control(wd)
                if state["desired"] == "run" and state["status"] == "queued":
                    _schedule(wd)


def _schedule(wd: Path) -> None:
    if wd not in _active:
        _active.add(wd)
        _jobs.submit(_leased, wd)


def resume_pending() -> None:
    with _lock:
        for p in studio._root().glob(f"p*/{_CONTROL}"):
            try:
                state = _read(p)
            except (OSError, ValueError):
                continue
            if state["desired"] == "run" and state["status"] not in _TERMINAL:
                _schedule(p.parent.resolve())
            elif state["desired"] in {"pause", "cancel"} and state["status"] not in _TERMINAL:
                _save(p.parent, state, status="paused" if state["desired"] == "pause" else "canceled")


def _file(name: str):
    from storyvision.api.app import STATIC
    return FileResponse(STATIC / name, headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})


@router.get("/production")
def production_page():
    from fastapi.responses import HTMLResponse
    dist_index = Path(os.environ.get("STORYVISION_FRONTEND_DIST", str(Path(__file__).parent / "static" / "dist"))) / "index.html"
    if dist_index.is_file():
        return HTMLResponse(
            dist_index.read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache", "Expires": "0"},
        )
    raise HTTPException(503, "工作室尚未构建，请在 frontend 运行 npm run build")


@router.get("/legacy/production")
def legacy_production_page():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/production", status_code=307)


@router.get("/production.js")
def production_script():
    return _file("production.js")


@router.post("/api/production", status_code=202)
def submit_production(req: ProductionInput):
    if req.style not in ROUTES or (len(req.concept.strip()) < 12 and req.input_kind != "media"):
        raise HTTPException(422, "请选择视觉路线，并输入至少 12 字的创意、剧本或分镜")
    from storyvision.api.app import _workdir
    salt = sha256(req.request_id.encode()).hexdigest()[:24]
    # Make idempotency local to this instance of the project artifact directory.
    tid = "p" + salt
    exclude = {"request_id"}
    if req.profile == "1080p":
        exclude.add("profile")
    if req.keyframe_backend == "tela":
        exclude.add("keyframe_backend")
    if not req.native_hd:
        exclude.add("native_hd")
    if req.visual_quality_style == "auto":
        exclude.add("visual_quality_style")
    fingerprint = sha256(req.model_dump_json(exclude=exclude).encode()).hexdigest()
    wd = _workdir(tid).resolve()
    with _lock:
        if (wd / _CONTROL).is_file():
            state = _control(wd)
            if state["fingerprint"] != fingerprint:
                raise HTTPException(409, "相同提交标识对应不同输入")
            return {"task_id": tid}
        if req.draft_id:
            draft_rows = production_media._rows(production_media._draft(req.draft_id))
        else:
            draft_rows = []
        if req.sound == "uploaded" and not any(row["role"] == "music" for row in draft_rows):
            raise HTTPException(422, "请选择独立项目的配乐文件")
        if req.input_kind == "media" and not any(row["role"].startswith("source_") for row in draft_rows):
            raise HTTPException(422, "素材起步需要一份获授权的图片或视频，不是仅供参考的素材")
        creative = req.concept.strip() or "使用项目中已授权的画面素材建立一个可见动作：保留材质和色彩，构成有明确开头和结束的短片。"
        budget_note = f" Total character, scene, prop, keyframe and clip count must be at most {req.asset_cap}." if req.asset_cap is not None else ""
        body = studio.PlanInput(
            title=req.title.strip() or creative[:45],
            story=creative,
            brief=("Autonomous production from the supplied concept/script. Use a small, coherent cast, "
                   "stage physical action for the requested runtime, do not invent platform UI or title overlays. "
                   "Keep performances visual; leave narration and dialogue empty unless essential. "
                   "Do not reproduce anyone or any frame from Reference Only clips. "
                   + f" Input format: {req.input_kind}." + budget_note + " " + req.brief),
            notes=req.cinematography,
            style_route=req.style, target_duration_s=req.seconds, aspect=req.aspect,
            render_mode="tela_full", keyframe_backend=req.keyframe_backend, profile=req.profile,
            native_hd=req.native_hd,
            palette_guide=req.palette_guide,
            audio_mode="original" if req.sound == "silent" else "auto",
            references=[{"id": rid, "role": "overall"} for rid in dict.fromkeys(req.reference_ids)],
        )
        _references(body)
        # Recoverable initial state: controller record is committed last.
        production_media.import_draft(wd, req.draft_id)
        studio._save(wd / "input/studio.json", {
            **body.model_dump(exclude={"story", "prompt"}), "production_input_kind": req.input_kind,
            "production_reference_role": req.reference_role, "production_asset_cap": req.asset_cap,
            "production_sound": req.sound, "visual_quality_style": req.visual_quality_style,
        })
        (wd / "input/story.txt").write_text(body.story, "utf-8")
        studio._save(wd / "studio_state.json", {"status": "planning", "owner": os.getpid()})
        _save(wd, {}, title=body.title, fingerprint=fingerprint, status="queued",
              desired="run", phase="plan", failures=[], created_at=time())
        _schedule(wd)
    return {"task_id": tid}


def _public(state: dict) -> dict:
    return {k: v for k, v in state.items() if k != "fingerprint"}


@router.get("/api/production")
def history():
    projects = []
    for path in studio._root().glob(f"p*/{_CONTROL}"):
        try:
            projects.append({"task_id": path.parent.name, **_public(_read(path))})
        except (ValueError, OSError):
            continue
    return sorted(projects, key=lambda x: x["created_at"], reverse=True)[:100]


def _inventory(detail: dict) -> list[dict]:
    bible = (detail.get("plan") or {}).get("bible") or {}
    rows = {(r["stage"], r["shot"]): r for r in detail.get("stages", [])}
    origins = detail.get("clips", {})
    assets = []
    def entry(stage, ident, rel, deps=(), label=None):
        r = rows.get((stage, ident)) or {}
        ready = rel in files
        return {"id": f"{stage}:{ident}", "kind": stage, "name": label or ident,
                "depends_on": list(deps), "status": "ready" if ready else r.get("status", "pending"),
                "file": rel if ready else None, "origin": "generated_asset",
                **({"renderer": origins.get(ident, {}).get("mode")} if stage == "clip" else {})}

    files = {f for group in detail.get("assets", {}).values() for f in group}
    for ref in detail.get("references", []):
        assets.append({"id": "reference:"+ref["id"], "kind": "reference",
                       "name": ref["id"], "origin": "reference_only", "status": "ready",
                       "file": None, "depends_on": []})
    for ch in bible.get("characters", []):
        assets.append(entry("character", ch["id"], f"characters/{ch['id']}.png", label=ch.get("name")))
    for sc in bible.get("scenes", []):
        assets.append(entry("scene", sc["id"], f"scenes/{sc['id']}.png", label=sc.get("name")))
    for prop in bible.get("props", []):
        assets.append(entry("prop", prop["id"], f"props/{prop['id']}.png", label=prop.get("name")))
    for shot in bible.get("shots", []):
        sid = shot["shot_id"]
        deps = ["character:"+c for c in shot.get("characters", [])]
        if shot.get("scene_id"):
            deps.append("scene:"+shot["scene_id"])
        deps.extend("prop:"+pid for pid in shot.get("props", []))
        assets.append(entry("keyframe", sid, f"keyframes/{sid}.png", deps))
        assets.append(entry("clip", sid, f"generated_clips/{sid}.mp4", ["keyframe:"+sid]))
    return assets


def _relative_output(wd: Path, value: str | None) -> str | None:
    if not value:
        return None
    target = (wd / value).resolve()
    final_dir = (wd / "final").resolve()
    if target.is_relative_to(final_dir) and target.is_file() and target.suffix == ".mp4":
        return target.relative_to(wd).as_posix()
    return None


@router.get("/api/production/{task_id}")
def production_status(task_id: str):
    wd = _project(task_id)
    state = _control(wd)
    detail = studio.studio_detail(task_id)
    media_rows = production_media.library(wd)
    refs_used = wd / "logs/keyframe_refs.json"
    actual = _read(refs_used) if refs_used.is_file() else {}
    assets = _inventory(detail)
    inventory = {item["id"]: item for item in assets}
    for row in media_rows:
        aid, role = row["id"], row["role"]
        assets.append({"id": aid, "kind": role, "name": row["name"], "status": "ready",
                       "origin": "reference_only" if role.startswith("reference") else "user_asset",
                       "url": f"/api/production/{task_id}/library/{aid}", "depends_on": []})
        for sid, payload in actual.items():
            if any(f"/{aid}/" in path for path in payload.get("refs", {})):
                k = inventory.get("keyframe:" + sid)
                if k:
                    k["depends_on"].append(aid)
    report = detail["report"] or {}
    return {"task_id": task_id, **_public(state),
            "assets": assets, "reference_trace": detail["reference_trace"],
            "shots": [{"id": s["shot_id"], "text": s.get("visual") or s.get("action"),
                       "seconds": s.get("duration")} for s in ((detail.get("plan") or {}).get("bible") or {}).get("shots", [])],
            "music": next((a for a in assets if a["kind"] == "music"), None),
            "image_qc": _read(wd / "logs/production_image_qc.json") if (wd / "logs/production_image_qc.json").is_file() else {},
            "input_qc": _read(wd / "logs/production_input_qc.json") if (wd / "logs/production_input_qc.json").is_file() else {},
            "final": _relative_output(wd, report.get("final")) if state["status"] in {"done", "qc_failed"} else None,
            "qc": report.get("qc"), "progress": detail.get("progress"),
            "handoff": report.get("edit_bundle", False)}


@router.post("/api/production/{task_id}/{action}", status_code=202)
def production_action(task_id: str, action: Literal["pause", "cancel", "resume"]):
    wd = _project(task_id)
    with _lock:
        state = _control(wd)
        if state["status"] in {"done", "qc_failed", "canceled"}:
            raise HTTPException(409, "任务已经结束")
        if action == "resume":
            if state["status"] == "running" and state["desired"] == "run":
                return _public(state)
            _save(wd, state, desired="run", status="queued")
            _schedule(wd)
        else:
            _save(wd, state, desired=action)
            if wd not in _active or state["status"] in {"queued", "paused", "failed"}:
                _save(wd, state, status="paused" if action == "pause" else "canceled")
        return _public(state)


@router.get("/api/production/{task_id}/library/{asset_id}")
def library_file(task_id: str, asset_id: str):
    wd = _project(task_id)
    row = next((x for x in production_media.library(wd) if x["id"] == asset_id), None)
    if not row:
        raise HTTPException(404, "素材不属于此项目")
    path = production_media.asset_path(wd, row).resolve()
    if not path.is_relative_to((wd / "production_library").resolve()) or not path.is_file():
        raise HTTPException(404, "素材不可读")
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})


@router.get("/api/production-public-references")
def public_references(q: str, kind: Literal["video", "image"] = "video"):
    from storyvision.adapters.assets.search import CommonsSearchBusy, commons_search, openverse_images
    if not 2 <= len(q.strip()) <= 100:
        raise HTTPException(422, "请输入 2–100 字的检索词")
    provider, fallback = "wikimedia", False
    try:
        rows = commons_search(q.strip(), limit=8, kind=kind)
    except (ValueError, OSError) as exc:
        if kind == "video":
            if isinstance(exc, CommonsSearchBusy):
                raise HTTPException(503, "Wikimedia Commons 搜索服务繁忙；可稍后重试、搜索当前项目素材或上传本地参考",
                                    headers={"Retry-After": "60"}) from exc
            raise HTTPException(503, "公共视频目录暂不可用；可搜索当前项目素材或上传本地参考") from exc
        rows = []
    if kind == "image" and not rows:
        try:
            rows = openverse_images(q.strip())
        except (ValueError, OSError) as backup_exc:
            raise HTTPException(503, "Commons 未返回可用图片，Openverse 检索失败；可搜索当前项目素材或上传本地参考",
                                headers={"Retry-After": "60"}) from backup_exc
        provider, fallback = "openverse", True
    return {"provider": provider, "fallback": fallback,
            "items": [{k: getattr(row, k) for k in ("title", "page", "license", "license_url", "author")} for row in rows]}


@router.post("/api/production/{task_id}/retake/{kind}/{sid}", status_code=202)
def retake(task_id: str, kind: Literal["clip", "keyframe"], sid: str):
    from storyvision.core.pipeline.takes import archive
    from storyvision.core.taskstore import TaskStore
    wd = _project(task_id)
    with _lock:
        state = _control(wd)
        if wd in _active or state["status"] not in {"done", "qc_failed", "failed", "paused"}:
            raise HTTPException(409, "项目正在运行，或尚无可复用的制作阶段")
        plan_path = wd / "input/plan.json"
        if not plan_path.is_file():
            raise HTTPException(409, "项目没有已保存的分镜")
        if sid not in {s["shot_id"] for s in _read(plan_path)["bible"]["shots"]}:
            raise HTTPException(404, "分镜不存在")
        if not (wd / "keyframes" / f"{sid}.png").is_file():
            raise HTTPException(409, "目标镜头没有已生成的首帧")
        archive(wd, "shot", sid, reason="素材工作台单项返工")
        cfg_path = wd / "input/studio.json"
        cfg = _read(cfg_path)
        seeds = cfg.setdefault("shot_seeds", {})
        key = kind + ":" + sid
        seeds[key] = (int(seeds.get(key, uuid4().int % (2 ** 31))) + 1) % (2 ** 31)
        studio._save(cfg_path, cfg)
        ts = TaskStore(wd / "tasks.db")
        try:
            with ts.conn:
                for stage, group, suffix in [("clip", "generated_clips", ".mp4"),
                                              ("keyframe", "keyframes", ".png")][:2 if kind == "keyframe" else 1]:
                    ts.conn.execute("DELETE FROM tasks WHERE task_id=? AND stage=? AND shot_id=?", (task_id, stage, sid))
                    (wd / group / (sid + suffix)).unlink(missing_ok=True)
        finally:
            ts.close()
        studio._save(wd / "studio_state.json", {"status": "prompts" if kind == "keyframe" else "frames"})
        _save(wd, state, desired="run", status="queued", phase="keyframes" if kind == "keyframe" else "clips", error="")
        _schedule(wd)
        return {"status": "queued", "shot_id": sid}


@router.get("/api/production/{task_id}/prompt-context")
def workbench_prompt_context(task_id: str, shot_id: str, frame: int = 0, stop: int | None = None):
    """Only resolve a completed request selected by this project's clip index."""
    from storyvision.core.director.prompt_manifest import context_at_frame

    wd = _project(task_id)
    index = wd / "logs/clip_sources.json"
    if not index.resolve().is_relative_to(wd.resolve()) or not index.is_file():
        raise HTTPException(404, "项目尚未保存生成请求")
    clip = _read(index).get(shot_id) or {}
    name = clip.get("prompt_manifest")
    root = (wd / "generated_clips").resolve()
    if not isinstance(name, str) or Path(name).name != name or not name.endswith(".prompt.json"):
        raise HTTPException(404, "该镜头没有可回读的实际请求")
    path = (root / name).resolve()
    if root.parent != wd.resolve() or path.parent != root or not path.is_file() or path.stat().st_size > 2_000_000:
        raise HTTPException(404, "请求记录不可用")
    manifest = _read(path)
    if (manifest.get("status") != "completed" or manifest.get("shot_id") != shot_id
            or not clip.get("job_id") or clip["job_id"] != manifest.get("job_id")):
        raise HTTPException(409, "请求记录与选定镜头不匹配")
    try:
        first = context_at_frame(manifest, frame)
        if stop is not None:
            if stop <= frame:
                raise IndexError
            last = context_at_frame(manifest, stop - 1)
            return {"first": first, "last_time": last["shot_local_time"], "stop_exclusive": stop,
                    "single_shot_request": True, "job_id": manifest["job_id"]}
        return {**first, "job_id": manifest["job_id"]}
    except IndexError as exc:
        raise HTTPException(422, "帧索引或区间超出该次镜头请求") from exc
