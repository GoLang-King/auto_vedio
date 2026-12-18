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


@router.post("/api/media-bins/{bin_id}/segments")
def media_bin_segments(bin_id: str, body: SegmentIndexInput | None = None):
    """提取上传视频的字幕或声音停顿候选片段，供勾选与手调入出点。"""
    from storyvision.core.pipeline.transcript_index import index_media_segments

    path = bin_path(bin_id)
    text = body.subtitle_text if body else ""
    return {"bin_id": bin_id, "items": index_media_segments(path, subtitle_text=text)}
