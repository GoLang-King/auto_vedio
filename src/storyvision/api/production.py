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

from storyvision.api import studio
from storyvision.core.director.routes import ROUTES

router = APIRouter()
_jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="asset-production")
_lock = RLock()
_active: set[Path] = set()
_CONTROL = "production_job.json"
_NEXT = {"prompts": "keyframes", "frames": "clips", "clips": "export"}
_TERMINAL = {"done", "qc_failed", "failed", "canceled"}


class ProductionInput(BaseModel):
    title: str = Field(default="", max_length=100)
    concept: str = Field(min_length=12, max_length=40000)
    brief: str = Field(default="", max_length=2800)
    style: str = "drama"
    seconds: float = Field(default=5, ge=3, le=1200)
    aspect: Literal["16:9", "9:16"] = "16:9"
    sound: Literal["ambient", "silent"] = "ambient"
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
                    studio._run_plan(wd, body, ref)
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
    import fcntl
    try:
        with (wd / ".production-controller.lock").open("a") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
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
    return _file("production.html")


@router.get("/production.js")
def production_script():
    return _file("production.js")


@router.post("/api/production", status_code=202)
def submit_production(req: ProductionInput):
    if req.style not in ROUTES or len(req.concept.strip()) < 12:
        raise HTTPException(422, "请选择视觉路线，并输入至少 12 字的创意、剧本或分镜")
    from storyvision.api.app import _workdir
    salt = sha256(req.request_id.encode()).hexdigest()[:24]
    # Make idempotency local to this instance of the project artifact directory.
    tid = "p" + salt
    fingerprint = sha256(req.model_dump_json(exclude={"request_id"}).encode()).hexdigest()
    wd = _workdir(tid).resolve()
    with _lock:
        if (wd / _CONTROL).is_file():
            state = _control(wd)
            if state["fingerprint"] != fingerprint:
                raise HTTPException(409, "相同提交标识对应不同输入")
            return {"task_id": tid}
        body = studio.PlanInput(
            title=req.title.strip() or req.concept.strip()[:45],
            story=req.concept.strip(),
            brief=("Autonomous production from the supplied concept/script. Use a small, coherent cast, "
                   "stage physical action for the requested runtime, do not invent platform UI or title overlays. "
                   "Keep performances visual; leave narration and dialogue empty unless essential. "
                   "Do not reproduce anyone or any frame from Reference Only clips. " + req.brief),
            style_route=req.style, target_duration_s=req.seconds, aspect=req.aspect,
            render_mode="tela_full", keyframe_backend="tela", palette_guide=req.palette_guide,
            audio_mode="original" if req.sound == "silent" else "auto",
            references=[{"id": rid, "role": "overall"} for rid in dict.fromkeys(req.reference_ids)],
        )
        _references(body)
        # Recoverable initial state: controller record is committed last.
        studio._save(wd / "input/studio.json", body.model_dump(exclude={"story", "prompt"}))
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
    report = detail["report"] or {}
    return {"task_id": task_id, **_public(state),
            "assets": _inventory(detail), "reference_trace": detail["reference_trace"],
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
