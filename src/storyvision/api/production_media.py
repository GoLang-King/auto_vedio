"""Private intake and derived assets for the independent production workbench."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request

from storyvision.api import studio

router = APIRouter()
Role = Literal["reference_video", "reference_image", "source_image", "source_video", "music"]
_ID = re.compile(r"^[a-z][a-f0-9]{24}$")
_VIDEO = {".mp4": "mov", ".mov": "mov", ".webm": "matroska", ".mkv": "matroska"}
_IMAGE = {".png": "png_pipe", ".jpg": "jpeg_pipe", ".jpeg": "jpeg_pipe"}
_MUSIC = {".mp3": "mp3", ".wav": "wav", ".flac": "flac", ".ogg": "ogg", ".aac": "aac"}
_MIB = 1024 * 1024


def _read(path: Path) -> dict:
    return json.loads(path.read_text("utf-8"))


def _draft(draft_id: str) -> Path:
    if not _ID.fullmatch(draft_id) or not draft_id.startswith("d"):
        raise HTTPException(404, "素材草稿不存在")
    root = studio._root() / "_production_drafts" / draft_id
    if not root.is_dir():
        raise HTTPException(404, "素材草稿不存在")
    return root


def _rows(root: Path) -> list[dict]:
    return [_read(path) for path in sorted(root.glob("a*/asset.json"))]


@router.post("/api/production/drafts", status_code=201)
def create_draft():
    name = "d" + uuid4().hex[:24]
    (studio._root() / "_production_drafts" / name).mkdir(parents=True, mode=0o700)
    return {"draft_id": name}


def _run(args: list[str], seconds: int = 25) -> bytes:
    try:
        out = subprocess.run(args, capture_output=True, timeout=seconds)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise ValueError("媒体检查失败或超时") from exc
    if out.returncode:
        raise ValueError("媒体无法解码")
    return out.stdout


def _probe(path: Path, demux: str, kind: str) -> dict:
    out = _run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-f", demux,
                "-show_entries", "stream=codec_type,width,height:format=duration", "-of", "json", str(path)])
    data = json.loads(out)
    streams = data.get("streams", [])
    if kind == "music":
        if not any(s.get("codec_type") == "audio" for s in streams):
            raise ValueError("文件没有音频流")
    else:
        video = next((s for s in streams if s.get("codec_type") == "video"), {})
        if not all(16 <= video.get(k, 0) <= 4096 for k in ("width", "height")):
            raise ValueError("图像或视频尺寸无效")
    return data


@router.post("/api/production/drafts/{draft_id}/media", status_code=201)
async def upload(draft_id: str, request: Request, role: Role, name: str):
    import fcntl
    root = _draft(draft_id)
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "请上传媒体文件")
    ext = Path(name).suffix.lower()
    allowed = _MUSIC if role == "music" else _VIDEO if role.endswith("_video") else _IMAGE
    if ext not in allowed:
        raise HTTPException(415, "素材扩展名与用途不匹配")
    limit = 150 * _MIB if allowed is _VIDEO else 50 * _MIB if allowed is _MUSIC else 25 * _MIB
    aid = "a" + uuid4().hex[:24]
    handle = (root / ".draft.lock").open("a")
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HTTPException(409, "这一草稿正在接收另一个文件") from exc
        if (root / ".submitted").exists():
            raise HTTPException(409, "已提交的草稿不可更改")
        current = _rows(root)
        if len(current) >= 16:
            raise HTTPException(422, "每个项目最多导入 16 个源文件")
        limit_for_role = 1 if role == "music" else 4 if role.startswith("reference") else 8
        if sum(r["role"] == role for r in current) >= limit_for_role:
            raise HTTPException(422, "该用途文件过多")
        target = root / aid
        target.mkdir(mode=0o700)
        dest = target / ("media" + ext)
        digest = sha256()
        size = 0
        try:
            with dest.open("xb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, "素材超出本地上传上限")
                    digest.update(chunk)
                    out.write(chunk)
            if size == 0:
                raise HTTPException(422, "素材为空")
            try:
                _probe(dest, allowed[ext], role)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            meta = {"id": aid, "name": Path(name).name[:140], "role": role, "file": dest.name,
                    "sha256": digest.hexdigest(), "bytes": size}
            studio._save(target / "asset.json", meta)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
        return meta
    finally:
        handle.close()


def import_draft(wd: Path, draft_id: str) -> list[dict]:
    import fcntl
    if not draft_id:
        return []
    draft = _draft(draft_id)
    with (draft / ".draft.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HTTPException(409, "草稿仍在上传") from exc
        stamp = draft / ".submitted"
        if stamp.is_file() and stamp.read_text("utf-8") != wd.name:
            raise HTTPException(409, "草稿已归属另一项目")
        rows = _rows(draft)
        target = wd / "production_library"
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        for item in rows:
            rel = Path(item["id"]) / item["file"]
            if not (target / rel).is_file():
                (target / rel.parent).mkdir(exist_ok=True, mode=0o700)
                source = draft / rel
                scratch = (target / rel).with_suffix(".part")
                try:
                    shutil.copyfile(source, scratch)
                    scratch.replace(target / rel)
                finally:
                    scratch.unlink(missing_ok=True)
        studio._save(wd / "input/production_library.json", {"items": rows})
        stamp.write_text(wd.name, "utf-8")
        return rows


def library(wd: Path) -> list[dict]:
    path = wd / "input/production_library.json"
    return _read(path)["items"] if path.is_file() else []


def asset_path(wd: Path, row: dict) -> Path:
    return wd / "production_library" / row["id"] / row["file"]


def prepare(wd: Path, role: str, notes: str, previous: dict | None) -> dict | None:
    from storyvision.core.director.reference import analyze_reference, merge_references

    readings = []
    hashes = []
    data = []
    # Stored source images/videos are opt-in content conditions, distinct from
    # style-only uploads, whose frames never leave the local reference analyser.
    for item in library(wd):
        path = asset_path(wd, item)
        aid = item["id"]
        kind = item["role"]
        row = {"id": aid, "role": kind, "path": str(path)}
        if kind == "reference_video":
            folder = path.parent
            meta_file = folder / "analysis.json"
            if not meta_file.is_file():
                meta = analyze_reference(path, folder / "frames", use_vision=False)
                studio._save(meta_file, meta)
            readings.append((aid, _read(meta_file), role))
            hashes.append(item["sha256"])
        elif kind == "reference_image":
            import numpy as np
            raw = _run(["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe",
                        "-i", str(path), "-frames:v", "1", "-vf", "scale=48:48,format=rgb24",
                        "-threads:v", "1", "-f", "rawvideo", "pipe:1"])
            pixels = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
            luma = pixels @ [0.2126, 0.7152, 0.0722]
            quantiles = np.percentile(luma, (10, 50, 90))
            palette = {}
            for key, value in zip(("shadows", "midtones", "highlights"), quantiles):
                nearest = np.argsort(abs(luma - value))[:max(1, len(pixels)//12)]
                palette[key] = "#" + bytes(np.rint(np.median(pixels[nearest], axis=0)).astype("uint8")).hex()
            readings.append((aid, {"mode": "measured", "palette": palette,
                                   "luma_10_50_90": [round(float(x / 255), 3) for x in quantiles],
                                   "chroma": float(np.ptp(pixels, axis=1).mean() / 255)}, role))
        elif kind == "source_video":
            frame = path.parent / "visual.png"
            if not frame.is_file():
                buf = _run(["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-i", str(path),
                            "-map", "0:V:0", "-frames:v", "1", "-vf", "scale=512:512:force_original_aspect_ratio=decrease",
                            "-threads:v", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1"])
                if not buf.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("用户视频没有可用的视觉条件帧")
                pending = frame.with_suffix(".part")
                pending.write_bytes(buf)
                pending.replace(frame)
            row["condition"] = str(frame)
        elif kind == "source_image":
            row["condition"] = str(path)
        data.append(row)
    studio._save(wd / "input/production_media_prepared.json", {"items": data})
    ref = merge_references(readings, notes) if readings else previous
    if ref and readings:
        measured = ref.get("measured") or {}
        if role == "camera":
            for key in ("palette", "luma_10_50_90", "chroma"):
                measured.pop(key, None)
        elif role in {"lighting", "grade"}:
            measured.pop("median_shot_seconds", None)
    if ref and hashes:
        ref["reference_only_sha256"] = sorted(set(ref.get("reference_only_sha256", []) + hashes))
    return ref
