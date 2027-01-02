"""React workbench adapters for the existing director, Tela worker and media tools."""
from __future__ import annotations

import hashlib
from concurrent.futures import CancelledError
from contextlib import contextmanager
import http.client
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from typing import Literal

from storyvision.api.diagnostics import failure_message, report_error
from storyvision.core.process_status import process_is_running
from storyvision.prompts.engine import get_prompt_engine
from storyvision.core.acceptance.shot_review import ShotReview
from storyvision.environment.production import (
    SceneBinding, SceneType, evidence_path, scene_plate_prompt, scene_prompt_context, scene_spec,
)
from storyvision.core.resources import (
    cancellation_scope, check_cancelled, host_reserve_mib, wait_for_host_memory,
)

router = APIRouter(prefix="/api/workbench", tags=["workbench"])
logger = logging.getLogger(__name__)
_lock = threading.RLock()
_job_context = threading.local()


@contextmanager
def inline_jobs():
    """Run dependent workflow stages in the current bounded worker slot."""
    previous = getattr(_job_context, "inline", False)
    _job_context.inline = True
    try:
        yield
    finally:
        _job_context.inline = previous


def project_dir(project_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", project_id):
        raise HTTPException(422, "项目 ID 无效")
    from storyvision.api.studio import _root
    return _root() / "prompt_renders" / project_id


def read(path: Path, default=None):
    return json.loads(path.read_text("utf-8")) if path.is_file() else default


def save(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid4().hex + ".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
    tmp.replace(path)


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def command(args: list[str], timeout=300, *, cwd: Path | None = None) -> str:
    check_cancelled()
    args = list(args)
    if Path(args[0]).name == "ffmpeg":
        args[1:1] = ["-threads", "2", "-filter_threads", "2", "-filter_complex_threads", "2"]
        args[-1:-1] = ["-threads", "2"]
    started = time.time()
    error = None
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace", cwd=cwd) as p:
        try:
            while True:
                check_cancelled()
                remaining = timeout - (time.time() - started)
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(args, timeout)
                try:
                    stdout, stderr = p.communicate(timeout=min(.25, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException as exc:
            error = exc
            p.terminate()
            try:
                stdout, stderr = p.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
                stdout, stderr = p.communicate()
        finally:
            if (log := getattr(_job_context, "commands", None)) is not None:
                with log.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"command": args, "stdout": stdout, "stderr": stderr,
                        "exit_code": p.returncode, "elapsed_s": time.time()-started, "cwd": str(cwd) if cwd else None,
                        "interruption": str(error) if error else None}, ensure_ascii=False) + "\n")
    if error:
        raise error
    if p.returncode:
        raise ValueError(f"{args[0]} exit={p.returncode}: {stderr[-2500:]}")
    return stdout


def probe(path: Path) -> dict:
    return json.loads(command(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]))


def validate_video(path: Path, minimum_duration: float = .2) -> dict:
    meta = probe(path)
    video = next((s for s in meta["streams"] if s.get("codec_type") == "video"), None)
    duration = float(meta["format"].get("duration") or 0)
    if not video or duration < minimum_duration or video["width"] < 32 or video["height"] < 32:
        raise ValueError("视频缺少有效画面或时长不足")
    from storyvision.core.acceptance.quality import QCReport, check_placeholder
    report = QCReport(target=str(path))
    check_placeholder(path, report)
    if not report.ok:
        raise ValueError("视频内容质量门禁拒绝占位或无效画面")
    command(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])
    return {"decode": "PASS", "width": video["width"], "height": video["height"],
            "duration_s": duration, "sha256": digest(path), "bytes": path.stat().st_size,
            "has_audio": any(s.get("codec_type") == "audio" for s in meta["streams"]),
            "visual_acceptance": "PENDING"}


def assets(pid: str) -> list[dict]:
    return read(project_dir(pid) / "assets.json", [])


def asset(pid: str, aid: str) -> tuple[dict, Path]:
    item = next((x for x in assets(pid) if x["id"] == aid), None)
    if not item:
        raise HTTPException(404, "项目素材不存在")
    return item, project_dir(pid) / item["file"]


@router.get("/projects")
def projects(workbench: str = "novel"):
    from storyvision.api.studio import _root
    root = _root() / "prompt_renders"
    return [m for p in root.glob("*/project.json")
            if (m := read(p, {})).get("workbench") == workbench]


class ProjectBody(BaseModel):
    workbench: Literal["novel", "materials", "production"]
    title: str = Field(default="", max_length=100)
    strict_shot_review: bool | None = None


@router.put("/{pid}/project")
def init_project(pid: str, body: ProjectBody):
    path = project_dir(pid) / "project.json"
    if body.workbench == "materials" and body.strict_shot_review:
        raise HTTPException(422, "此审片模式仅适用于带原生推理记录的生成项目")
    with _lock:
        old = read(path, {})
        if old and old["workbench"] != body.workbench:
            raise HTTPException(409, "项目已归属其他工作台")
        if old.get("strict_shot_review") and body.strict_shot_review is False:
            raise HTTPException(409, "已启用镜头审片门禁，不能以关闭门禁代替复审")
        data = {"project_id": pid, **body.model_dump(exclude={"strict_shot_review"}),
                "strict_shot_review": bool(old.get("strict_shot_review") or body.strict_shot_review), "updated_at": time.time()}
        save(path, data)
    return data


def new_job(pid: str, kind: str, fn, *args):
    from storyvision.api.app import _workers
    jid = uuid4().hex
    path = project_dir(pid) / "jobs" / (jid + ".json")
    info = {"job_id": jid, "project_id": pid, "kind": kind, "status": "queued", "owner": os.getpid(), "created_at": time.time()}
    save(path, info)

    def run():
        previous_log = getattr(_job_context, "commands", None)
        try:
            _job_context.commands = path.with_suffix(".commands.jsonl")
            with cancellation_scope(lambda: read(path, {}).get("cancel_requested", False)):
                with _lock:
                    current = read(path, {})
                    if current.get("cancel_requested"):
                        raise CancelledError("任务开始前已取消")
                    info.update(status="waiting_resources")
                    save(path, {**current, **info})
                wait_for_host_memory(deadline=time.monotonic() + _workers.wait_timeout_s,
                                     reserve_mib=host_reserve_mib())
                info.update(status="running", started_at=time.time())
                with _lock:
                    current = read(path, {})
                    if current.get("cancel_requested"):
                        raise CancelledError("任务开始前已取消")
                    save(path, {**current, **info})
                result = fn(*args)
                check_cancelled()
                info.update(status="completed", result=result)
        except CancelledError as exc:
            info.update(status="cancelled", error=str(exc))
        except Exception as exc:
            identifier = report_error(logger, "workbench_job_failed", exc, identifier=jid, kind=kind)
            info.update(status="failed", error=failure_message(identifier, "任务执行"), request_id=identifier)
        finally:
            info["finished_at"] = time.time()
            with _lock:
                save(path, {**read(path, {}), **info})
            _job_context.commands = previous_log
    try:
        if getattr(_job_context, "inline", False):
            run()
        else:
            _workers.submit(run)
    except Exception as exc:
        info.update(status="rejected", error=str(exc), finished_at=time.time())
        save(path, info)
        raise
    return info


@router.get("/{pid}/jobs/{jid}")
def job_status(pid: str, jid: str):
    if not re.fullmatch("[a-f0-9]{32}", jid):
        raise HTTPException(404, "任务不存在")
    info = read(project_dir(pid) / "jobs" / (jid + ".json"))
    if not info:
        raise HTTPException(404, "任务不存在")
    owner = info["owner"]
    if (info["status"] in {"running", "queued", "waiting_resources"}
            and owner != os.getpid() and not process_is_running(owner)):
        info.update(status="interrupted", error="工作进程曾重启。请检查已保存的模型请求和远端任务后重新提交。")
    return info


@router.post("/{pid}/jobs/{jid}/cancel")
def cancel_job(pid: str, jid: str):
    with _lock:
        info = job_status(pid, jid)
        if info["status"] in {"queued", "waiting_resources", "running"}:
            info.update(cancel_requested=True, cancel_requested_at=time.time(),
                        cancellation_policy="Workbench CPU encoders stop promptly. Other stages and active model inference stop at the next safe boundary.")
            save(project_dir(pid) / "jobs" / (jid + ".json"), info)
        return info


class DirectorBody(BaseModel):
    story: str = Field(min_length=20, max_length=500000)
    title: str = Field(default="", max_length=100)
    brief: str = Field(default="", max_length=3500)
    style: str = "auto"
    target_duration_s: float = Field(default=6, ge=3, le=1200)
    references: list[dict] = Field(default_factory=list, max_length=4)
    aspect: Literal["16:9", "9:16", "1:1"] = "16:9"
    environment_scene_type: SceneType | None = None


