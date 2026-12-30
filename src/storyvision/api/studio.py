"""Staged, local-first browser workbench. No GPU runs before prompt approval."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import time
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from typing import Literal

router = APIRouter()


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)


def _submit(state_path: Path, fn, *args):
    from storyvision.api.app import _workers
    from storyvision.core.resources import ResourceBusy
    try:
        return _workers.submit(fn, *args)
    except ResourceBusy as exc:
        state = json.loads(state_path.read_text("utf-8")) if state_path.is_file() else {}
        _save(state_path, {**state, "status": "failed", "error": str(exc), "updated_at": time.time()})
        raise


def _root():
    from storyvision.api.app import ARTIFACTS
    return ARTIFACTS


def _ref(ref_id: str) -> Path:
    if not re.fullmatch(r"v[a-f0-9]{16}", ref_id):
        raise HTTPException(404, "参考片不存在")
    path = _root() / "_references" / ref_id
    if not (path / "state.json").is_file():
        raise HTTPException(404, "参考片不存在")
    return path


def read_references(refs: list[dict] | None = None, notes: str = "") -> dict | None:
    from storyvision.core.director.reference import merge_references
    refs = refs or []
    if len(refs) > 4:
        raise HTTPException(422, "一次最多四段参考片")
    from storyvision.core.pipeline.takes import file_sha
    gathered = []
    hashes = []
    for ref in refs:
        rid = ref.get("id", "")
        role = ref.get("role", "overall")
        if role not in {"overall", "character", "lighting", "camera", "grade"}:
            raise HTTPException(422, "参考片职责无效")
        wd = _ref(rid)
        path = wd / "analysis.json"
        if not path.is_file():
            raise HTTPException(409, f"{rid} 尚未分析完成")
        analysis = json.loads(path.read_text("utf-8"))
        if role == "character" and not analysis.get("visual"):
            raise HTTPException(409, f"{rid} 缺少人物视觉分析；可改用整体或调色角色")
        gathered.append((rid, analysis, role))
        if (source := wd / "source.video").is_file():
            hashes.append(file_sha(source))
    merged = merge_references(gathered, notes)
    if merged and hashes:
        merged["reference_only_sha256"] = hashes
    return merged


def read_reference(ref_id: str, notes: str = "") -> dict | None:
    return read_references([{"id": ref_id, "role": "overall"}] if ref_id else [], notes)


def _analyze_ref(path: Path, vision: bool):
    from storyvision.core.director.reference import analyze_reference
    try:
        info = analyze_reference(path / "source.video", path / "frames", use_vision=vision)
        _save(path / "analysis.json", info)
        _save(path / "state.json", {"status": "done"})
    except Exception as exc:
        _save(path / "state.json", {"status": "failed", "error": str(exc)[:500]})


class ReferenceURLInput(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    source: str | None = Field(default="", max_length=40)
    title: str | None = Field(default="", max_length=300)
    duration: float | None = Field(default=0, ge=0, le=86400)
    vision: bool = True
    stream_url: str | None = Field(default="", max_length=4000)
    stream_urls: list[str] | None = Field(default_factory=list, max_length=20)


def _analyze_ref_url(path: Path, body: "ReferenceURLInput"):
    """Download a searched Bilibili/Douyin video, then analyze it.

    Douyin cards carry signed direct CDN URLs + a no-cookie snssdk play URL.
    Those are downloaded with ``curl_cffi`` streaming first (no login/captcha);
    Bilibili and generic links use yt-dlp with browser impersonation.
    """
    from storyvision.adapters.crawlers.base import UA, CrawlerError
    from storyvision.adapters.crawlers.movies import _ytdlp_download
    from storyvision.adapters.crawlers.net import download_media
    from storyvision.core.director.reference import analyze_reference

    download_dir = path / "_download"
    try:
        _save(path / "state.json", {
            "status": "running", "message": "正在下载参考视频…", "progress": 1,
            "source": body.source, "title": body.title, "url": body.url,
        })
        headers = {"User-Agent": UA}
        if "bilibili.com" in body.url or body.source == "bilibili":
            headers["Referer"] = "https://www.bilibili.com/"
            fmt = "bv*[height<=720]+ba/b[height<=720]/bv*+ba/b"
        else:
            fmt = "best[height<=720]/best"
        last = {"at": 0.0}
        transport = {"label": "直链" if body.stream_urls or body.stream_url else ("yt-dlp" if body.url else "链接")}

        def hook(pct: int, done: int, total: int, speed: float) -> None:
            now = time.time()
            if now - last["at"] < 1.0 and pct < 100:
                return
            last["at"] = now
            total_text = f" / {total / 1048576:.1f} MiB" if total else ""
            _save(path / "state.json", {
                "status": "running", "message": f"正在用 {transport['label']} 下载参考视频 {min(100, int(pct))}% "
                                                f"（{done / 1048576:.1f}{total_text}）…",
                "progress": min(90, max(2, int(pct * 0.85))),
                "source": body.source, "title": body.title, "url": body.url,
            })

        downloaded = None
        direct_errors = ""
        candidates = [u.strip() for u in ([body.stream_url, *body.stream_urls] if body.stream_url else body.stream_urls)
                      if isinstance(u, str) and re.match(r"^https?://", u.strip(), re.I)]
        candidates = list(dict.fromkeys(candidates))
        # Direct Douyin share/video URLs without pre-resolved stream_urls:
        # resolve via anonymous H5 ttwid direct stream first so no login cookies are required!
        if not candidates and "douyin" in (body.source + body.url).lower():
            try:
                from storyvision.adapters.crawlers import douyin
                resolved = douyin.resolve_url(body.url)
                candidates = [u.strip() for u in (resolved.get("stream_urls") or [])
                              if isinstance(u, str) and re.match(r"^https?://", u.strip(), re.I)]
                if resolved.get("title") and not body.title:
                    body = body.model_copy(update={"title": str(resolved["title"])[:200]})
            except Exception as exc_res:
                direct_errors = str(exc_res)[:160]
        if candidates:
            try:
                downloaded = download_media(
                    candidates[:8], download_dir, prefix="source",
                    headers={"Referer": "https://www.douyin.com/", "Accept": "*/*"},
                    mobile=body.source == "douyin" or "douyin" in body.url,
                    hook=hook,
                )
                transport["label"] = "抖音直链"
            except CrawlerError as exc:
                direct_errors = exc.message
                downloaded = None
                # Direct links can expire; re-resolve the public Douyin page
                # once before falling back to yt-dlp/cookie mode.
                if "douyin" in (body.source + body.url).lower():
                    try:
                        from storyvision.adapters.crawlers import douyin
                        resolved = douyin.resolve_url(body.url)
                        downloaded = download_media(
                            list(resolved.get("stream_urls") or [])[:8], download_dir,
                            prefix="source",
                            headers={"Referer": "https://www.douyin.com/", "Accept": "*/*"},
                            mobile=True, hook=hook,
                        )
                        transport["label"] = "抖音直链（重新解析）"
                    except CrawlerError as exc2:
                        direct_errors = f"{direct_errors[:120]}；{exc2.message[:120]}"
                        downloaded = None
        if downloaded is None:
            transport["label"] = "yt-dlp"
            downloaded = _ytdlp_download(
                body.url, download_dir, fmt=fmt, headers=headers, hook=hook, prefix="source"
            )
        target = path / "source.video"
        if target.exists():
            target.unlink()
        downloaded.replace(target)
        _save(path / "state.json", {
            "status": "running", "message": "视频已下载，正在抽帧、测色与切点分析…", "progress": 92,
            "source": body.source, "title": body.title, "url": body.url,
        })
        info = analyze_reference(target, path / "frames", use_vision=body.vision)
        info["source_video"] = {
            "provider": body.source, "title": body.title, "url": body.url,
            "transport": transport["label"],
            "direct_error": direct_errors[:240] if direct_errors else "",
        }
        _save(path / "analysis.json", info)
        _save(path / "state.json", {
            "status": "done", "message": "参考视频分析完成", "progress": 100,
            "source": body.source, "title": body.title, "url": body.url,
        })
    except Exception as exc:  # noqa: BLE001
        _save(path / "state.json", {
            "status": "failed", "error": str(exc)[:500],
            "source": body.source, "title": body.title, "url": body.url,
        })
    finally:
        try:
            import shutil as _shutil
            if download_dir.exists():
                _shutil.rmtree(download_dir, ignore_errors=True)
        except Exception:
            pass


@router.post("/api/references", status_code=202)
async def upload_reference(request: Request, vision: bool = False):
    from storyvision.api.app import _workers
    limit = 150 * 1024 * 1024
    if request.headers.get("content-length", "").isdigit() and int(request.headers["content-length"]) > limit:
        raise HTTPException(413, "参考片最多 150 MiB")
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "请从参考片面板选择本地视频")
    rid = "v" + uuid4().hex[:16]
    path = _root() / "_references" / rid
    path.mkdir(parents=True, mode=0o700)
    size = 0
    try:
        with (path / "source.video").open("xb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, "参考片最多 150 MiB")
                handle.write(chunk)
        if not size:
            raise HTTPException(422, "请选择非空视频")
        _save(path / "state.json", {"status": "queued"})
        _submit(path / "state.json", _analyze_ref, path, vision)
    except BaseException:
        import shutil
        shutil.rmtree(path, ignore_errors=True)
        raise
    return {"reference_id": rid}


@router.post("/api/references/from-url", status_code=202)
def upload_reference_from_url(body: ReferenceURLInput):
    from storyvision.api.app import _workers
    from storyvision.adapters.crawlers.base import extract_url

    link = extract_url(body.url)
    if not link:
        raise HTTPException(422, "参考视频链接无效")
    if link != body.url.strip():
        body = body.model_copy(update={"url": link})
    rid = "v" + uuid4().hex[:16]
    path = _root() / "_references" / rid
    path.mkdir(parents=True, mode=0o700)
    _save(path / "state.json", {
        "status": "queued", "message": "排队中", "progress": 0,
        "source": body.source, "title": body.title, "url": body.url.strip(),
    })
    _submit(path / "state.json", _analyze_ref_url, path, body)
    return {"reference_id": rid}


@router.get("/api/references/{ref_id}")
def reference_detail(ref_id: str):
    path = _ref(ref_id)
    state = json.loads((path / "state.json").read_text("utf-8"))
    if state["status"] == "done":
        state["analysis"] = json.loads((path / "analysis.json").read_text("utf-8"))
    return state


@router.get("/api/references/{ref_id}/frames/{name}")
def reference_frame(ref_id: str, name: str):
    if not re.fullmatch(r"(0[1-9]|1[0-2])\.jpg", name):
        raise HTTPException(404, "画面不存在")
    path = _ref(ref_id) / "frames" / name
    if not path.is_file():
        raise HTTPException(404, "画面不存在")
    return FileResponse(path, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"})


@router.get("/api/references/{ref_id}/video")
def reference_video(ref_id: str):
    """直接流式播放已下载/上传的参考片原视频（支持 HTTP Range 拖动进度条）。"""
    refdir = _ref(ref_id)
    path = next(
        (refdir / name for name in ("source.mp4", "source.mov", "source.mkv", "source.webm", "source.video") if (refdir / name).is_file()),
        None,
    )
    if path is None:
        raise HTTPException(404, "参考视频源文件不存在")
    return FileResponse(
        path, media_type="video/mp4",
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


_MEDIA_PROXY_ALLOWED_SUFFIXES = (
    ".hdslb.com",
    ".bilibili.com",
    ".bilivideo.com",
    ".bilivideo.cn",
    ".douyinvod.com",
    ".douyinpic.com",
    ".byteimg.com",
    ".bytedance.com",
    ".snssdk.com",
    ".zjcdn.com",
    ".ibytedtos.com",
    ".douyin.com",
    ".wikimedia.org",
    ".openverse.org",
    ".openverse.engineering",
    ".pexels.com",
    ".pixabay.com",
)


@router.get("/api/media/proxy")
async def media_proxy(request: Request, url: str, platform: str = ""):
    """同源媒体流式代理：解决 B 站缩略图防盗链 403 与抖音视频跨站 ORB 黑屏问题，支持 Range 拖动。"""
    from urllib.parse import urlparse
    import httpx
    from fastapi.responses import StreamingResponse

    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(400, "无效的媒体地址")
    host = parsed.hostname.lower()
    if not any(host == s.lstrip(".") or host.endswith(s) for s in _MEDIA_PROXY_ALLOWED_SUFFIXES):
        raise HTTPException(403, f"域名不在允许的媒体代理白名单中: {host}")

    plat = platform.lower().strip()
    if not plat:
        if "hdslb" in host or "bili" in host:
            plat = "bilibili"
        elif "douyin" in host or "byte" in host or "snssdk" in host or "zjcdn" in host:
            plat = "douyin"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
    }
    if plat == "bilibili":
        headers["Referer"] = "https://www.bilibili.com/"
    elif plat == "douyin":
        headers["Referer"] = "https://www.douyin.com/"

    rng = request.headers.get("range")
    if rng:
        headers["Range"] = rng

    client = httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(20.0, read=60.0))
    req_obj = client.build_request("GET", url.strip(), headers=headers)
    try:
        upstream = await client.send(req_obj, stream=True)
    except Exception as exc:
        await client.aclose()
        raise HTTPException(502, f"媒体代理拉取失败: {exc}") from exc

    if upstream.status_code >= 400:
        code = upstream.status_code
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(code if code in {403, 404, 416} else 502, f"上游媒体返回 HTTP {code}")

    content_type = upstream.headers.get("content-type", "application/octet-stream")
    resp_headers = {
        "Cache-Control": "private, max-age=1800",
        "X-Content-Type-Options": "nosniff",
        "Accept-Ranges": upstream.headers.get("accept-ranges", "bytes"),
    }
    for k in ("content-length", "content-range"):
        if k in upstream.headers:
            resp_headers[k.title()] = upstream.headers[k]

    async def _iter():
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        _iter(),
        status_code=upstream.status_code,
        media_type=content_type,
        headers=resp_headers,
    )


def _reanalyze_ref_vision(path: Path):
    from storyvision.core.director.reference import _read_visual, analyze_reference

    try:
        analysis_path = path / "analysis.json"
        if analysis_path.is_file() and (path / "frames").is_dir():
            info = json.loads(analysis_path.read_text("utf-8"))
            frames = info.get("frames") or []
            if frames:
                info["visual"], info["vision_usage"] = _read_visual(path / "frames", frames)
                info["mode"] = "measured+vision"
                info["vision_warning"] = ""
                _save(analysis_path, info)
                _save(path / "state.json", {"status": "done", "message": "视觉模型细节补全完成"})
                return
        if (path / "source.video").is_file():
            info = analyze_reference(path / "source.video", path / "frames", use_vision=True)
            _save(analysis_path, info)
            _save(path / "state.json", {"status": "done", "message": "参考视频重新分析完成"})
            return
        raise ValueError("参考片源文件缺失，请重新上传或搜索")
    except Exception as exc:  # noqa: BLE001
        _save(path / "state.json", {"status": "failed", "error": str(exc)[:500]})


@router.post("/api/references/{ref_id}/reanalyze", status_code=202)
def reanalyze_reference(ref_id: str):
    """对历史缺少视觉分析的参考片补跑多模态 VLM 视觉分析（复用已抽帧，无需重新下载）。"""
    from storyvision.api.app import _workers

    path = _ref(ref_id)
    _save(path / "state.json", {"status": "running", "message": "正在用视觉模型补充分析细节…"})
    _submit(path / "state.json", _reanalyze_ref_vision, path)
    return {"reference_id": ref_id, "status": "running"}


class DirectorBriefInput(BaseModel):
    references: list[dict] = Field(default_factory=list, max_length=4)
    title: str = Field(default="", max_length=100)
    story: str = Field(default="", max_length=2000)
    notes: str = Field(default="", max_length=3500)
    style_route: str = "auto"


@router.post("/api/references/director-brief")
def auto_director_brief(body: DirectorBriefInput):
    """根据已分析的视觉参考片，由 AI 生成默认中文「导演要求」。"""
    from storyvision.core.director.reference import generate_director_brief

    if not body.references:
        raise HTTPException(422, "请先分析至少 1 段参考视频")
    gathered = []
    for ref in body.references:
        rid = str(ref.get("id") or "")
        role = str(ref.get("role") or "overall")
        wd = _ref(rid)
        apath = wd / "analysis.json"
        if not apath.is_file():
            raise HTTPException(409, f"{rid} 尚未分析完成")
        gathered.append((rid, json.loads(apath.read_text("utf-8")), role))
    return generate_director_brief(
        gathered, title=body.title, story=body.story, notes=body.notes, style_route=body.style_route,
    )


@router.get("/api/workflow/comfy")
def comfy_workflow_catalog():
    """返回 ComfyUI 桥接状态、实时 HTTP API 探测、内建工作流预设与视觉增强补丁目录。"""
    from storyvision.core.workflow.comfy_runner import probe_comfy_server
    from storyvision.core.workflow.visual_patches import probe_comfyui_bridge

    data = probe_comfyui_bridge()
    data["comfy_api"] = probe_comfy_server()
    return data


@router.post("/api/workflow/import")
def import_comfy_workflow(payload: dict):
    """导入 StoryVision/ComfyUI 工作流 JSON，返回可复用的表单配置。"""
    from storyvision.core.workflow.comfy_graph import parse_imported_workflow

    try:
        return parse_imported_workflow(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/studio/{task_id}/workflow")
def export_studio_workflow(task_id: str):
    """导出 ComfyUI 兼容结构化工作流 JSON（节点图、种子、视觉补丁与复用参数）。"""
    from storyvision.core.workflow.comfy_graph import export_workflow_graph

    wd = _studio(task_id)
    return export_workflow_graph(wd)


class PlanInput(BaseModel):
    mode: Literal["novel", "prompt"] = "novel"
    prompt: str = Field(default="", max_length=12000)
    style_route: str = "auto"
    references: list[dict] = Field(default_factory=list, max_length=4)
    title: str = Field(default="", max_length=100)
    story: str = Field(default="", max_length=500000)
    brief: str = Field(default="", max_length=3500)
    notes: str = Field(default="", max_length=3500)
    reference_id: str = ""
    profile: Literal["480p", "720p", "1080p", "1440p", "2160p"] = "1080p"
    quality: Literal["standard", "detail"] = "standard"
    native_hd: bool = False
    budget_cny: float | None = Field(default=None, ge=0)
    audio_mode: Literal["auto", "track", "original", "mix"] = "auto"
    music_id: str = Field(default="", max_length=32)
    workflow_preset: str = Field(default="none", max_length=40)
    visual_patches: list[str] = Field(default_factory=list, max_length=8)
    target_duration_s: float | None = Field(default=None, ge=3, le=1200)
    render_mode: Literal["hybrid", "tela_full", "fast_25d"] = "hybrid"
    aspect: Literal["9:16", "16:9"] = "9:16"
    keyframe_backend: Literal["tela", "comfyui"] = "tela"
    palette_guide: bool = False


class PromptEdit(BaseModel):
    image_prompt: str = Field(min_length=1, max_length=18000)
    video_prompt: str = Field(min_length=1, max_length=18000)


class StageInput(BaseModel):
    stage: Literal["keyframes", "clips", "export"]
    prompts: dict[str, PromptEdit] = Field(default_factory=dict, max_length=180)
    audio_mode: Literal["auto", "track", "original", "mix"] | None = None
    music_id: str = Field(default="", max_length=32)


def _resolve_audio(mode: str, music_id: str) -> dict:
    from storyvision.adapters.crawlers.base import CrawlerError
    from storyvision.adapters.crawlers.music import audio_selection

    try:
        return audio_selection(mode, music_id)
    except CrawlerError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc


def _studio(task_id: str) -> Path:
    from storyvision.api.app import _workdir
    path = _workdir(task_id)
    if not (path / "input/studio.json").is_file():
        raise HTTPException(404, "制作不存在")
    return path


def _state(path: Path) -> dict:
    state = json.loads((path / "studio_state.json").read_text("utf-8"))
    if state.get("owner") not in (None, os.getpid()):
        if state["status"] == "running":
            return {"status": state.get("resume", "prompts"), "error": "服务曾重启，可从此阶段继续。"}
        if state["status"] == "planning":
            return {"status": "draft_failed", "error": "服务曾重启，请重新生成分镜和提示词。"}
    return state


def _run_plan(wd: Path, body: PlanInput, ref: dict | None, refs: list[dict] | None = None):
    from storyvision.core.director.atelier import make_plan
    from storyvision.core.director.routes import route_context
    started_at = time.time()
    try:
        # 若用户留空导演要求但选了参考片，在后台自动生成并回写 studio.json（不阻塞 POST 返回）
        if body.mode == "novel" and not body.brief.strip() and refs:
            _save(wd / "studio_state.json", {
                "status": "planning", "phase": "按视觉参考自动生成导演要求",
                "owner": os.getpid(), "started_at": started_at, "updated_at": time.time(),
            })
            from storyvision.core.director.reference import generate_director_brief
            gathered = []
            for item in refs:
                rid = str(item.get("id") or "")
                apath = _ref(rid) / "analysis.json"
                if apath.is_file():
                    gathered.append((rid, json.loads(apath.read_text("utf-8")), str(item.get("role") or "overall")))
            if gathered:
                auto = generate_director_brief(
                    gathered, title=body.title, story=body.story[:1200], notes=body.notes, style_route=body.style_route,
                )
                if auto.get("brief"):
                    body.brief = auto["brief"]
                    cfg_path = wd / "input/studio.json"
                    if cfg_path.is_file():
                        cfg = json.loads(cfg_path.read_text("utf-8"))
                        cfg["brief"] = body.brief
                        _save(cfg_path, cfg)

        if body.mode == "prompt":
            from storyvision.core.director.bible import Shot, StoryBible
            image = body.prompt.strip()
            route = route_context(body.style_route)
            from storyvision.core.director.reference import prompt_reference_block
            suffix = "; ".join(str(route[k]) for k in ("medium", "palette", "lighting", "texture")) if route else ""
            ref_block = prompt_reference_block(ref)
            guidance = "\n".join(part for part in (("Visual route: " + suffix) if suffix else "",
                                                     ref_block) if part)
            want_dur = float(body.target_duration_s) if body.target_duration_s else 3.0
            if want_dur <= 14.0:
                shots = [Shot(shot_id="S01", shot_size="中景", source_text=body.prompt[:120],
                              visual="直接提示词试拍",
                              image_prompt=image + ("\n" + guidance if guidance else ""),
                              video_prompt=image + ("\n" + guidance if guidance else "") +
                              "\nOne continuous motion, preserve subject and prop geometry.",
                              duration=round(max(3.0, want_dur), 2))]
            else:
                count = max(2, min(12, round(want_dur / 5.0)))
                per_dur = round(max(2.5, min(12.0, want_dur / count)), 2)
                sizes = ("远景", "全景", "中景", "近景", "特写")
                beats = ("开场定调与空间展开", "主体细节推进", "核心动作延续", "情绪氛围强化", "尾声收束定格")
                shots = [
                    Shot(
                        shot_id=f"S{i:02d}",
                        shot_size=sizes[(i - 1) % len(sizes)],
                        source_text=body.prompt[:120],
                        visual=f"直接提示词 · 第 {i}/{count} 镜（{beats[min(i - 1, len(beats) - 1)]}）",
                        image_prompt=f"{image}\nShot {i}/{count}: {beats[min(i - 1, len(beats) - 1)]}." + ("\n" + guidance if guidance else ""),
                        video_prompt=f"{image}\nShot {i}/{count}: continuous evolution, preserve subject and prop geometry." + ("\n" + guidance if guidance else ""),
                        duration=per_dur,
                    )
                    for i in range(1, count + 1)
                ]
            bible = StoryBible(title=body.title or "提示词试拍", style=suffix, shots=shots)
            plan = {"bible": bible.model_dump(), "design": {}, "usage": [], "warnings": [],
                    "requested_model": "直达提示词（无导演 LLM）", "reference": ref}
        else:
            plan = make_plan(
                body.story, workdir=wd, title=body.title, brief=body.brief,
                reference=ref, budget=body.budget_cny, route=route_context(body.style_route),
                target_duration_s=body.target_duration_s,
                design_props=(wd / "production_job.json").is_file(),
                progress=lambda phase: _save(wd / "studio_state.json", {
                    "status": "planning", "phase": phase, "owner": os.getpid(),
                    "started_at": started_at, "updated_at": time.time(),
                }),
            )
        _save(wd / "input" / "plan.json", plan)
        _save(wd / "studio_state.json", {"status": "prompts", "updated_at": time.time()})
    except Exception as exc:
        _save(wd / "studio_state.json", {"status": "draft_failed", "error": str(exc)[:1000], "updated_at": time.time()})


@router.post("/api/studio", status_code=202)
def create_plan(body: PlanInput):
    from storyvision.api.app import _workdir, _workers
    if body.mode == "novel" and len(body.story.strip()) < 20:
        raise HTTPException(422, "小说至少输入 20 个有效字符")
    if body.mode == "prompt" and len(body.prompt.strip()) < 20:
        raise HTTPException(422, "提示词至少输入 20 个有效字符")
    from storyvision.core.director.routes import ROUTES
    if body.style_route != "auto" and body.style_route not in ROUTES:
        raise HTTPException(422, "风格路线无效")
    refs = body.references or ([{"id": body.reference_id, "role": "overall"}] if body.reference_id else [])
    ref = read_references(refs, body.notes)
    from storyvision.core.workflow.visual_patches import (
        compile_patch_ffmpeg_filter,
        compile_patch_prompt,
        normalize_patches,
        normalize_preset,
    )
    body.workflow_preset = normalize_preset(body.workflow_preset)
    body.visual_patches = normalize_patches(body.visual_patches)
    patch_prompt = compile_patch_prompt(body.workflow_preset, body.visual_patches)
    patch_vf = compile_patch_ffmpeg_filter(body.workflow_preset, body.visual_patches)
    if patch_prompt or patch_vf:
        ref = dict(ref or {})
        if patch_vf:
            ref["patch_filter"] = patch_vf
        if patch_prompt:
            prev_notes = str(ref.get("user_style_notes") or "").strip()
            ref["user_style_notes"] = f"{prev_notes}\nWorkflow visual patch: {patch_prompt}".strip() if prev_notes else f"Workflow visual patch: {patch_prompt}"
    audio = _resolve_audio(body.audio_mode, body.music_id)
    body.audio_mode, body.music_id = audio["audio_mode"], audio["music_id"]
    tid = "s" + uuid4().hex[:16]
    wd = _workdir(tid)
    now = time.time()
    _save(wd / "input" / "studio.json", body.model_dump(exclude={"story", "prompt"}))
    (wd / "input" / "story.txt").write_text(body.story if body.mode == "novel" else body.prompt, "utf-8")
    _save(wd / "studio_state.json", {
        "status": "planning", "phase": "排队", "owner": os.getpid(),
        "started_at": now, "updated_at": now,
    })
    _submit(wd / "studio_state.json", _run_plan, wd, body, ref, refs)
    return {"task_id": tid}


@router.get("/api/studio")
def studio_history():
    root = _root()
    rows = []
    for path in sorted(root.glob("s*/input/studio.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:60]:
        wd = path.parent.parent
        cfg = json.loads(path.read_text("utf-8"))
        if (wd / "studio_state.json").is_file():
            rows.append({"task_id": wd.name, "title": cfg["title"] or wd.name, **_state(wd)})
    return rows


def _delete_studio_dir(task_id: str) -> tuple[dict | None, str]:
    """Delete one completed studio project directory; reject active work."""
    from storyvision.api.app import _jobs

    wd = _studio(task_id).resolve()
    root = _root().resolve()
    if not wd.is_relative_to(root):
        raise HTTPException(403, "非法的项目路径")
    cfg = {}
    try:
        cfg = json.loads((wd / "input" / "studio.json").read_text("utf-8"))
    except Exception:
        cfg = {}
    try:
        state = _state(wd)
    except Exception:
        state = {}
    if state.get("status") in {"planning", "running"} or _jobs.get(task_id, {}).get("status") in {"queued", "running"}:
        return None, "项目正在处理中，请等待当前工序完成后再删除"
    shutil.rmtree(wd, ignore_errors=False)
    _jobs.pop(task_id, None)
    return {"title": cfg.get("title") or task_id}, ""


@router.delete("/api/studio/{task_id}")
def delete_studio_task(task_id: str):
    project, reason = _delete_studio_dir(task_id)
    if project is None:
        raise HTTPException(409, reason)
    return {"deleted": task_id, "title": project.get("title") or task_id}


@router.post("/api/studio/clear-history")
def clear_studio_history():
    deleted: list[str] = []
    skipped: list[dict] = []
    root = _root()
    paths = sorted(root.glob("s*/input/studio.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in paths:
        task_id = path.parent.parent.name
        try:
            project, reason = _delete_studio_dir(task_id)
        except HTTPException as exc:
            skipped.append({"task_id": task_id, "reason": str(exc.detail)})
            continue
        except OSError as exc:
            skipped.append({"task_id": task_id, "reason": str(exc)[:160]})
            continue
        if project is None:
            skipped.append({"task_id": task_id, "reason": reason})
        else:
            deleted.append(task_id)
    return {"deleted": deleted, "skipped": skipped, "deleted_count": len(deleted)}


def _studio_progress(state: dict, plan: dict | None, detail: dict, cfg: dict | None = None) -> dict:
    """计算实时进度百分比、已耗时、预计剩余秒数（ETA）与心跳存活态。"""
    now = time.time()
    status = str(state.get("status") or "")
    phase = str(state.get("phase") or "")
    started_at = float(state.get("started_at") or state.get("updated_at") or now)
    updated_at = float(state.get("updated_at") or started_at)
    elapsed_s = max(0.0, round(now - started_at, 1)) if status in {"planning", "running"} else 0.0
    hb_age = max(0.0, round(now - updated_at, 1))
    alive = status in {"planning", "running"} and state.get("owner") in (None, os.getpid())

    if status not in {"planning", "running"}:
        pct = 100 if status in {"done", "qc_failed"} else (0 if status == "draft_failed" else 100)
        return {
            "active": False, "pct": pct, "elapsed_s": 0.0, "eta_s": 0,
            "heartbeat_age_s": hb_age, "alive": False, "detail": "",
        }

    shots = ((plan or {}).get("bible") or {}).get("shots") or []
    chars = ((plan or {}).get("bible") or {}).get("characters") or []
    scenes = ((plan or {}).get("bible") or {}).get("scenes") or []
    assets = detail.get("assets") or {}
    stages = detail.get("stages") or []

    if status == "planning":
        # 排队阶段绝不伪造递增百分比
        if phase == "排队":
            return {
                "active": True, "pct": 5, "elapsed_s": elapsed_s, "eta_s": -1,
                "heartbeat_age_s": hb_age, "alive": alive, "detail": "排队中，即将启动导演分析…",
            }
        # 导演分析（长片分幕可达 90-180s），依据 phase 与目标镜数动态估算，超预估不抖动回 2s
        if "分幕" in phase:
            pct, est_total = 28, 120.0
        elif "导演要求" in phase:
            pct, est_total = 12, 55.0
        elif "第一轮" in phase:
            pct, est_total = 25, 65.0
        elif "第二轮" in phase or "摄影" in phase or "美术" in phase or "镜头" in phase:
            pct, est_total = 58, 85.0
        elif "复核" in phase or "校验" in phase:
            pct, est_total = 82, 95.0
        else:
            pct, est_total = 10, 55.0
        pct = min(94, max(pct, int(min(92, elapsed_s / max(20.0, est_total) * 90))))
        rem_est = est_total - elapsed_s
        eta_s = int(round(rem_est)) if rem_est >= 5 else -1
        return {
            "active": True, "pct": pct, "elapsed_s": elapsed_s, "eta_s": eta_s,
            "heartbeat_age_s": hb_age, "alive": alive, "detail": phase or "正在分析剧本并编写分镜提示词",
        }

    if phase == "keyframes":
        use_comfy = str((cfg or {}).get("keyframe_backend") or "tela").lower() == "comfyui"
        if use_comfy:
            total_items = max(1, len(shots))
            done_items = min(total_items, len(assets.get("keyframes") or []))
            done_elapseds = [float(s["elapsed"]) for s in stages if s.get("stage") == "keyframe" and s.get("status") == "done" and float(s.get("elapsed") or 0) > 0.5]
            per_item = (sum(done_elapseds[-6:]) / len(done_elapseds[-6:])) if done_elapseds else 8.0
            label_kf = "ComfyUI SDXL-LCM 关键帧"
        else:
            total_items = max(1, len(chars) + len(scenes) + len(shots))
            done_items = len(assets.get("characters") or []) + len(assets.get("scenes") or []) + len(assets.get("keyframes") or [])
            done_items = min(done_items, total_items)
            done_elapseds = [float(s["elapsed"]) for s in stages if s.get("stage") in {"character", "scene", "keyframe"} and s.get("status") == "done" and float(s.get("elapsed") or 0) > 1.0]
            per_item = (sum(done_elapseds[-6:]) / len(done_elapseds[-6:])) if done_elapseds else 26.0
            label_kf = "定妆/场景/关键帧"
        rem = max(0, total_items - done_items)
        pct = min(96, max(5, int(round(done_items / total_items * 95))))
        eta_s = int(round(rem * per_item)) if rem > 0 else -1
        return {
            "active": True, "pct": pct, "elapsed_s": elapsed_s, "eta_s": eta_s,
            "heartbeat_age_s": hb_age, "alive": alive,
            "detail": f"{label_kf} {done_items}/{total_items}（实测约 {round(per_item, 1)}s/张）",
        }

    if phase == "clips":
        total_clips = max(1, len(shots))
        done_clips = min(total_clips, len(assets.get("clips") or []))
        done_elapseds = [float(s["elapsed"]) for s in stages if s.get("stage") == "clip" and s.get("status") == "done" and float(s.get("elapsed") or 0) > 0.3]
        per_clip = (sum(done_elapseds[-6:]) / len(done_elapseds[-6:])) if done_elapseds else 28.0
        rem = max(0, total_clips - done_clips)
        pct = min(96, max(6, int(round(done_clips / total_clips * 95))))
        eta_s = int(round(rem * per_clip)) if rem > 0 else -1
        return {
            "active": True, "pct": pct, "elapsed_s": elapsed_s, "eta_s": eta_s,
            "heartbeat_age_s": hb_age, "alive": alive,
            "detail": f"逐镜视频渲染 {done_clips}/{total_clips}（实测均速约 {round(per_clip)}s/镜）",
        }

    # export 阶段：优先使用 production.py 写入的真实子阶段进度与 ETA，绝不再 2s↔1s 抖动！
    sub_pct = state.get("sub_pct")
    sub_eta = state.get("sub_eta_s")
    sub_detail = str(state.get("sub_detail") or "")
    if sub_pct is not None:
        pct = max(5, min(97, int(sub_pct)))
        since_sub = max(0.0, now - float(state.get("sub_updated_at") or updated_at))
        if sub_eta is not None and float(sub_eta) > 0:
            rem_sub = float(sub_eta) - since_sub
            eta_s = int(round(rem_sub)) if rem_sub >= 4 else -1
        else:
            eta_s = -1
        return {
            "active": True, "pct": pct, "elapsed_s": elapsed_s, "eta_s": eta_s,
            "heartbeat_age_s": hb_age, "alive": alive,
            "detail": sub_detail or "正在剪辑拼接、字幕混音、硬件加速封装与质检",
        }
    est_export = max(18.0, 3.0 * max(1, len(shots)))
    pct = min(94, max(12, int(round(min(92, elapsed_s / est_export * 92)))))
    rem_exp = est_export - elapsed_s
    eta_s = int(round(rem_exp)) if rem_exp >= 4 else -1
    return {
        "active": True, "pct": pct, "elapsed_s": elapsed_s, "eta_s": eta_s,
        "heartbeat_age_s": hb_age, "alive": alive, "detail": "正在剪辑拼接、字幕混音、质检与打包 OTIO",
    }


@router.get("/api/studio/{task_id}")
def studio_detail(task_id: str):
    from storyvision.api.app import _read_json, task_detail
    from storyvision.core.director.reference import build_reference_trace
    wd = _studio(task_id)
    plan = _read_json(wd / "input/plan.json")
    if plan and (approval := _read_json(wd / "input/approved.json")):
        plan["bible"] = approval
    detail = task_detail(task_id)
    cfg = _read_json(wd / "input/studio.json") or {}
    music = None
    if cfg.get("music_id"):
        try:
            from storyvision.adapters.crawlers.music import resolve_music
            rec = resolve_music(cfg["music_id"])
            music = {k: rec.get(k) for k in ("music_id", "id", "source", "source_label", "name", "artist",
                                             "album", "duration", "cover", "url", "ext", "bytes")}
        except Exception:
            music = None
    from storyvision.core.pipeline.takes import all_takes, asset_impact

    state = _state(wd)
    return {**state, "plan": plan, "assets": detail["assets"], "stages": detail["stages"],
            "report": detail["report"], "reference_id": cfg.get("reference_id"), "references": cfg.get("references", []),
            "mode": cfg.get("mode", "novel"), "style_route": cfg.get("style_route", "auto"),
            "title": cfg.get("title"),
            "brief": cfg.get("brief"), "notes": cfg.get("notes"),
            "quality": cfg.get("quality"), "profile": cfg.get("profile"),
            "aspect": cfg.get("aspect", "9:16"),
            "render_mode": cfg.get("render_mode", "hybrid"),
            "keyframe_backend": cfg.get("keyframe_backend", "tela"),
            "target_duration_s": cfg.get("target_duration_s"),
            "workflow_preset": cfg.get("workflow_preset", "none"),
            "visual_patches": cfg.get("visual_patches", []),
            "audio": {"audio_mode": cfg.get("audio_mode", "auto"), "music_id": cfg.get("music_id", ""),
                      "music": music},
            "story": (wd / "input/story.txt").read_text("utf-8") if cfg.get("mode") != "prompt" else "",
            "prompt": (wd / "input/story.txt").read_text("utf-8") if cfg.get("mode") == "prompt" else "",
            "clips": _read_json(wd / "logs/clip_sources.json") or {},
            "delivery_gate": (_read_json(wd / "logs/delivery_gate.json")
                              if state["status"] not in {"planning", "running"} else None),
            "takes": all_takes(wd),
            "impact": asset_impact(wd, plan.get("bible") if plan else None),
            "progress": _studio_progress(state, plan, detail, cfg),
            "reference_trace": build_reference_trace((plan or {}).get("reference"))}


@router.get("/api/studio/{task_id}/edit-handoff")
def download_edit_handoff(task_id: str):
    from storyvision.api.app import _read_json
    from storyvision.core.editors.handoff import BUNDLE_NAME

    wd = _studio(task_id).resolve()
    if _state(wd)["status"] not in {"done", "qc_failed"}:
        raise HTTPException(409, "请先完成成片导出")
    report = _read_json(wd / "logs/production_report.json") or {}
    path = (wd / "final" / BUNDLE_NAME).resolve()
    if report.get("edit_bundle") is not True or not path.is_relative_to(wd) or not path.is_file():
        raise HTTPException(404, "此成片没有剪辑工程包")
    return FileResponse(path, media_type="application/zip", filename=f"storyvision-{task_id}-edit.zip",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def _run_stage(wd: Path, stage: str, plan: dict, resume_state: str, take: dict | None = None,
               asset_take: dict | None = None, rerender_shots: list[str] | None = None):
    from storyvision.core.pipeline.production import ProductionOptions, produce
    from storyvision.core.pipeline import takes as take_store
    from storyvision.core.taskstore import TaskStore
    from storyvision.core.director.bible import StoryBible
    from storyvision.core.director.routes import route_context
    from storyvision.core.config import load_config
    cfg = json.loads((wd / "input/studio.json").read_text("utf-8"))
    state_path = wd / "studio_state.json"
    try:
        approved = wd / "input/approved.json"
        story = (wd / "input/story.txt").read_text("utf-8")
        previous = json.loads(approved.read_text("utf-8")) if approved.is_file() else {}
        if stage == "keyframes" and (wd / "tasks.db").is_file() and not take and not asset_take and not rerender_shots:
            old_prompts = {x["shot_id"]: x["image_prompt"] for x in previous.get("shots", [])}
            ts = TaskStore(wd / "tasks.db")
            try:
                with ts.conn:
                    for shot in plan["bible"]["shots"]:
                        sid = shot["shot_id"]
                        if sid in old_prompts and old_prompts[sid] != shot["image_prompt"]:
                            take_store.archive(wd, "shot", sid, reason="修改图片提示词前自动归档")
                            ts.conn.execute("DELETE FROM tasks WHERE task_id=? AND shot_id=? AND stage IN ('keyframe','clip')",
                                            (wd.name, sid))
                            for sub, suffix in (("keyframes", ".png"), ("generated_clips", ".mp4")):
                                (wd / sub / (sid + suffix)).unlink(missing_ok=True)
            finally:
                ts.close()
        _save(approved, plan["bible"])
        bible_path = wd / "input/bible.json"
        if bible_path.exists():
            _save(bible_path, plan["bible"])
        detail = cfg["quality"] == "detail"
        from storyvision.adapters.crawlers.base import CrawlerError
        from storyvision.adapters.crawlers.music import audio_selection
        try:
            audio_cfg = audio_selection(cfg.get("audio_mode", "auto"), cfg.get("music_id", ""))
        except CrawlerError as exc:
            raise RuntimeError(exc.message) from exc
        audio_mode = audio_cfg["audio_mode"]
        shot_seeds = {str(k): int(v) for k, v in (cfg.get("shot_seeds") or {}).items()}
        if take:
            sid = take["shot"]
            take_store.archive(wd, "shot", sid, reason="重做关键帧前自动归档" if take["kind"] == "keyframe" else "重做视频前自动归档")
            shot_seeds[f"{take['kind']}:{sid}"] = int(take["seed"])
            cfg["shot_seeds"] = shot_seeds
            _save(wd / "input/studio.json", cfg)
        if asset_take:
            akind, aid = asset_take["kind"], asset_take["id"]
            take_store.archive(wd, akind, aid, reason=f"重做{'角色定妆' if akind == 'character' else '场景图'}前自动归档")
            shot_seeds[f"{akind}:{aid}"] = int(asset_take["seed"])
            cfg["shot_seeds"] = shot_seeds
            _save(wd / "input/studio.json", cfg)
            ts = TaskStore(wd / "tasks.db")
            try:
                with ts.conn:
                    ts.conn.execute("DELETE FROM tasks WHERE task_id=? AND shot_id=? AND stage=?",
                                    (wd.name, aid, akind))
            finally:
                ts.close()
            subdir = "characters" if akind == "character" else "scenes"
            (wd / subdir / f"{aid}.png").unlink(missing_ok=True)
        if rerender_shots:
            ts = TaskStore(wd / "tasks.db")
            try:
                with ts.conn:
                    for sid in rerender_shots:
                        take_store.archive(wd, "shot", sid, reason="资产更新后定向重绘前自动归档")
                        ts.conn.execute("DELETE FROM tasks WHERE task_id=? AND shot_id=? AND stage IN ('keyframe','clip')",
                                        (wd.name, sid))
                        (wd / "keyframes" / f"{sid}.png").unlink(missing_ok=True)
                        (wd / "generated_clips" / f"{sid}.mp4").unlink(missing_ok=True)
            finally:
                ts.close()
        stage_started = time.time()

        def _stage_progress(substage: str, pct: int, eta_s: float | None, detail_msg: str) -> None:
            now_ts = time.time()
            _save(state_path, {
                "status": "running", "phase": stage, "owner": os.getpid(),
                "started_at": stage_started, "updated_at": now_ts,
                "substage": substage, "sub_pct": pct, "sub_eta_s": eta_s,
                "sub_detail": detail_msg, "sub_updated_at": now_ts,
            })

        aspect = str(cfg.get("aspect") or "9:16").strip()
        use_native_hd = bool(cfg.get("native_hd")) or (detail and cfg.get("profile") in {"1080p", "1440p", "2160p"})
        if aspect == "16:9":
            gen_w, gen_h = (1280, 704) if use_native_hd else ((960, 544) if detail else (864, 480))
        else:
            aspect = "9:16"
            gen_w, gen_h = (704, 1280) if use_native_hd else ((544, 960) if detail else (480, 864))
        private_sources = {}
        prepared_media = wd / "input/production_media_prepared.json"
        media_rows = (json.loads(prepared_media.read_text("utf-8"))["items"]
                      if prepared_media.is_file() else [])
        for media in media_rows:
            if media["role"] == "reference_video":
                private_sources[media["id"]] = media["path"]
        custom_bgm = next((m["path"] for m in media_rows if m["role"] == "music"), "")
        if cfg.get("production_sound") != "uploaded":
            custom_bgm = ""
        for reference in cfg.get("references") or ([{"id": cfg["reference_id"]}] if cfg.get("reference_id") else []):
            rid = str(reference.get("id", ""))
            if re.fullmatch(r"v[a-f0-9]{16}", rid):
                source = _root() / "_references" / rid / "source.video"
                if source.is_file():
                    private_sources[rid] = str(source.resolve())
        opts = ProductionOptions(workdir=wd, task_id=wd.name, reviewed_plan=True,
                                 profile=cfg["profile"], budget_cny=cfg["budget_cny"],
                                 aspect=aspect, target_duration_s=cfg.get("target_duration_s"),
                                 visual_medium=route_context(cfg.get("style_route") or "auto"),
                                 private_reference_sources=private_sources,
                                 local_visual_inputs=[m["condition"] for m in media_rows if m.get("condition")],
                                 palette_guide=bool(cfg.get("palette_guide")),
                                 strict_generated_assets=(wd / "production_job.json").is_file(),
                                 width=gen_w, height=gen_h,
                                 image_steps=9 if detail else 6, video_steps=None,
                                 max_shots=max(12, len((plan.get("bible") or {}).get("shots") or [])),
                                 shot_seeds=shot_seeds,
                                 stop_after=stage if stage != "export" else "", reference_style=plan["reference"],
                                 prompt_only=cfg.get("mode") == "prompt",
                                 enable_audio_director=audio_mode != "original",
                                 bgm_path=custom_bgm or audio_cfg["bgm_path"],
                                 music_dir=str(load_config()["audio"].get("music_dir") or ""),
                                 allow_synth_music=audio_mode not in {"track", "mix"},
                                 render_mode=str(cfg.get("render_mode") or "hybrid"),
                                 keyframe_backend=str(cfg.get("keyframe_backend") or "tela"),
                                 native_hd=use_native_hd,
                                 visual_quality_style=(
                                     str(cfg.get("visual_quality_style"))
                                     if cfg.get("visual_quality_style") not in (None, "", "auto")
                                     else {"animation": "anime_2d", "documentary": "art_film",
                                           "drama": "urban_live", "landscape": "landscape"}.get(cfg.get("style_route"), "auto")
                                 ),
                                 progress_cb=_stage_progress)
        if take:
            sid = take["shot"]
            # Save the previous logical state and invalidate dependencies only for this shot.
            ts = TaskStore(wd / "tasks.db")
            try:
                with ts.conn:
                    ts.conn.execute("DELETE FROM tasks WHERE task_id=? AND shot_id=? AND stage IN (?,?)",
                                    (wd.name, sid, take["kind"], "clip"))
            finally:
                ts.close()
            opts.preview_seed_shot, opts.force_seed = sid, take["seed"]
            if take["kind"] == "keyframe":
                (wd / "keyframes" / f"{sid}.png").unlink(missing_ok=True)
            (wd / "generated_clips" / f"{sid}.mp4").unlink(missing_ok=True)
        from storyvision.api.app import _gpu_lock
        with _gpu_lock:
            report = produce(story, opts, title=StoryBible.model_validate(plan["bible"]).title)
        if asset_take and not rerender_shots and resume_state in {"frames", "clips", "done", "qc_failed"}:
            status = resume_state
        else:
            status = {"keyframes": "frames", "clips": "clips", "export": "done" if report.qc_ok else "qc_failed"}[stage]
        _save(state_path, {"status": status, "warnings": report.errors[:20], "updated": uuid4().hex[:8]})
    except Exception as exc:
        _save(state_path, {"status": resume_state, "error": str(exc)[:1200], "updated": uuid4().hex[:8]})


@router.post("/api/studio/{task_id}/stage", status_code=202)
def advance(task_id: str, body: StageInput):
    from storyvision.api.app import _lock, _read_json, _workers
    from storyvision.core.director.atelier import validate_plan
    from storyvision.core.director.bible import StoryBible
    wd = _studio(task_id)
    if (wd / "production_job.json").is_file():
        raise HTTPException(409, "此项目由素材生成工作台管理")
    with _lock:
        state = _state(wd)["status"]
        if state not in {"keyframes": {"prompts"}, "clips": {"frames"}, "export": {"clips", "qc_failed"}}[body.stage]:
            raise HTTPException(409, "先完成并检查上一阶段")
        plan = _read_json(wd / "input/plan.json")
        approved = _read_json(wd / "input/approved.json")
        bible = StoryBible.model_validate(approved or plan["bible"])
        ids = {s.shot_id for s in bible.shots}
        if not set(body.prompts) <= ids or (body.stage == "export" and body.prompts):
            raise HTTPException(422, "镜头提示词不适用于此阶段")
        for s in bible.shots:
            if change := body.prompts.get(s.shot_id):
                if body.stage == "clips" and s.image_prompt != change.image_prompt:
                    raise HTTPException(409, "修改图片提示词后请先重做该关键帧")
                if not change.image_prompt.strip() or not change.video_prompt.strip():
                    raise HTTPException(422, "提示词不可为空")
                if s.video_prompt != change.video_prompt:
                    s.motion = None
                s.image_prompt, s.video_prompt = change.image_prompt, change.video_prompt
        cfg = _read_json(wd / "input/studio.json") or {}
        if body.audio_mode is not None or body.music_id:
            mode = body.audio_mode if body.audio_mode is not None else cfg.get("audio_mode", "auto")
            mid = body.music_id or cfg.get("music_id", "")
            audio = _resolve_audio(mode, mid)
            cfg["audio_mode"], cfg["music_id"] = audio["audio_mode"], audio["music_id"]
            _save(wd / "input/studio.json", cfg)
        validate_plan(bible, (wd / "input/story.txt").read_text("utf-8"),
                      prompt_only=cfg.get("mode") == "prompt", max_shots=180,
                      target_duration_s=cfg.get("target_duration_s"))
        plan["bible"] = bible.model_dump()
        now = time.time()
        _save(wd / "studio_state.json", {
            "status": "running", "phase": body.stage, "owner": os.getpid(),
            "resume": state, "started_at": now, "updated_at": now,
        })
        _submit(wd / "studio_state.json", _run_stage, wd, body.stage, plan, state)
    return {"status": "running"}


class TakeInput(PromptEdit):
    kind: Literal["keyframe", "clip"]
    seed: int = Field(default=2026, ge=0, le=2147483647)


@router.post("/api/studio/{task_id}/shots/{shot_id}/redo", status_code=202)
def redo(task_id: str, shot_id: str, body: TakeInput):
    from storyvision.api.app import _lock, _read_json, _workers
    wd = _studio(task_id)
    if (wd / "production_job.json").is_file():
        raise HTTPException(409, "此项目由素材生成工作台管理")
    with _lock:
        if _state(wd)["status"] not in {"frames", "clips", "done", "qc_failed"}:
            raise HTTPException(409, "先生成关键帧，或等待当前工序完成")
        plan = _read_json(wd / "input/plan.json")
        plan["bible"] = _read_json(wd / "input/approved.json")
        shot = next((x for x in plan["bible"]["shots"] if x["shot_id"] == shot_id), None)
        if not shot:
            raise HTTPException(404, "镜头不存在")
        if not body.image_prompt.strip() or not body.video_prompt.strip():
            raise HTTPException(422, "提示词不可为空")
        if body.kind == "clip" and body.image_prompt != shot["image_prompt"]:
            raise HTTPException(409, "图片提示词有改动，请先重做关键帧")
        shot.update(image_prompt=body.image_prompt, video_prompt=body.video_prompt)
        # A single-clip redraw before the whole clipping phase is intentionally disabled.
        if body.kind == "clip" and _state(wd)["status"] not in {"clips", "done", "qc_failed"}:
            raise HTTPException(409, "先生成整组片段，再单独重做视频")
        cur = _state(wd)["status"]
        stage = "keyframes" if body.kind == "keyframe" else "clips"
        now = time.time()
        _save(wd / "studio_state.json", {"status": "running", "phase": stage, "owner": os.getpid(),
                                                 "resume": cur, "started_at": now, "updated_at": now})
        _submit(wd / "studio_state.json", _run_stage, wd, stage, plan, cur,
                        {"shot": shot_id, "kind": body.kind, "seed": body.seed})
    return {"status": "running"}


class AssetRedoInput(BaseModel):
    seed: int = Field(default=2026, ge=0, le=2147483647)
    cascade: bool = False
    appearance: str | None = Field(default=None, max_length=600)
    hair: str | None = Field(default=None, max_length=200)
    costume: str | None = Field(default=None, max_length=400)
    description: str | None = Field(default=None, max_length=600)
    lighting: str | None = Field(default=None, max_length=300)
    palette: str | None = Field(default=None, max_length=200)


class ImpactRerenderInput(BaseModel):
    shot_ids: list[str] = Field(default_factory=list, max_length=24)


class TakeRestoreInput(BaseModel):
    kind: Literal["shot", "character", "scene"]
    target: str = Field(min_length=1, max_length=64)
    take_id: str = Field(min_length=1, max_length=64)


@router.post("/api/studio/{task_id}/assets/{kind}/{asset_id}/redo", status_code=202)
def redo_asset(task_id: str, kind: Literal["character", "scene"], asset_id: str, body: AssetRedoInput):
    from storyvision.api.app import _lock, _read_json, _workers
    from storyvision.core.pipeline.takes import asset_impact

    wd = _studio(task_id)
    if (wd / "production_job.json").is_file():
        raise HTTPException(409, "此项目由素材生成工作台管理")
    with _lock:
        cur = _state(wd)["status"]
        if cur not in {"frames", "clips", "done", "qc_failed"}:
            raise HTTPException(409, "请先生成首轮定妆与关键帧，或等待当前工序完成")
        plan = _read_json(wd / "input/plan.json")
        plan["bible"] = _read_json(wd / "input/approved.json") or plan["bible"]
        pool = plan["bible"].get("characters" if kind == "character" else "scenes", [])
        item = next((x for x in pool if x.get("id") == asset_id), None)
        if not item:
            raise HTTPException(404, "资产不存在")
        fields = ("appearance", "hair", "costume") if kind == "character" else ("description", "lighting", "palette")
        for key in fields:
            val = getattr(body, key)
            if val is not None and val.strip():
                item[key] = val.strip()
        impact = asset_impact(wd, plan["bible"])
        rows = impact["characters"] if kind == "character" else impact["scenes"]
        affected = next((r["shots"] for r in rows if r["id"] == asset_id), [])
        cascade_shots = affected if body.cascade else []
        now = time.time()
        _save(wd / "studio_state.json", {
            "status": "running", "phase": "keyframes", "owner": os.getpid(),
            "resume": cur, "started_at": now, "updated_at": now,
        })
        _submit(wd / "studio_state.json", _run_stage, wd, "keyframes", plan, cur, None,
                        {"kind": kind, "id": asset_id, "seed": body.seed}, cascade_shots or None)
    return {"status": "running", "affected_shots": affected, "cascaded": bool(cascade_shots)}


@router.post("/api/studio/{task_id}/impact/rerender", status_code=202)
def rerender_impacted(task_id: str, body: ImpactRerenderInput):
    from storyvision.api.app import _lock, _read_json, _workers
    from storyvision.core.pipeline.takes import asset_impact

    wd = _studio(task_id)
    if (wd / "production_job.json").is_file():
        raise HTTPException(409, "此项目由素材生成工作台管理")
    with _lock:
        cur = _state(wd)["status"]
        if cur not in {"frames", "clips", "done", "qc_failed"}:
            raise HTTPException(409, "请等待当前工序完成")
        plan = _read_json(wd / "input/plan.json")
        plan["bible"] = _read_json(wd / "input/approved.json") or plan["bible"]
        valid_ids = {s["shot_id"] for s in plan["bible"].get("shots", [])}
        impact = asset_impact(wd, plan["bible"])
        targets = [sid for sid in (body.shot_ids or impact["stale_shots"]) if sid in valid_ids]
        if not targets:
            raise HTTPException(409, "当前没有需要重绘的受影响镜头")
        now = time.time()
        _save(wd / "studio_state.json", {
            "status": "running", "phase": "keyframes", "owner": os.getpid(),
            "resume": cur, "started_at": now, "updated_at": now,
        })
        _submit(wd / "studio_state.json", _run_stage, wd, "keyframes", plan, cur, None, None, targets)
    return {"status": "running", "shots": targets}


@router.post("/api/studio/{task_id}/takes/restore")
def restore_take(task_id: str, body: TakeRestoreInput):
    from storyvision.api.app import _lock
    from storyvision.core.pipeline import takes as take_store

    wd = _studio(task_id)
    if (wd / "production_job.json").is_file():
        raise HTTPException(409, "此项目由素材生成工作台管理")
    with _lock:
        cur = _state(wd)["status"]
        if cur not in {"frames", "clips", "done", "qc_failed"}:
            raise HTTPException(409, "请等待当前工序完成再恢复旧版本")
        try:
            result = take_store.restore(wd, body.kind, body.target, body.take_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        next_status = "frames" if result["needs_clip"] else ("clips" if cur in {"done", "qc_failed"} and body.kind == "shot" else cur)
        _save(wd / "studio_state.json", {"status": next_status, "warnings": [], "updated": uuid4().hex[:8]})
    return {**result, "status": next_status}
