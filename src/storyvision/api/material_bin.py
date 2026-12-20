"""Bounded browser uploads for the local editing library."""
from pathlib import Path
import re
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from storyvision.adapters.assets.search import IMAGE, VIDEO

router = APIRouter()
MAX_FILE = 100 * 1024 * 1024
SUBTITLE = {".srt", ".vtt"}


def bin_path(bin_id: str) -> Path:
    from storyvision.api.studio import _root
    path = _root() / "_uploads" / bin_id
    if not re.fullmatch(r"b[a-f0-9]{16}", bin_id) or not path.is_dir():
        raise HTTPException(404, "素材组不存在")
    return path


@router.post("/api/media-bins", status_code=201)
def new_bin():
    from storyvision.api.studio import _root
    bid = "b" + uuid4().hex[:16]
    (_root() / "_uploads" / bid).mkdir(parents=True, mode=0o700)
    return {"bin_id": bid}


@router.post("/api/media-bins/{bin_id}", status_code=201)
async def add_media(bin_id: str, request: Request, name: str):
    path = bin_path(bin_id)
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "请从素材面板上传")
    cleaned = re.sub(r"[^\w .-]", "_", Path(name).name)[:130].lstrip(". ")
    suffix = Path(cleaned).suffix.lower()
    if suffix not in VIDEO | IMAGE | SUBTITLE:
        raise HTTPException(415, "素材格式不受支持")
    target = path / (uuid4().hex[:8] + "-" + cleaned)
    temp = target.with_suffix(".part")
    if len(list(path.iterdir())) >= 24:
        raise HTTPException(413, "每组最多 24 个文件")
    size = 0
    limit = 5 * 1024 * 1024 if suffix in SUBTITLE else MAX_FILE
    try:
        with temp.open("xb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, "字幕最多 5 MiB，音视频素材最多 100 MiB")
                handle.write(chunk)
        if not size:
            raise HTTPException(422, "空文件")
        with temp.open("rb") as handle:
            magic = handle.read(16)
        if suffix in SUBTITLE:
            try:
                temp.read_text("utf-8")
                ok = True
            except UnicodeDecodeError:
                ok = False
        elif suffix in IMAGE:
            ok = (magic.startswith(b"\xff\xd8\xff") if suffix in {".jpg", ".jpeg"}
                  else magic.startswith(b"\x89PNG\r\n\x1a\n") if suffix == ".png"
                  else magic[:4] == b"RIFF" and magic[8:12] == b"WEBP")
        else:
            ok = (magic[4:8] in {b"ftyp", b"moov", b"wide", b"mdat", b"free"} if suffix in {".mov", ".mp4"}
                  else magic.startswith(b"OggS") if suffix == ".ogv"
                  else magic.startswith(bytes.fromhex("1a45dfa3")))
        if not ok:
            raise HTTPException(415, "文件内容与扩展名不符")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return {"title": cleaned, "file": target.name, "bytes": size}


class SegmentIndexInput(BaseModel):
    subtitle_text: str = Field(default="", max_length=200000)
    whole_shots: bool = False
    reference_ids: list[str] = Field(default_factory=list, max_length=4)
    topic: str = Field(default="", max_length=100)


def _reference_analyses(ref_ids: list[str]) -> list[dict]:
    import json
    from storyvision.api.studio import _root

    out: list[dict] = []
    for rid in ref_ids[:4]:
        if not re.fullmatch(r"v[a-f0-9]{16}", str(rid)):
            continue
        p = _root() / "_references" / rid / "analysis.json"
        if p.is_file():
            try:
                out.append(json.loads(p.read_text("utf-8")))
            except Exception:
                pass
    return out


@router.post("/api/media-bins/{bin_id}/segments")
def media_bin_segments(bin_id: str, body: SegmentIndexInput | None = None):
    """提取上传视频的字幕或声音停顿候选片段，结合参考片节奏自动返回默认入出点与 SRT 文本。"""
    import statistics
    from storyvision.core.pipeline.transcript_index import index_media_segments, segments_to_srt

    path = bin_path(bin_id)
    text = body.subtitle_text if body else ""
    topic = body.topic if body else ""
    analyses = _reference_analyses(body.reference_ids if body else [])
    cuts = [float(a["median_shot_seconds"]) for a in analyses if a.get("median_shot_seconds")]
    target_shot_s = round(statistics.median(cuts), 2) if cuts else None
    items = index_media_segments(path, subtitle_text=text, target_shot_s=target_shot_s, topic=topic,
                                 whole_shots=body.whole_shots if body else False)
    return {
        "bin_id": bin_id,
        "items": items,
        "default_srt": "" if body and body.whole_shots else segments_to_srt(items),
        "reference_step_s": target_shot_s,
    }


class DefaultRefSegmentsInput(BaseModel):
    reference_ids: list[str] = Field(default_factory=list, max_length=4)
    topic: str = Field(default="", max_length=100)


@router.post("/api/material-sources/default-segments")
def default_segments_for_refs(body: DefaultRefSegmentsInput):
    """当用户先选了视觉参考片尚未上传素材时，依据参考片节奏自动生成默认 SRT 时间线建议。"""
    from storyvision.core.pipeline.transcript_index import default_srt_from_references

    analyses = _reference_analyses(body.reference_ids)
    if not analyses:
        raise HTTPException(422, "请先分析至少 1 段参考视频")
    return default_srt_from_references(analyses, topic=body.topic)


@router.get("/api/material-sources/platform-search")
def platform_edit_search(q: str, sources: str = "bilibili,douyin", limit: int = 10):
    """搜索抖音、B站等平台上别人已剪辑好的视频，用于去水印拆镜与二次拼装。"""
    from storyvision.core.pipeline.shot_splitter import search_platform_edits

    src_list = [s.strip() for s in (sources or "").split(",") if s.strip()]
    return search_platform_edits(q, sources=src_list, limit=limit)


class PlatformImportInput(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    source: str = Field(default="", max_length=40)
    title: str = Field(default="", max_length=200)
    bin_id: str = Field(default="", max_length=32)
    dewatermark: bool = True
    max_shots: int = Field(default=6, ge=2, le=12)


@router.post("/api/material-sources/platform-import")
def platform_edit_import(body: PlatformImportInput):
    """下载平台他人剪辑视频 → 强制去水印 → 自动拆镜写入 media_bin → 返回独立镜头清单与默认选段。"""
    from storyvision.api.studio import _root
    from storyvision.core.pipeline.shot_splitter import import_platform_video_and_split
    from storyvision.core.pipeline.transcript_index import index_media_segments, segments_to_srt

    if body.bin_id:
        bdir = bin_path(body.bin_id)
        bid = body.bin_id
    else:
        bid = "b" + uuid4().hex[:16]
        bdir = _root() / "_uploads" / bid
        bdir.mkdir(parents=True, mode=0o700)
    try:
        split_res = import_platform_video_and_split(
            body.url, bdir, source=body.source, title=body.title,
            dewatermark=body.dewatermark, max_shots=body.max_shots,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    items = index_media_segments(bdir, topic=body.title[:40])
    return {
        "bin_id": bid,
        **split_res,
        "segment_items": items,
        "default_srt": segments_to_srt(items),
    }


@router.get("/api/media-bins/{bin_id}/thumb/{name}")
def media_bin_thumb(bin_id: str, name: str):
    """安全访问拆镜生成的单镜缩略图。"""
    from fastapi.responses import FileResponse

    if not re.fullmatch(r"[A-Za-z0-9\u4e00-\u9fff._-]{1,160}\.jpg", name):
        raise HTTPException(404, "缩略图不存在")
    bdir = bin_path(bin_id).resolve()
    target = (bdir / "_thumbs" / name).resolve()
    if not target.is_relative_to(bdir) or not target.is_file():
        raise HTTPException(404, "缩略图不存在")
    return FileResponse(target, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"})