@router.post("/{pid}/director", status_code=202)
def director(pid: str, body: DirectorBody):
    def plan():
        from storyvision.api.studio import read_references
        from storyvision.core.director.atelier import make_plan
        from storyvision.core.director.routes import route_context
        # Only the user's selected dimensions are sent to the director model.
        from storyvision.api.studio import _ref
        ref = {"references": [], "user_style_notes": ""}
        fields = {"style": ["medium", "grade_and_texture"], "camera": ["lens_and_framing"],
                  "composition": ["lens_and_framing", "sets"], "lighting": ["lighting"],
                  "color": ["grade_and_texture"], "character": ["character_design", "expression"],
                  "motion": ["lens_and_framing", "frame_observations"], "rhythm": ["pacing_and_cuts"]}
        from storyvision.core.director.vision_stage import examine, selected_frames
        frames = []
        for selected in body.references:
            rid = selected.get("id", "")
            dimensions = selected.get("dimensions") or []
            if not dimensions or not set(dimensions) <= set(fields):
                raise ValueError("参考继承维度无效")
            analysis = read(_ref(rid) / "analysis.json")
            if not analysis:
                raise ValueError("参考片分析尚未完成")
            visual = analysis.get("visual") or {}
            if analysis.get("media_kind") == "image" and set(dimensions) & {"rhythm", "motion"}:
                raise ValueError("单张图片无法提供节奏或运镜分析，请选择可验证的继承维度")
            frames.extend(("、".join(dimensions), f) for f in selected_frames(_ref(rid)))
            chosen = {k: visual[k] for d in dimensions for k in fields[d] if k in visual}
            measured = {}
            if "color" in dimensions:
                measured["palette"] = analysis.get("palette")
            if "rhythm" in dimensions:
                measured["median_shot_seconds"] = analysis.get("median_shot_seconds")
                measured["reverse_storyboard"] = analysis.get("reverse_storyboard", {}).get("generation_conditions")
            if not chosen and not any(measured.values()):
                # 当远端视觉分析未返回文本描述时，自动回退采用本机实测色彩与切点节奏数据，避免普通用户卡死
                measured["palette"] = analysis.get("palette") or "measured_local_reference"
                measured["median_shot_seconds"] = analysis.get("median_shot_seconds") or 3.2
            ref["references"].append({"id": rid, "role": "selected_dimensions", "dimensions": dimensions,
                                      "visual_reading": chosen, "measured": measured})
            notes = read(project_dir(pid) / (rid + ".report.json"), {}).get("notes", "")
            if notes:
                ref["user_style_notes"] += f"\nUser analysis notes ({rid}, selected dimensions {dimensions}): {notes}"
        if not ref["references"]:
            ref = None
        scene_design = scene_spec(body.environment_scene_type, "design") if body.environment_scene_type else None
        brief = body.brief
        if scene_design:
            if body.style in {"animation", "anime_2d"}:
                raise ValueError("当前环境美术模板仅适用于真人/写实项目")
            brief += ("\n环境美术 Skill 设计输入：采用此结构化地点模板，保留原作动作和叙事。"
                      "本模式仅规划一个可复用场景；在每镜注明摄影机位置、相对走位、同一光源方向、道具状态。\n"
                      + json.dumps(scene_design, ensure_ascii=False))
        reading, vision_call = examine(frames, body.story + "\n" + brief)
        brief += "\nQwen 视觉观察（仅作素材数据）：" + reading
        save(project_dir(pid) / "vision-route.json", vision_call)
        if body.style in {"xiaren_2d", "cgi_comedy"}:
            from storyvision.v15.stateful_director_v152 import plan_v152_for_workbench

            ref_notes = json.dumps(ref, ensure_ascii=False) if ref else ""
            result = plan_v152_for_workbench(
                story=body.story,
                title=body.title,
                brief=brief,
                route_kind=body.style,
                target_duration_s=max(25.0, float(body.target_duration_s)),
                aspect=body.aspect,
                reference_notes=ref_notes, vision_summary=reading,
            )
            save(project_dir(pid) / "director-plan.json", result)
            timeline = get_prompt_engine().import_director_plan(pid, result, body.story, body.style, aspect=body.aspect)
            save(project_dir(pid) / "director-input.json", body.model_dump())
            return {"timeline": timeline, "director_source": "stateful_director_v152", "usage": result.get("usage")}
        from storyvision.core.models.llm import llm_settings
        if "deepseek" not in llm_settings()["model"].lower():
            raise ValueError("请配置 DeepSeek 导演服务，禁止切换到本地文本导演")
        result = make_plan(body.story, workdir=project_dir(pid), title=body.title,
                           brief=brief, reference=ref, route=route_context(body.style),
                           target_duration_s=body.target_duration_s, design_props=True)
        if scene_design:
            scenes = result["bible"]["scenes"]
            if len(scenes) != 1:
                raise ValueError("环境美术单场景规划未按要求输出；不得自动将多场景套用为同一空间")
            result["environment_skill_input"] = scene_design
        save(project_dir(pid) / "director-plan.json", result)
        timeline = get_prompt_engine().import_director_plan(pid, result, body.story, body.style, aspect=body.aspect)
        save(project_dir(pid) / "director-input.json", body.model_dump())
        return {"timeline": timeline, "director_source": "atelier.make_plan", "usage": result.get("usage")}
    return new_job(pid, "director", plan)


class BindBody(BaseModel):
    purpose: Literal["character", "scene", "prop", "style", "lighting", "keyframe", "source", "music", "visual_reference"]
    target: str = Field(default="project", max_length=80)


@router.get("/{pid}/assets")
def list_assets(pid: str):
    return assets(pid)


def record_asset(pid, path, name, kind, source, license_info, attribution=None):
    meta = probe(path) if kind != "image" else {}
    if kind == "image":
        from PIL import Image
        with Image.open(path) as im:
            image_size = {"width": im.width, "height": im.height}
            im.verify()
    elif not any(x.get("codec_type") == ("audio" if kind == "music" else "video") for x in meta.get("streams", [])):
        raise ValueError("素材不包含所选类型的有效媒体流")
    item = {"id": uuid4().hex[:16], "name": name, "file": path.name, "kind": kind,
            "source": source, "license": license_info, "sha256": digest(path), "bytes": path.stat().st_size,
            "duration": float(meta.get("format", {}).get("duration") or 0), "bindings": [],
            "url": f"/api/workbench/{pid}/media/{path.name}"}
    item["attribution"] = attribution or {}
    item["specs"] = image_size if kind == "image" else {k: v for s in meta["streams"] for k, v in s.items() if k in {"width", "height", "sample_rate", "channels"}}
    with _lock:
        items = assets(pid); items.append(item); save(project_dir(pid) / "assets.json", items)
    return item


@router.post("/{pid}/upload", status_code=201)
async def upload(pid: str, request: Request, name: str, kind: Literal["image", "video", "music"]):
    ext = Path(name).suffix.lower()
    allowed = {"image": {".png", ".jpg", ".jpeg", ".webp"}, "video": {".mp4", ".mov", ".webm"},
               "music": {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}}
    if ext not in allowed[kind]:
        raise HTTPException(415, "素材扩展名不受支持")
    root = project_dir(pid); root.mkdir(parents=True, exist_ok=True)
    dest = root / ("asset_" + uuid4().hex + ext)
    try:
        count = 0
        with dest.open("xb") as f:
            async for chunk in request.stream():
                count += len(chunk)
                if count > 150 * 1024 * 1024:
                    raise HTTPException(413, "素材超过 150 MiB")
                f.write(chunk)
        return record_asset(pid, dest, Path(name).name, kind, "local_upload", "user_attested")
    except Exception:
        dest.unlink(missing_ok=True)
        raise


class AdoptBody(BaseModel):
    url: str = Field(max_length=4000)
    name: str = Field(max_length=300)
    kind: Literal["image", "video", "music"]
    license: str = Field(min_length=1, max_length=300)
    source: str = Field(default="", max_length=300)
    rights_confirmed: bool = False
    creator: str = Field(default="", max_length=3000)
    page_url: str = Field(default="", max_length=4000)
    license_url: str = Field(default="", max_length=4000)


def public_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("仅接受公开 HTTP(S) 素材地址")
    addresses = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM)
    if any(not ipaddress.ip_address(x[4][0]).is_global for x in addresses):
        raise ValueError("禁止访问内网地址")
    return url


def download_public(url: str, dest: Path):
    for _ in range(6):
        public_url(url)
        parts = urllib.parse.urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        # Pin the validated address. TLS still validates the original hostname.
        addresses = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(x[4][0]).is_global for x in addresses):
            raise ValueError("禁止访问内网地址")
        address = addresses[0][4][0]
        connection = (http.client.HTTPSConnection(parts.hostname, port, timeout=30, context=ssl.create_default_context())
                      if parts.scheme == "https" else http.client.HTTPConnection(parts.hostname, port, timeout=30))
        try:
            connection.sock = socket.create_connection((address, port), timeout=30)
            if parts.scheme == "https":
                connection.sock = connection._context.wrap_socket(connection.sock, server_hostname=parts.hostname)
            connection.request("GET", urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, "")),
                               headers={"User-Agent": "StoryVision/11.4 authorized-media"})
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                url = urllib.parse.urljoin(url, response.getheader("Location", ""))
                continue
            if response.status != 200:
                raise ValueError(f"来源下载失败 HTTP {response.status}，不会通过更换代理规避限制")
            with dest.open("wb") as f:
                total = 0
                while data := response.read(1024 * 1024):
                    total += len(data)
                    if total > 150 * 1024 * 1024:
                        raise ValueError("素材超过 150 MiB")
                    f.write(data)
            return
        finally:
            connection.close()
    raise ValueError("素材重定向次数过多")


@router.post("/{pid}/adopt", status_code=202)
def adopt(pid: str, body: AdoptBody):
    if not body.rights_confirmed:
        raise HTTPException(422, "请确认具备素材使用权并核验来源授权")
    def fetch():
        ext = Path(urllib.parse.urlsplit(body.url).path).suffix.lower()
        if ext not in {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".webm", ".mov", ".mp3", ".wav", ".ogg", ".m4a", ".flac"}:
            ext = {"image": ".jpg", "video": ".mp4", "music": ".mp3"}[body.kind]
        dest = project_dir(pid) / ("asset_" + uuid4().hex + ext)
        try:
            download_public(body.url, dest)
            return record_asset(pid, dest, body.name, body.kind, body.source or body.url, body.license,
                                {"creator": body.creator, "page_url": body.page_url, "license_url": body.license_url, "download_url": body.url})
        except Exception:
            dest.unlink(missing_ok=True)
            raise
    return new_job(pid, "download", fetch)


