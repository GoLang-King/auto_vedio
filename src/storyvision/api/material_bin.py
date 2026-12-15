"""Bounded browser uploads for the local editing library."""
from pathlib import Path
import re
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request

from storyvision.adapters.assets.search import IMAGE, VIDEO

router = APIRouter()
MAX_FILE = 100 * 1024 * 1024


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
    if Path(cleaned).suffix.lower() not in VIDEO | IMAGE:
        raise HTTPException(415, "素材格式不受支持")
    target = path / (uuid4().hex[:8] + "-" + cleaned)
    temp = target.with_suffix(".part")
    if len(list(path.iterdir())) >= 20:
        raise HTTPException(413, "每组最多 20 个素材")
    size = 0
    try:
        with temp.open("xb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_FILE:
                    raise HTTPException(413, "单个素材最多 100 MiB")
                handle.write(chunk)
        if not size:
            raise HTTPException(422, "空文件")
        with temp.open("rb") as handle:
            magic = handle.read(12)
        suffix = target.suffix.lower()
        if suffix in IMAGE:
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
    return {"title": cleaned, "bytes": size}