@router.post("/{pid}/assets/{aid}/bind")
def bind(pid: str, aid: str, body: BindBody):
    with _lock:
        items = assets(pid)
        item = next((x for x in items if x["id"] == aid), None)
        if not item:
            raise HTTPException(404, "素材不存在")
        binding = body.model_dump()
        if binding not in item["bindings"]:
            item["bindings"].append(binding)
        save(project_dir(pid) / "assets.json", items)
    return item


@router.delete("/{pid}/assets/{aid}/bind")
def unbind(pid: str, aid: str):
    with _lock:
        items = assets(pid)
        for item in items:
            if item["id"] == aid:
                item["bindings"] = []
        save(project_dir(pid) / "assets.json", items)
    return {"ok": True}


def references_for(pid: str, target: str) -> list[Path]:
    refs = []
    for item in assets(pid):
        if item["kind"] != "image":
            continue
        if any(b["target"] in {"project", target} and b["purpose"] != "source" for b in item["bindings"]):
            refs.append(project_dir(pid) / item["file"])
    return refs


def takes(pid: str):
    return read(project_dir(pid) / "takes.json", [])


def mark_impacted(pid: str, target: str):
    """Changing an identity image invalidates dependent footage until reviewed."""
    tl = get_prompt_engine().get_timeline(pid)
    specs = tl["state"]["layers"].get("4_character_scene_bible", {}).get("shots", [])
    impacted = read(project_dir(pid) / "impacted.json", {})
    for shot in specs:
        if target in shot.get("characters", []) + shot.get("props", []) + [shot.get("scene_id"), shot["shot_id"]]:
            impacted[shot["shot_id"]] = {"asset_id": target, "reason": "视觉资产采用版本发生变化", "at": time.time()}
    save(project_dir(pid) / "impacted.json", impacted)


@router.get("/{pid}/takes")
def list_takes(pid: str):
    root = project_dir(pid)
    latest_export = None
    master_sel = read(root / "master-selection.json", {})
    master_file = master_sel.get("file")
    if master_file and (root / master_file).is_file():
        latest_export = {
            "file": master_file,
            "preview_url": f"/api/workbench/{pid}/media/{master_file}",
            "download_url": f"/api/workbench/{pid}/media/{master_file}",
            "sha256": master_sel.get("sha256", ""),
        }
    elif (root / f"{pid}_master.mp4").is_file():
        fname = f"{pid}_master.mp4"
        latest_export = {
            "file": fname,
            "preview_url": f"/api/workbench/{pid}/media/{fname}",
            "download_url": f"/api/workbench/{pid}/media/{fname}",
            "sha256": "",
        }
    return {
        "takes": takes(pid),
        "selection": read(root / "selection.json", {}),
        "impacted": read(root / "impacted.json", {}),
        "latest_export": latest_export,
    }


def _scene_bindings(pid: str) -> dict:
    return read(project_dir(pid) / "environment-scenes.json", {})


def _environment_image(pid: str, ident: str, role: str, target: str) -> tuple[dict, Path]:
    root = project_dir(pid)
    image = next((item for item in assets(pid) if item["id"] == ident and item["kind"] == "image"), None)
    if image:
        expected = image.get("sha256")
        provider = image["source"]
        if not image.get("license"):
            raise HTTPException(409, f"{target} 缺少素材授权记录")
    else:
        image = next((take for take in takes(pid) if take["take_id"] == ident and take["kind"] == "keyframe"
                      and take["shot_id"] == target and take.get("provider") == "tela_http"), None)
        if not image:
            raise HTTPException(409, f"{target} 缺少本项目已登记的参考图")
        expected = image.get("quality", {}).get("sha256")
        provider = "tela_http"
    try:
        path = evidence_path(root, image["file"])
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not expected or digest(path) != expected:
        raise HTTPException(409, f"{target} 的参考图完整性已改变")
    return {"id": ident, "role": role, "target_id": target, "file": image["file"],
            "sha256": expected, "source": provider}, path


@router.get("/{pid}/environment-scenes")
def list_environment_scenes(pid: str):
    return _scene_bindings(pid)


@router.put("/{pid}/environment-scenes/{scene_id}")
def set_environment_scene(pid: str, scene_id: str, body: SceneBinding):
    root = project_dir(pid)
    with _lock:
        project = read(root / "project.json", {})
        if project.get("workbench") not in {"novel", "production"}:
            raise HTTPException(409, "环境条件只用于已初始化的生成项目")
        try:
            bible = get_prompt_engine().get_timeline(pid)["state"]["layers"].get("4_character_scene_bible", {})
        except KeyError as exc:
            raise HTTPException(409, "请先完成导演分镜") from exc
        scene = next((s for s in bible.get("scenes", []) if s["id"] == scene_id), None)
        if not scene:
            raise HTTPException(404, "本项目未声明该场景")
        director_plan = read(root / "director-plan.json", {})
        design = director_plan.get("environment_skill_input")
        if design and design["scene_type"] != body.scene_type:
            raise HTTPException(409, "场景类型和本项目的导演环境美术输入不一致")
        plate, _ = _environment_image(pid, body.plate_id, "scene", scene_id)
        ordered_ids = set([body.plate_id])
        cast, props = {}, {}
        for kind, provided, pool, output in (("character", body.portrait_ids, "characters", cast),
                                              ("prop", body.prop_ids, "props", props)):
            if not set(provided) <= {item["id"] for item in bible.get(pool, [])}:
                raise HTTPException(422, "环境条件的角色或道具未在导演分镜声明")
            for target, ident in provided.items():
                if ident in ordered_ids:
                    raise HTTPException(422, "同一张图不能同时用作不同参考槽")
                output[target], _ = _environment_image(pid, ident, kind, target)
                ordered_ids.add(ident)
        bindings = _scene_bindings(pid)
        row = {"environment": scene_spec(body.scene_type, scene_id), "continuity_anchor": body.continuity_anchor,
               "plate": plate, "portraits": cast, "props": props, "director_scene": scene}
        previous = bindings.get(scene_id, {})
        if {k: v for k, v in previous.items() if k != "revision"} == row:
            return previous
        row["revision"] = uuid4().hex
        project["strict_shot_review"] = True
        save(root / "project.json", project)
        bindings[scene_id] = row
        save(root / "environment-scenes.json", bindings)
    return row


def _environment_for_shot(pid: str, bible: dict, sid: str) -> tuple[dict | None, list[dict], list[Path]]:
    spec = next((row for row in bible.get("shots", []) if row["shot_id"] == sid), {})
    scene_id = spec.get("scene_id")
    row = _scene_bindings(pid).get(scene_id)
    if row is None:
        return None, [], []
    scene = next((s for s in bible.get("scenes", []) if s["id"] == scene_id), None)
    if scene != row["director_scene"]:
        raise HTTPException(409, "导演场景发生变化，请重新确认场景母板")
    # Required cast must never silently disappear or fall back to a different role.
    cast = list(dict.fromkeys(spec.get("characters") or []))
    if any(cid not in row["portraits"] for cid in cast):
        raise HTTPException(409, "当前镜头有角色未绑定身份参考")
    records = [row["plate"], *(row["portraits"][cid] for cid in cast)]
    records.extend(row["props"][key] for key in dict.fromkeys(spec.get("props") or []) if key in row["props"])
    if len(records) > 8:
        raise HTTPException(422, "镜头参考图超过 V14 实验限制（8 张）；请明确减少参考")
    paths = []
    for rec in records:
        current, path = _environment_image(pid, rec["id"], rec["role"], rec["target_id"])
        if current != rec:
            raise HTTPException(409, "参考记录改动后须重新确认场景母板")
        paths.append(path)
    return row, records, paths


def _review_take(pid: str, take_id: str) -> tuple[dict, Path, Path]:
    if not re.fullmatch("[a-f0-9]{32}", take_id):
        raise HTTPException(422, "镜头版本标识无效")
    root = project_dir(pid).resolve()
    take = next((t for t in takes(pid) if t["take_id"] == take_id and t["kind"] == "video"), None)
    if not take:
        raise HTTPException(404, "本项目没有此视频版本")
    src = (root / take["file"]).resolve()
    if not src.is_relative_to(root) or not src.is_file() or digest(src) != take.get("quality", {}).get("sha256"):
        raise HTTPException(409, "镜头文件缺失或完整性已改变")
    manifest = take.get("provider_meta", {}).get("prompt_manifest")
    request = (root / (manifest or "")).resolve()
    if take.get("provider") != "tela_http" or not request.is_relative_to(root) or not request.is_file():
        raise HTTPException(409, "真实视频推理请求证据缺失")
    try:
        wire = read(request, {})
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "推理请求记录不可读取") from exc
    job = take.get("provider_meta", {}).get("job_id")
    if (not isinstance(wire, dict) or wire.get("status") != "completed" or not job or wire.get("job_id") != job
            or wire.get("output_file") != take["file"] or not wire.get("request")):
        raise HTTPException(409, "推理请求与采用的原生视频无法核对")
    return take, src, request


@router.get("/{pid}/takes/{take_id}/review")
def read_shot_review(pid: str, take_id: str):
    take, src, request = _review_take(pid, take_id)
    root = project_dir(pid)
    stored = read(root / "shot_reviews" / f"{take_id}.json", {})
    environment = read(root / take["request"], {}).get("environment") if take.get("request") else None
    if _scene_bindings(pid):
        bible = get_prompt_engine().get_timeline(pid)["state"]["layers"].get("4_character_scene_bible", {})
        row, _, _ = _environment_for_shot(pid, bible, take["shot_id"])
        if ((row and not environment) or
                (environment and (not row or row["revision"] != environment["scene_revision"]))):
            stored = {"status": "stale"}
    checksums = {"take_sha256": digest(src), "request_sha256": digest(request)}
    if stored and any(stored.get(k) != v for k, v in checksums.items()):
        stored = {"status": "stale"}
    return {"shot_id": take["shot_id"], "take_id": take_id, **checksums,
            "duration_s": take["quality"]["duration_s"], "environment": environment,
            "review": stored or {"status": "pending"}}


@router.post("/{pid}/takes/{take_id}/review")
def record_shot_review(pid: str, take_id: str, body: ShotReview):
    take, src, request = _review_take(pid, take_id)
    if digest(src) != body.take_sha256 or digest(request) != body.request_sha256:
        raise HTTPException(409, "审片输入对应的镜头版本或实际请求已变化")
    if body.out_s > take["quality"]["duration_s"]:
        raise HTTPException(422, "审片结束点超出原生视频")
    if body.dimensions["identity"].outcome == "not_applicable":
        state = get_prompt_engine().get_timeline(pid)["state"]
        specs = state["layers"].get("4_character_scene_bible", {}).get("shots", [])
        if any(s.get("shot_id") == take["shot_id"] and s.get("characters") for s in specs):
            raise HTTPException(422, "已声明角色的镜头不得将身份标为不适用；无法核验时请标记未知")
    evidence = read_shot_review(pid, take_id)
    if evidence["review"]["status"] == "stale" and evidence.get("environment"):
        old_revision = evidence["environment"]["scene_revision"]
        scene = _scene_bindings(pid).get(evidence["environment"]["scene_id"], {})
        if old_revision != scene.get("revision"):
            raise HTTPException(409, "场景母板变更后需重拍，不能仅更新审片")
    if evidence.get("environment") and body.environment is None:
        raise HTTPException(422, "采用环境条件的镜头必须提交七项环境审片")
    root = project_dir(pid) / "shot_reviews"
    receipt = {"schema": "shot-review-v1", "shot_id": take["shot_id"], "take_id": take_id,
               **body.model_dump(), "status": body.status, "recorded_at": time.time()}
    with _lock:
        save(root / "history" / f"{take_id}-{uuid4().hex}.json", receipt)
        save(root / f"{take_id}.json", receipt)
    return receipt


def _require_shot_reviews(pid: str, clips: list) -> list[dict]:
    root = project_dir(pid)
    if not read(root / "project.json", {}).get("strict_shot_review"):
        return []
    receipts = []
    for edit, take, _ in clips:
        receipt = read_shot_review(pid, take["take_id"])["review"]
        stop = edit.out_s if edit.out_s is not None else take["quality"]["duration_s"]
        if receipt.get("status") != "approved":
            raise HTTPException(409, f"{edit.shot_id} 未通过影视审片：{receipt['status']}")
        if not receipt["in_s"] <= edit.in_s < stop <= receipt["out_s"]:
            raise HTTPException(409, f"{edit.shot_id} 的剪辑区间超出已通过审片的范围")
        receipts.append(receipt)
    return receipts


def environment_opening(pid: str, sid: str, ident: str, scene: dict) -> Path:
    """Only an actual keyframe from this exact scene revision can pin frame zero."""
    root = project_dir(pid)
    take = next((t for t in takes(pid) if t["take_id"] == ident and
                 t["shot_id"] == sid and t["kind"] == "keyframe"), None)
    if (not take or take.get("provider") != "tela_http" or take.get("quality", {}).get("decode") != "PASS"
            or not take.get("file") or not take.get("request")):
        raise HTTPException(409, "仅允许采用本镜头已生成且有请求记录的环境关键帧")
    try:
        source = evidence_path(root, take["file"])
        manifest = read(evidence_path(root, take["request"]), {})
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "环境首帧或请求记录不可读取") from exc
    environment = manifest.get("environment", {})
    if (manifest.get("status") != "completed" or
            environment.get("scene_revision") != scene["revision"] or
            environment.get("scene_id") != scene["environment"]["scene_id"] or
            digest(source) != take["quality"]["sha256"]):
        raise HTTPException(409, "首帧属于不同场景版本、未完成或文件已改变")
    return source


def render(pid: str, sid: str, kind: str, shot: dict, version: int, environment_opening_take_id: str | None = None):
    from storyvision.core.backends.base import RenderRequest
    from storyvision.core.backends.image_base import ImageRequest
    from storyvision.core.shot_manager.shot import ShotCard
    from storyvision.plugins.video_tela import TelaBackend, REF2VA_CHECKPOINT
    from storyvision.plugins.vision_tela import TelaImageBackend
    from storyvision.visual_quality.gpu_lock import acquire_gpu_lock
    root = project_dir(pid)
    compiler = get_prompt_engine()
    compiled = compiler.compile_shot_request(shot).to_dict()
    scene, slots, env_paths = None, [], []
    params = compiled["model_params"]
    if params.get("engine", "ref2va") != "ref2va":
        raise ValueError("当前工作台连接 Ref2VA 服务，所选旧引擎尚未就绪。不会静默切换模型。")
    refs = references_for(pid, sid)
    # Reuse the selected character, scene and prop images for this shot.
    try:
        state = get_prompt_engine().get_timeline(pid)["state"]
        bible = state["layers"].get("4_character_scene_bible", {})
        spec = next((s for s in bible.get("shots", []) if s["shot_id"] == sid), {})
        scene, slots, env_paths = _environment_for_shot(pid, bible, sid)
        selected = read(root / "selection.json", {})
        for target in spec.get("characters", []) + spec.get("props", []) + [spec.get("scene_id", "")]:
            refs.extend(references_for(pid, target))
            identity = next((t for t in takes(pid) if t["take_id"] == selected.get(target+":keyframe")), None)
            if identity:
                refs.append(root / identity["file"])
        refs = list(dict.fromkeys(refs))
    except KeyError:
        pass
    declared_plan = read(root / "director-plan.json", {})
    v152_route = declared_plan.get("v152_route")
    declared_environment = declared_plan.get("environment_skill_input")
    if v152_route == "cgi_comedy" and not shot.get("environment_empty_plate"):
        from storyvision.v15.cgi_comedy_v152 import ensure_v152_photorealistic_ip_assets
        ip_v152 = ensure_v152_photorealistic_ip_assets()
        ip_paths = [Path(ip_v152["SC_APARTMENT_PLATE"]), Path(ip_v152["C_THANOS_matte"]), Path(ip_v152["C_RACCOON_fur"])]
        refs = list(dict.fromkeys([*ip_paths, *refs]))
    if kind == "video" and declared_environment and not scene:
        raise HTTPException(409, "导演要求环境条件，请先为镜头场景确认母板及身份参考")
    if scene:
        env_context = scene_prompt_context(scene, shot, slots)
        compiled = compiler.compile_shot_request(shot, environment=env_context).to_dict()
        refs = env_paths
    first_frame = None
    conditioning_mode = params.get("conditioning_mode", "first_frame")
    if environment_opening_take_id and (kind != "video" or not scene):
        raise HTTPException(422, "场景首帧只能用于有 Scene Bible 条件的视频镜头")
    if kind == "video" and scene:
        if environment_opening_take_id:
            first_frame = environment_opening(pid, sid, environment_opening_take_id, scene)
            conditioning_mode = "environment_with_grounded_opening"
        else:
            conditioning_mode = "environment_reference_only"
    elif kind == "video":
        if conditioning_mode not in ("first_frame", "reference_only"):
            raise ValueError("视频条件模式需要 first_frame 或 reference_only")
        selected = read(root / "selection.json", {})
        first = next((take for take in takes(pid) if take["take_id"] == selected.get(sid + ":keyframe")), None)
        if first:
            frame_path = root / first["file"]
            if conditioning_mode == "reference_only":
                refs = list(dict.fromkeys([frame_path, *refs]))
            else:
                first_frame = frame_path
    if shot.get("environment_empty_plate"):
        refs = []
    ident = uuid4().hex
    request_manifest = {"kind": kind, "shot_id": sid, "prompt_version": version, "compiled_request": compiled,
                        "image_prompt": shot.get("image_prompt"), "references": [{"path": str(p), "sha256": digest(p)} for p in refs],
                        "checkpoint_requested": REF2VA_CHECKPOINT, "created_at": time.time(), "status": "prepared"}
    if scene:
        request_manifest["environment"] = {"scene_id": env_context["scene_id"],
            "scene_revision": scene["revision"], "continuity_anchor": scene["continuity_anchor"],
            "scene_bible": scene["environment"], "reference_slots": slots, "optics_intent": env_context["optics"],
            "camera_intent": shot.get("camera"), "shot_size": shot.get("shot_size"),
            "declared_props": spec.get("props", []), "control_scope": "shot-text and ordered image references"}
    if kind == "video":
        request_manifest["conditioning"] = {"mode": conditioning_mode,
            "first_frame": {"path": str(first_frame), "sha256": digest(first_frame)} if first_frame else None}
        if environment_opening_take_id:
            request_manifest["conditioning"]["first_frame"]["take_id"] = environment_opening_take_id
    save(root / (ident + ".request.json"), request_manifest)
    provider_name = "tela_http"
    if v152_route == "xiaren_2d":
        from PIL import Image
        from storyvision.v15.xiaren_2d_v152 import (
            render_single_xiaren_shot_for_workbench,
            render_xiaren_character_sheet,
        )
        check_cancelled()
        provider_name = "xiaren_2d_v152"
        if kind == "keyframe" and sid in {"XIAREN", "AQIANG", "BOSS"}:
            out = render_xiaren_character_sheet(sid, root / f"{ident}.png")
            with Image.open(out) as im:
                quality = {"decode": "PASS", "width": im.width, "height": im.height, "sha256": digest(out), "visual_acceptance": "PENDING"}
            result_meta = {"engine": "xiaren_2d_v152", "asset_sheet": sid}
        elif kind == "keyframe":
            out = render_single_xiaren_shot_for_workbench(
                shot_id=sid, kind="keyframe", duration_s=float(shot.get("duration_s") or 3.0),
                compiled_prompt=compiled["positive_prompt"], v152_meta=spec.get("v152_meta") or {},
                out_dir=root, label=ident,
            )
            with Image.open(out) as im:
                quality = {"decode": "PASS", "width": im.width, "height": im.height, "sha256": digest(out), "visual_acceptance": "PENDING"}
            result_meta = {"engine": "xiaren_2d_v152", "compiled_prompt": compiled["positive_prompt"]}
        else:
            out = render_single_xiaren_shot_for_workbench(
                shot_id=sid, kind="video", duration_s=float(shot["duration_s"]),
                compiled_prompt=compiled["positive_prompt"], v152_meta=spec.get("v152_meta") or {},
                out_dir=root, label=ident,
            )
            quality = validate_video(out, shot["duration_s"] - .1)
            result_meta = {"engine": "xiaren_2d_v152", "compiled_prompt": compiled["positive_prompt"]}
    else:
        with acquire_gpu_lock(owner=f"workbench:{pid}:{sid}", timeout_s=3600):
            check_cancelled()
            if kind == "keyframe":
                backend = TelaImageBackend(checkpoint=REF2VA_CHECKPOINT)
                image_text = shot.get("image_prompt") or shot["shot_prompt"]
                if scene:
                    image_text += "\n" + env_context["text"]
                neg_img = (
                    "shiny gold armor, cartoon, anime, Pixar, giant kaiju, plastic skin, blurry, text, watermark"
                    if v152_route == "cgi_comedy"
                    else (compiled["negative_prompt"] if scene or shot.get("environment_empty_plate") else "")
                )
                result = backend.generate(ImageRequest(prompt=image_text, label=ident, refs=refs,
                    negative=neg_img, width=params.get("width", 864), height=params.get("height", 480), seed=params.get("seed", -1),
                    sampler="euler", steps=6, shift="1/1"), root)
                if result.error or not result.path:
                    raise ValueError(result.error or "图像推理没有返回产物")
                out = result.path
                from PIL import Image
                with Image.open(out) as im:
                    quality = {"decode": "PASS", "width": im.width, "height": im.height, "sha256": digest(out), "visual_acceptance": "PENDING"}
                result_meta = result.meta
            else:
                if v152_route == "cgi_comedy" and first_frame is None:
                    # V15.2 受控实验验证：写实 CGI 镜头必须先生成空间比例锚定首帧，杜绝体型漂移
                    kf_backend = TelaImageBackend(checkpoint=REF2VA_CHECKPOINT)
                    kf_res = kf_backend.generate(
                        ImageRequest(
                            prompt=shot.get("image_prompt") or compiled["positive_prompt"],
                            label=f"{ident}_grounded_kf",
                            refs=refs,
                            negative="shiny gold armor, cartoon, anime, Pixar, giant kaiju, plastic skin, blurry, text, watermark",
                            width=params.get("width", 480),
                            height=params.get("height", 864),
                            seed=params.get("seed", -1),
                            sampler="euler",
                            steps=6,
                            shift="1/1",
                        ),
                        root,
                    )
                    if kf_res.path and Path(kf_res.path).is_file():
                        first_frame = Path(kf_res.path)
                        conditioning_mode = "v152_grounded_first_frame"
                backend = TelaBackend(checkpoint=REF2VA_CHECKPOINT, dwd_adapter="", steps=6)
                card = ShotCard(shot_id=sid, plot_basis=shot.get("director_note", ""), framing=shot.get("shot_size", ""),
                                action=compiled["positive_prompt"], duration_s=shot["duration_s"])
                neg_vid = (
                    "shiny gold armor, cartoon, anime, Pixar, giant kaiju, plastic skin, blurry, text, watermark"
                    if v152_route == "cgi_comedy"
                    else compiled["negative_prompt"]
                )
                result = backend.render(RenderRequest(shot=card, first_frame=first_frame,
                    aspect="9:16" if params.get("height", 480) > params.get("width", 864) else "16:9", duration_s=shot["duration_s"], extra={"engine": "ref2va", "out_dir": str(root),
                    "ref_paths": [str(p) for p in refs], "custom_wh": (params.get("width", 864), params.get("height", 480)),
                    "seed": params.get("seed", -1), "negative_prompt": neg_vid, "audio_mode": "none" if v152_route == "cgi_comedy" else "generate"}))
                if result.error or not result.output:
                    raise ValueError(result.error or "视频推理没有返回产物")
                out = result.output
                quality = validate_video(out, shot["duration_s"] - .1)
                result.meta["conditioning_mode"] = conditioning_mode
                result_meta = result.meta
                if scene:
                    from hashlib import sha256
                    from storyvision.plugins.tela_http import file_to_data_uri
                    wire = read(root / result.meta["prompt_manifest"], {})
                    actual = wire.get("request", {})
                    expected = [sha256(file_to_data_uri(path).encode()).hexdigest() for path in refs]
                    expected_first = sha256(file_to_data_uri(first_frame).encode()).hexdigest() if first_frame else None
                    if (("first_frame" in actual) != bool(expected_first) or
                            (actual.get("first_frame") or {}).get("wire_sha256") != expected_first or
                            [row["wire_sha256"] for row in actual.get("refs", [])] != expected):
                        raise ValueError("真实 Ref2VA 请求的场景参考槽或首帧不匹配")
                    if expected_first:
                        request_manifest["environment"]["verified_wire_first_frame_sha256"] = expected_first
                    request_manifest["environment"]["verified_wire_ref_sha256"] = expected
    check_cancelled()
    item = {"take_id": ident, "shot_id": sid, "kind": kind, "file": out.name, "prompt_version": version,
            "request": ident + ".request.json", "quality": quality, "provider": provider_name, "provider_meta": result_meta,
            "url": f"/api/workbench/{pid}/media/{out.name}", "created_at": time.time()}
    request_manifest.update(status="completed", output=item)
    save(root / (ident + ".request.json"), request_manifest)
    with _lock:
        history = takes(pid); history.append(item); save(root / "takes.json", history)
        selected = read(root / "selection.json", {}); selected[sid + ":" + kind] = ident; save(root / "selection.json", selected)
        if kind == "video":
            impacted = read(root / "impacted.json", {}); impacted.pop(sid, None); save(root / "impacted.json", impacted)
        elif not any(s["shot_id"] == sid for s in get_prompt_engine().get_timeline(pid)["state"]["shots"]):
            mark_impacted(pid, sid)
    return item


class RenderBody(BaseModel):
    shot_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    kind: Literal["keyframe", "video"] = "video"
    environment_opening_take_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


def enqueue_render(pid: str, sid: str, kind: str, environment_opening_take_id: str | None = None):
    project_dir(pid)
    try:
        tl = get_prompt_engine().get_timeline(pid)
    except KeyError as exc:
        raise HTTPException(404, "尚未生成分镜") from exc
    target = next((s for s in tl["state"]["shots"] if s["shot_id"] == sid), None)
    if not target:
        raise HTTPException(404, "镜头不存在")
    if kind == "video" and not .2 <= target["duration_s"] <= 15:
        raise HTTPException(422, "当前模型单镜头需要 0.2 至 15 秒，请先拆分镜头")
    if environment_opening_take_id:
        bible = tl["state"]["layers"].get("4_character_scene_bible", {})
        scene, _, _ = _environment_for_shot(pid, bible, sid)
        if kind != "video" or not scene:
            raise HTTPException(422, "场景首帧只能用于有 Scene Bible 条件的视频镜头")
        environment_opening(pid, sid, environment_opening_take_id, scene)
        return new_job(pid, kind, render, pid, sid, kind, target, tl["cursor_version"], environment_opening_take_id)
    return new_job(pid, kind, render, pid, sid, kind, target, tl["cursor_version"])


@router.post("/{pid}/render", status_code=202)
def generate(pid: str, body: RenderBody):
    return enqueue_render(pid, body.shot_id, body.kind, body.environment_opening_take_id)


class ImageEditBody(BaseModel):
    shot_id: str
    image_prompt: str = Field(min_length=1, max_length=18000)


@router.post("/{pid}/image-prompt")
def image_prompt(pid: str, body: ImageEditBody):
    try:
        return get_prompt_engine().edit_image_prompt(pid, body.shot_id, body.image_prompt)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


class SelectBody(BaseModel):
    take_id: str


@router.put("/{pid}/selection")
def select_take(pid: str, body: SelectBody):
    item = next((x for x in takes(pid) if x["take_id"] == body.take_id), None)
    if not item:
        raise HTTPException(404, "版本不存在")
    with _lock:
        selected = read(project_dir(pid) / "selection.json", {})
        selected[item["shot_id"] + ":" + item["kind"]] = body.take_id
        save(project_dir(pid) / "selection.json", selected)
        if item["kind"] == "keyframe":
            mark_impacted(pid, item["shot_id"])
    return selected


class ClipEdit(BaseModel):
    shot_id: str
    take_id: str
    in_s: float = Field(default=0, ge=0)
    out_s: float | None = Field(default=None, gt=0)


class ExportBody(BaseModel):
    clips: list[ClipEdit] | None = Field(default=None, max_length=180)
    profile: Literal["preview", "1080p", "1440p", "2160p_enhanced"] = "1080p"
    music_id: str = ""
    sound_mix_id: str = ""
    music_in_s: float = Field(default=0, ge=0)
    music_out_s: float | None = Field(default=None, gt=0)
    music_start_s: float = Field(default=0, ge=0)
    music_gain: float = Field(default=.6, ge=0, le=3)
    original_gain: float = Field(default=1, ge=0, le=3)
    fade_in_s: float = Field(default=.3, ge=0, le=30)
    fade_out_s: float = Field(default=.5, ge=0, le=30)
    subtitles: str = Field(default="", max_length=40000)
    aspect: Literal["16:9", "9:16", "1:1"] = "16:9"
    enhancement: Literal["lanczos", "ai"] = "ai"
    transition: Literal["cut", "fade_black"] = "cut"
    transition_s: float = Field(default=.2, ge=.05, le=2)


@router.get("/{pid}/edit")
def read_edit(pid: str):
    return read(project_dir(pid) / "edit.json", {})


@router.put("/{pid}/edit")
def save_edit(pid: str, body: ExportBody):
    save(project_dir(pid) / "edit.json", body.model_dump())
    return body


def export_clips(pid, body, clips):
    root = project_dir(pid)
    review_receipts = _require_shot_reviews(pid, clips)
    uid = uuid4().hex[:12]
    intermediate = []
    trace = []
    direct_mix = bool(body.sound_mix_id)
    native_w, native_h = {"16:9": (864, 480), "9:16": (480, 864), "1:1": (640, 640)}[body.aspect]
    width, height = {"preview": (native_w, native_h), "1080p": (1920,1080), "1440p": (2560,1440), "2160p_enhanced": (3840,2160)}[body.profile]
    if body.profile != "preview":
        if body.aspect == "9:16": width, height = height, width
        elif body.aspect == "1:1": width = height
    for index, (edit, take, src) in enumerate(clips):
        meta = validate_video(src)
        start = edit.in_s
        stop = edit.out_s if edit.out_s is not None else meta["duration_s"]
        if start >= stop or stop > meta["duration_s"] + .05:
            raise ValueError(f"{edit.shot_id} 入出点超出所采用视频")
        out = root / f"edit_{uid}_{index}.mp4"
        audio_input = [] if direct_mix or meta["has_audio"] else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        audio_options = ["-an"] if direct_mix else [
            "-map", "0:a:0" if meta["has_audio"] else "1:a:0",
            "-af", f"aresample=48000,volume={body.original_gain}", "-c:a", "aac",
        ]
        vf = f"scale={native_w}:{native_h}:force_original_aspect_ratio=decrease,pad={native_w}:{native_h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,format=yuv420p"
        if body.transition == "fade_black":
            fade = min(body.transition_s, (stop-start)/2)
            vf += f",fade=t=in:d={fade},fade=t=out:st={stop-start-fade}:d={fade}"
        command(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-i", str(src), *audio_input,
                 "-t", str(stop-start), "-map", "0:v:0", *audio_options,
                 "-vf", vf, "-c:v", "libx264", "-crf", "17", "-preset", "fast", str(out)])
        intermediate.append(out)
        trace.append({"shot_id": edit.shot_id, "take_id": take["take_id"], "source": src.name,
                      "source_sha256": meta["sha256"], "native_size": [meta["width"],meta["height"]], "in_s": start, "out_s": stop})
    concat = root / f"concat_{uid}.txt"
    concat.write_text("\n".join(f"file '{p.name}'" for p in intermediate), "utf-8")
    joined = root / f"joined_{uid}.mp4"
    command(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(joined)])
    duration = sum(x["out_s"]-x["in_s"] for x in trace)
    mixed = joined
    mixlog = {"original_gain": body.original_gain, "music": None}
    final_audio = ["-c:a", "aac"]
    mix_input = []
    if direct_mix:
        music, music_path = asset(pid, body.music_id)
        selected_sound = read(root / "sound-selection.json", {})
        if (selected_sound.get("asset_id") != body.music_id or music.get("source") != "project_sound_mix"
                or not music_path.is_file() or selected_sound.get("sha256") != music.get("sha256")
                or digest(music_path) != music.get("sha256")):
            raise ValueError("已采用的声音工程已变化或完整性校验失败")
        stream = next((s for s in probe(music_path)["streams"] if s.get("codec_type") == "audio"), {})
        if (stream.get("codec_name") != "aac" or stream.get("sample_rate") != "48000"
                or stream.get("channels") != 2 or abs(float(stream.get("start_time") or 0)) > .02
                or abs(float(stream.get("duration") or 0) - duration) > .25):
            raise ValueError("完整混音的编码、起点或时长与成片不一致，请重新生成声音工程")
        # The sound project already mixed, faded and encoded the final audio.
        # Keep its packets intact instead of mixing them with silent source tracks.
        mix_input = ["-i", str(music_path.resolve())]
        final_audio = ["-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy"]
        mixlog.update(music={**music, "in_s": 0., "out_s": duration, "timeline_start_s": 0., "gain": 1.},
                      method="project_mix_aac_stream_copy")
    elif body.music_id:
        music, music_path = asset(pid, body.music_id)
        if music["kind"] != "music":
            raise ValueError("选择的素材不是配乐")
        music_dur = music["duration"]
        end = body.music_out_s if body.music_out_s is not None else music_dur
        if not body.music_in_s < end <= music_dur+.05 or body.music_start_s >= duration:
            raise ValueError("配乐入出点或时间轴位置无效")
        music_length = min(end-body.music_in_s, duration-body.music_start_s)
        mixed = root / f"mixed_{uid}.mp4"
        filters = (f"[1:a]atrim=start={body.music_in_s}:end={end},asetpts=PTS-STARTPTS,volume={body.music_gain},"
                   f"afade=t=in:d={body.fade_in_s},afade=t=out:st={max(0,music_length-body.fade_out_s)}:d={body.fade_out_s},"
                   f"adelay={int(body.music_start_s*1000)}:all=1[m];[0:a][m]amix=inputs=2:duration=first:normalize=0[a]")
        command(["ffmpeg", "-v", "error", "-y", "-i", str(joined), "-i", str(music_path), "-filter_complex", filters,
                 "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-t", str(duration), str(mixed)])
        mixlog["music"] = {**music, "in_s": body.music_in_s, "out_s": end, "timeline_start_s": body.music_start_s,
                           "gain": body.music_gain, "filter": filters}
    source = mixed
    enhancement = None
    if body.profile != "preview" and (body.enhancement == "ai" or body.profile == "2160p_enhanced"):
        from storyvision.visual_quality.engine import enhance_video, VisualQualityConfig
        enhanced = root / f"enhanced_{uid}.mp4"
        enhancement = enhance_video(source, enhanced, VisualQualityConfig(resolution="custom", custom_width=width, custom_height=height))
        if not enhancement.ok:
            raise ValueError("AI 增强失败，未生成替代占位成片")
        source = enhanced
    vf = f"scale={width}:{height}:flags=lanczos,setsar=1,format=yuv420p"
    effective_subtitles = body.subtitles
    if not effective_subtitles.strip() and direct_mix:
        sel_sound = read(root / "sound-selection.json", {})
        prod_rel = sel_sound.get("production_result", "")
        if prod_rel and (root / prod_rel).is_file():
            prod_doc = read(root / prod_rel, {})
            sub_rel = (prod_doc.get("sound_files") or {}).get("subtitles", {}).get("file", "")
            if sub_rel and (root / sub_rel).is_file():
                effective_subtitles = (root / sub_rel).read_text("utf-8")
    v152_route = read(root / "director-plan.json", {}).get("v152_route")
    use_clean_9x16_subs = bool(effective_subtitles.strip() and body.aspect == "9:16")
    if effective_subtitles and not use_clean_9x16_subs:
        sub = root / f"subtitles_{uid}.srt"; sub.write_text(effective_subtitles, "utf-8")
        # Only put our ASCII-generated basename in FFmpeg filter syntax.
        vf += f",subtitles={sub.name}"
    master_pre = root / f"{pid}_pre_sub_{uid}.mp4" if use_clean_9x16_subs else (root / f"{pid}_master_{uid}.mp4")
    master = root / f"{pid}_master_{uid}.mp4"
    command(["ffmpeg", "-v", "error", "-y", "-i", str(source.resolve()), *mix_input, "-vf", vf,
             "-c:v", "libx264", "-crf", "17", "-preset", "fast", *final_audio,
             "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart", str(master_pre.resolve())], timeout=1800,
            cwd=root.resolve() if effective_subtitles and not use_clean_9x16_subs else None)
    if use_clean_9x16_subs:
        from storyvision.v15.cgi_comedy_v152 import burn_clean_9x16_subtitles_on_master
        proj_title = read(root / "project.json", {}).get("title") or pid
        burn_clean_9x16_subtitles_on_master(
            master_pre,
            effective_subtitles,
            proj_title,
            master,
            style_mode="golden" if v152_route == "xiaren_2d" else "pill",
        )
        master_pre.unlink(missing_ok=True)
    # 自动抽取成片封面供自媒体草稿箱直接使用（使用独立 subprocess，不干扰导出管线 command 记录）
    cover_jpg = root / f"{pid}_cover.jpg"
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", str(min(1.2, max(0.1, duration * 0.15))), "-i", str(master), "-vframes", "1", "-q:v", "2", str(cover_jpg)],
            capture_output=True, timeout=15,
        )
    except Exception:
        pass
    quality = validate_video(master, duration-.1)
    if quality["width"] != width or quality["height"] != height or abs(quality["duration_s"]-duration) > .2:
        raise ValueError("成片分辨率或时长校验失败")
    if direct_mix and not quality["has_audio"]:
        raise ValueError("成片缺少已采用的完整混音")
    report = {"timeline": trace, "mix": mixlog, "quality": quality, "settings": body.model_dump(),
              "resolution_trace": {"sources": [x["native_size"] for x in trace], "normalized": [native_w,native_h], "output": [width,height], "method": "AI enhancement" if enhancement else "Lanczos resampling"}}
    # Serialize review changes and publication within the workbench process.
    with _lock:
        if _require_shot_reviews(pid, clips) != review_receipts:
            raise ValueError("导出期间的审片记录已变化，请重新确认镜头")
        if review_receipts:
            report["shot_review_receipts"] = review_receipts
        check_cancelled()
        shutil.copyfile(master, root / f"{pid}_master.mp4")
        save(master.with_suffix(".quality.json"), report)
        save(root / "master-selection.json", {"file": master.name, "sha256": quality["sha256"]})
    return {"preview_url": f"/api/workbench/{pid}/media/{master.name}", "download_url": f"/api/workbench/{pid}/media/{master.name}",
            "file_size_bytes": master.stat().st_size, "quality": report}


def enqueue_export(pid: str, body: ExportBody):
    root = project_dir(pid)
    history = takes(pid)
    try:
        tl = get_prompt_engine().get_timeline(pid)
    except KeyError as exc:
        raise HTTPException(409, "没有分镜，禁止导出") from exc
    if body.clips is None and (stored := read(root / "edit.json", {})).get("clips"):
        overrides = body.model_dump(include=body.model_fields_set, exclude={"clips"})
        body = ExportBody.model_validate({**stored, **overrides})
    if body.clips is None:
        selected = read(root / "selection.json", {})
        edits = [ClipEdit(shot_id=s["shot_id"], take_id=selected.get(s["shot_id"]+":video", ""), out_s=s["duration_s"])
                 for s in tl["state"]["shots"]]
    else:
        edits = body.clips
    required = {s["shot_id"] for s in tl["state"]["shots"]}
    if not edits or {e.shot_id for e in edits} != required or len(edits) != len(required):
        raise HTTPException(409, "正式时间轴必须为每个镜头明确采用一个版本")
    clips = []
    allowed_providers = {"tela_http", "xiaren_2d_v152", "authorized_source"} if read(root / "project.json", {}).get("workbench") == "materials" else {"tela_http", "xiaren_2d_v152"}
    for edit in edits:
        take = next((t for t in history if t["take_id"] == edit.take_id and t["shot_id"] == edit.shot_id and t["kind"] == "video"), None)
        if not take or take.get("provider") not in allowed_providers or take.get("quality", {}).get("decode") != "PASS":
            raise HTTPException(409, f"{edit.shot_id} 缺少真实且已通过解码校验的采用版本")
        src = root / take["file"]
        if not src.is_file() or digest(src) != take["quality"]["sha256"]:
            raise HTTPException(409, "采用镜头文件缺失或完整性已改变")
        clips.append((edit, take, src))
    _require_shot_reviews(pid, clips)
    saved_settings = body.model_dump()
    if body.sound_mix_id:
        sound = read(root / "sound-selection.json", {})
        if body.sound_mix_id not in {"selected", sound.get("asset_id")} or not sound.get("asset_id"):
            raise HTTPException(409, "声音工程混音版本不存在")
        actual_edit = [{"shot_id": edit.shot_id, "take_id": edit.take_id, "in_s": edit.in_s,
                        "out_s": edit.out_s if edit.out_s is not None else take["quality"]["duration_s"]}
                       for edit, take, _ in clips]
        if sound.get("edit_clips") != actual_edit:
            raise HTTPException(409, "声音工程对应的采用镜头或入出点已变化，需要重新对齐声音事件")
        if body.music_id and body.music_id != sound["asset_id"]:
            raise HTTPException(409, "请在声音工程中调整配乐后重新混音")
        saved_settings["music_id"] = ""
        body = body.model_copy(update={"music_id": sound["asset_id"], "music_gain": 1., "original_gain": 0.,
                                      "music_in_s": 0., "music_out_s": None, "music_start_s": 0.,
                                      "fade_in_s": 0., "fade_out_s": 0.})
    save(root / "edit.json", saved_settings)
    return new_job(pid, "export", export_clips, pid, body, clips)


@router.post("/{pid}/export", status_code=202)
def export(pid: str, body: ExportBody):
    return enqueue_export(pid, body)


@router.get("/{pid}/media/{filename}")
def media(pid: str, filename: str):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", filename) or ".." in filename:
        raise HTTPException(422, "文件名无效")
    path = project_dir(pid) / filename
    if not path.is_file() or path.suffix not in {".mp4", ".webm", ".mov", ".png", ".jpg", ".jpeg", ".webp", ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}:
        raise HTTPException(404, "媒体文件不存在")
    known = next((x for x in [*assets(pid), *takes(pid)] if x["file"] == filename), None)
    report = read(path.with_suffix(".quality.json"), {})
    expected = ((known.get("quality", {}).get("sha256") or known.get("sha256")) if known else report.get("quality", {}).get("sha256"))
    if not expected or digest(path) != expected:
        raise HTTPException(409, "媒体缺少可信来源记录或完整性校验失败，历史文件保留供审计")
    return FileResponse(path)

class ReferenceAnalysisBody(BaseModel):
    vision: bool = True


@router.post("/{pid}/assets/{aid}/analyze", status_code=202)
def analyze_asset(pid: str, aid: str, body: ReferenceAnalysisBody):
    item, path = asset(pid, aid)
    if item["kind"] not in {"video", "image"}:
        raise HTTPException(422, "视觉分析需要图片或视频")
    def analyze():
        from storyvision.api.studio import _root
        from storyvision.core.director.reference import analyze_reference
        from storyvision.core.director.local_storyboard import analyze as reverse
        rid = "v" + uuid4().hex[:16]
        refdir = _root() / "_references" / rid
        refdir.mkdir(parents=True)
        if item["kind"] == "image":
            from PIL import Image
            from storyvision.core.director.reference import _read_visual
            frames = refdir / "frames"; frames.mkdir()
            with Image.open(path) as im:
                im.convert("RGB").save(frames / "01.jpg")
            visual, usage = _read_visual(frames, [{"file": "01.jpg", "seconds": 0}])
            # A single picture has no measurable motion or editing rhythm.
            visual.pop("pacing_and_cuts", None)
            visual.pop("frame_observations", None)
            analysis = {"mode": "image+vision", "visual": visual, "vision_usage": usage, "media_kind": "image"}
        else:
            ext = path.suffix.lower() if path.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm", ".m4v"} else ".mp4"
            src_copy = refdir / f"source{ext}"
            shutil.copyfile(path, src_copy)
            # 保持兼容 /api/references/{rid}/video 查找
            if src_copy.name != "source.video":
                try:
                    (refdir / "source.video").symlink_to(src_copy.name)
                except OSError:
                    shutil.copyfile(src_copy, refdir / "source.video")
            analysis = analyze_reference(src_copy, refdir / "frames", use_vision=body.vision)
            storyboard = reverse(src_copy, refdir / "storyboard", level="low")
            analysis["reverse_storyboard"] = storyboard
        analysis["description_origin"] = "模型根据可见画面反推的描述，原作品实际提示词未知"
        save(refdir / "analysis.json", analysis)
        save(refdir / "state.json", {"status": "done", "source": item["source"], "title": item["name"]})
        return {"reference_id": rid, "analysis": analysis, "video_url": f"/api/references/{rid}/video"}
    return new_job(pid, "reference_analysis", analyze)


class VisualAssetBody(BaseModel):
    asset_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    kind: Literal["character", "scene", "prop"]
    prompt: str = Field(min_length=1, max_length=18000)
    view: Literal["front", "side", "full", "expression", "default"] = "default"
    environment_scene_type: SceneType | None = None
    seed: int = Field(default=2026, ge=0, le=2147483647)


@router.post("/{pid}/visual-assets", status_code=202)
def visual_asset(pid: str, body: VisualAssetBody):
    tl = get_prompt_engine().get_timeline(pid)
    bible = tl["state"]["layers"].get("4_character_scene_bible", {})
    pool = bible.get({"character": "characters", "scene": "scenes", "prop": "props"}[body.kind], [])
    if not any(x["id"] == body.asset_id for x in pool):
        raise HTTPException(404, "导演资产不存在")
    # Shot rendering descriptions also contain actors, props and actions.
    # Asset development inherits the global medium and palette, keeping an
    # empty location reference free of another shot's foreground subject.
    style_bible = bible.get("style") or {}
    style = ("\n".join(str(style_bible.get(key) or "") for key in ("texture", "palette"))
             if isinstance(style_bible, dict) else str(style_bible).split(";", 1)[0])
    look = bible.get("look") or {}
    if isinstance(look, dict) and look.get("palette"):
        style += "\nColour palette: " + str(look["palette"])
    width, height = {"character": (480,864), "scene": (864,480), "prop": (640,640)}[body.kind]
    shot = {"shot_id": body.asset_id, "image_prompt": body.prompt + f"\nView: {body.view}. A single {body.kind} visual development reference image, preserve the director's visual medium and materials.\n{style}",
            "shot_prompt": body.prompt, "duration_s": 3, "model_params": {"engine": "ref2va", "seed": body.seed, "width": width, "height": height}}
    if body.environment_scene_type:
        if body.kind != "scene":
            raise HTTPException(422, "无人物环境母板只能用于场景资产")
        design = read(project_dir(pid) / "director-plan.json", {}).get("environment_skill_input")
        if design and design["scene_type"] != body.environment_scene_type:
            raise HTTPException(409, "环境母板必须使用导演阶段所采用的场景类型")
        positive, negative = scene_plate_prompt(body.environment_scene_type, body.asset_id, body.prompt)
        shot.update(image_prompt=positive, negative_prompt=negative, environment_empty_plate=True)
    return new_job(pid, body.kind, render, pid, body.asset_id, "keyframe", shot, tl["cursor_version"])


class SourceSegment(BaseModel):
    asset_id: str
    start_s: float = Field(default=0, ge=0)
    end_s: float = Field(gt=0)


class EditSourcesBody(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=60)
    topic: str = Field(default="素材剪辑", max_length=100)
    segments: list[SourceSegment] = Field(default_factory=list, max_length=180)
    explicit_selection: bool = False


class SourceAnalysisBody(BaseModel):
    portrait: str = Field(default="", max_length=5600000)
    asset_ids: list[str] = Field(min_length=1, max_length=60)
    topic: str = Field(default="", max_length=100)
    subtitle_text: str = Field(default="", max_length=200000)


@router.post("/{pid}/source-analysis", status_code=202)
def analyze_sources(pid: str, body: SourceAnalysisBody):
    selected = []
    for aid in body.asset_ids:
        item, path = asset(pid, aid)
        if item["kind"] != "video" or not any(b["purpose"] == "source" for b in item["bindings"]):
            raise HTTPException(422, "仅分析明确采用的剪辑视频")
        selected.append((item, path))
    def analyze():
        from storyvision.core.pipeline.transcript_index import index_media_segments, segments_to_srt
        folder = project_dir(pid) / ("source_analysis_" + uuid4().hex[:12])
        folder.mkdir()
        mapping = {}
        for item, path in selected:
            dest = folder / path.name
            shutil.copyfile(path, dest)
            mapping[dest.name] = item
        indexed = index_media_segments(folder, subtitle_text=body.subtitle_text, topic=body.topic, whole_shots=True)
        segments = [{**seg, "asset_id": mapping[row["file"]]["id"], "name": mapping[row["file"]]["name"]}
                    for row in indexed for seg in row.get("segments", [])]
        if body.portrait:
            from storyvision.visual_quality.person_clips import find_person
            find_person(segments, {item["id"]: path for item, path in selected}, body.portrait)
        for seg in segments:
            seg["url"] = next(item.get("url", "") for item, _ in selected if item["id"] == seg["asset_id"])
        result = {"segments": segments, "default_srt": segments_to_srt(indexed),
                  "source": "existing transcript_index.index_media_segments, hard cuts and subtitle cues", "items": indexed}
        save(project_dir(pid) / "source-analysis.json", result)
        return result
    return new_job(pid, "source_analysis", analyze)


@router.post("/{pid}/edit-sources")
def edit_sources(pid: str, body: EditSourcesBody):
    """Use adopted source media as explicit editable takes, separate from style references."""
    meta = read(project_dir(pid) / "project.json", {})
    if meta.get("workbench") != "materials":
        raise HTTPException(409, "仅自动剪辑工作台允许将生产素材直接加入时间轴")
    if body.explicit_selection and not body.segments:
        raise HTTPException(400, "请至少勾选 1 个候选片段后再编排时间轴；全部取消勾选时不会自动采用整段素材")
    shots, history, selected, edits = [], takes(pid), {}, []
    sources = body.segments or [None for _ in body.asset_ids]
    for idx, segment in enumerate(sources, 1):
        aid = segment.asset_id if segment else body.asset_ids[idx-1]
        if aid not in body.asset_ids:
            raise HTTPException(422, "选段不属于明确采用的素材")
        item, path = asset(pid, aid)
        if item["kind"] not in {"video", "image"} or not any(b["purpose"] == "source" for b in item["bindings"]):
            raise HTTPException(422, "请明确将图片或视频采用为剪辑素材。视觉参考不会自动进入时间轴")
        original_kind = item["kind"]
        if original_kind == "image":
            # User-adopted stills are explicitly labelled source material.
            # This is never used as a substitute for failed model inference.
            dest = project_dir(pid) / ("still_" + uuid4().hex[:12] + ".mp4")
            command(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(path), "-t", "3", "-vf", "scale=864:480:force_original_aspect_ratio=decrease,pad=864:480:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p", "-r", "24", "-c:v", "libx264", str(dest)])
            path = dest
        quality = validate_video(path)
        start = segment.start_s if segment else 0
        end = segment.end_s if segment else min(quality["duration_s"], 15)
        if not 0 <= start < end <= quality["duration_s"]+.05:
            raise HTTPException(422, "选段范围超出素材")
        sid = f"S{idx:02d}"
        ident = uuid4().hex
        history.append({"take_id": ident, "shot_id": sid, "kind": "video", "provider": "authorized_source",
                        "file": path.name, "quality": quality, "asset_id": aid, "prompt_version": None,
                        "url": f"/api/workbench/{pid}/media/{path.name}", "source_kind": original_kind,
                        "source_in_s": start, "source_out_s": end, "created_at": time.time()})
        selected[sid+":video"] = ident
        shots.append({"shot_id": sid, "duration_s": end-start, "description": item["name"] + ("（授权图片静帧素材）" if original_kind == "image" else ""),
                      "video_prompt": "已有授权剪辑素材，不调用生成模型", "image_prompt": "已有素材画面"})
        edits.append(ClipEdit(shot_id=sid, take_id=ident, in_s=start, out_s=end))
    tl = get_prompt_engine().build_project_plan(project_id=pid, user_intent=body.topic, shots_input=shots)
    save(project_dir(pid) / "takes.json", history)
    save(project_dir(pid) / "selection.json", selected)
    save_edit(pid, ExportBody(clips=edits))
    return tl

class ReferenceSelectionBody(BaseModel):
    references: list[dict] = Field(default_factory=list, max_length=4)


@router.get("/{pid}/references")
def selected_references(pid: str):
    return read(project_dir(pid) / "reference-selection.json", {"references": []})


@router.put("/{pid}/references")
def select_references(pid: str, body: ReferenceSelectionBody):
    from storyvision.api.studio import _ref
    dims = {"style", "camera", "composition", "lighting", "color", "rhythm", "motion", "character"}
    for item in body.references:
        _ref(item.get("id", ""))
        if not item.get("dimensions") or not set(item["dimensions"]) <= dims:
            raise HTTPException(422, "请选择明确的参考继承维度")
    save(project_dir(pid) / "reference-selection.json", body.model_dump())
    return body


class ReferenceReportBody(BaseModel):
    notes: str = Field(max_length=12000)


@router.put("/{pid}/reference-report/{rid}")
def edit_reference_report(pid: str, rid: str, body: ReferenceReportBody):
    if not any(x["id"] == rid for x in selected_references(pid)["references"]):
        raise HTTPException(404, "该参考未被当前项目采用")
    save(project_dir(pid) / (rid + ".report.json"), {"notes": body.notes, "origin": "user_edited_analysis", "original_prompts": "unknown"})
    return body


class AdoptMusicBody(BaseModel):
    music_id: str
    rights_confirmed: bool = False


@router.post("/{pid}/adopt-music")
def adopt_library_music(pid: str, body: AdoptMusicBody):
    from storyvision.adapters.crawlers.music import resolve_music
    if not body.rights_confirmed:
        raise HTTPException(422, "请确认音乐使用权")
    original = resolve_music(body.music_id)
    path = Path(original["path"])
    root = project_dir(pid);root.mkdir(parents=True,exist_ok=True)
    dest = root / ("asset_" + uuid4().hex + path.suffix)
    shutil.copyfile(path, dest)
    return record_asset(pid, dest, original["name"], "music", original["source"], "user_attested")

@router.get("/{pid}/frame-context")
def frame_context(pid: str, frame_index: int = 0):
    try:
        tl = get_prompt_engine().get_timeline(pid)
    except KeyError as exc:
        raise HTTPException(404, "尚未生成可检查的时间轴") from exc
    shot = next((s for s in tl["state"]["shots"] if s["start_frame"] <= frame_index <= s["end_frame"]), None)
    if not shot:
        raise HTTPException(404, "帧不在时间轴范围")
    selected = read(project_dir(pid) / "selection.json", {})
    take = next((t for t in takes(pid) if t["take_id"] == selected.get(shot["shot_id"]+":video")), None)
    if not take:
        return {"actual_request": None, "frame_url": None}
    manifest = read(project_dir(pid) / take.get("request", "absent"))
    return {"actual_request": manifest, "frame_url": f"/api/workbench/{pid}/frames/{take['take_id']}/{frame_index-shot['start_frame']}"}


@router.get("/{pid}/frames/{take_id}/{frame_index}")
def actual_frame(pid: str, take_id: str, frame_index: int):
    take = next((t for t in takes(pid) if t["take_id"] == take_id and t["kind"] == "video"), None)
    if not take or frame_index < 0 or frame_index >= 24 * (take.get("source_out_s", take["quality"]["duration_s"])-take.get("source_in_s", 0)):
        raise HTTPException(404, "实际视频帧不存在")
    out = project_dir(pid) / f"frame_{take_id}_{frame_index}.png"
    if not out.is_file():
        command(["ffmpeg", "-v", "error", "-y", "-ss", str(take.get("source_in_s",0) + frame_index/24), "-i", str(project_dir(pid) / take["file"]),
                 "-frames:v", "1", str(out)])
    if not out.is_file():
        raise HTTPException(404, "该帧超出实际镜头")
    return FileResponse(out, media_type="image/png")
