"""HTTP endpoints for material sourcing: music, novels, movies and clips."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from storyvision.adapters.crawlers import music as music_mod
from storyvision.adapters.crawlers import novels as novel_mod
from storyvision.adapters.crawlers.base import CrawlerError
from storyvision.adapters.crawlers.runtime import jobs

router = APIRouter(prefix="/api/crawler", tags=["crawler"])

_MUSIC_MEDIA = {
    "mp3": "audio/mpeg", "m4a": "audio/mp4", "mp4": "audio/mp4", "flac": "audio/flac",
    "wav": "audio/wav", "ogg": "audio/ogg", "aac": "audio/aac",
}


class MusicPick(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=300)
    artist: str = Field(default="", max_length=300)
    album: str = Field(default="", max_length=300)
    duration: int = Field(default=0, ge=0, le=1_000_000)
    cover: str = Field(default="", max_length=2000)
    extra: dict[str, Any] = Field(default_factory=dict)


class NovelDownloadBody(BaseModel):
    site: str = Field(min_length=1, max_length=40)
    book_id: str = Field(min_length=1, max_length=120)
    chapter_ids: list[str] = Field(default_factory=list, max_length=5000)
    all: bool = False


class MovieDownloadBody(BaseModel):
    source: str = Field(min_length=1, max_length=40)
    id: str = Field(min_length=1, max_length=300)
    title: str = Field(min_length=1, max_length=300)
    clip_title: str = Field(default="", max_length=300)
    url: str = Field(default="", max_length=2000)
    duration: float = Field(default=0, ge=0)
    uploader: str = Field(default="", max_length=300)
    stream_url: str = Field(default="", max_length=2000)
    play_url: str = Field(default="", max_length=2000)
    play_from: str = Field(default="", max_length=120)
    direct: bool = False
    source_name: str = Field(default="", max_length=120)
    year: str = Field(default="", max_length=12)
    stream_candidates: list[dict[str, Any]] = Field(default_factory=list, max_length=12)
    stream_urls: list[str] = Field(default_factory=list, max_length=12)


class ClipSearchBody(BaseModel):
    movie_job_id: str = Field(default="", max_length=64)
    movie: dict[str, Any] | None = None
    prompt: str = Field(min_length=1, max_length=600)
    limit: int = Field(default=9, ge=1, le=24)


def _sources(raw: list[str]) -> list[str]:
    out: list[str] = []
    for value in raw:
        for part in re.split(r"[,\s]+", value.strip()):
            if part:
                out.append(part)
    return out


@router.get("/status")
def crawler_status() -> dict[str, Any]:
    from storyvision.adapters.crawlers.tools import tool_status
    from storyvision.adapters.crawlers import guard, net as net_mod

    can_movie = True
    try:
        import yt_dlp  # noqa: F401
        ytdlp_version = getattr(__import__("yt_dlp.version", fromlist=["__version__"]), "__version__", "installed")
    except Exception:
        can_movie = False
        ytdlp_version = ""
    guard_state = guard.status()
    return {
        "music": {"providers": list(music_mod.SOURCE_LABELS.items()), "tools": tool_status().get("music")},
        "novels": {"tool": tool_status().get("novel")},
        "movies": {"yt_dlp": ytdlp_version, "available": can_movie,
                   "providers": ["libretv", "archive", "bilibili"]},
        "guard": {
            "status": guard_state.get("status"),
            "last_check": guard_state.get("last_check"),
            "last_error": guard_state.get("last_error"),
        },
        "proxy_pool": net_mod.proxy_pool_status(),
    }


@router.get("/proxy-pool")
def crawler_proxy_pool() -> dict[str, Any]:
    from storyvision.adapters.crawlers import net as net_mod

    return net_mod.proxy_pool_status()


@router.get("/guard/status")
def novel_guard_status() -> dict[str, Any]:
    from storyvision.adapters.crawlers import guard

    return guard.status()


@router.post("/guard/check", status_code=202)
def novel_guard_check() -> dict[str, Any]:
    from storyvision.adapters.crawlers import guard

    started = guard.trigger_check(manual=True)
    return {"started": started, "status": guard.status()}


# ------------------------------------------------------------ visual references


@router.get("/references/search")
def reference_search(request: Request, q: str = Query(min_length=1, max_length=1000),
                     limit: int = Query(default=10, ge=1, le=20)) -> dict:
    from storyvision.adapters.crawlers import visual_refs

    sources = _sources(request.query_params.getlist("sources"))
    return visual_refs.search_visual_refs(q, sources=sources if "sources" in request.query_params else None, limit=limit)


# ------------------------------------------------------------------ music


@router.get("/music/search")
def music_search(request: Request, q: str = Query(min_length=1, max_length=1000), limit: int = Query(default=10, ge=1, le=20)) -> dict:
    sources = _sources(request.query_params.getlist("sources"))
    return music_mod.search_music(q, sources=sources if "sources" in request.query_params else None, limit=limit)


@router.post("/music/download")
def music_download(body: MusicPick) -> dict:
    return music_mod.download_music(body.model_dump())


@router.get("/music/library")
def music_library() -> dict:
    return {"results": music_mod.music_library()}


@router.get("/music/file/{music_id}")
def music_file(music_id: str) -> FileResponse:
    record = music_mod.resolve_music(music_id)
    path = Path(record["path"])
    media_type = _MUSIC_MEDIA.get(str(record.get("ext", "mp3")).lower(), "application/octet-stream")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


# ----------------------------------------------------------------- novels


@router.get("/novels/search")
def novel_search(q: str = Query(min_length=1, max_length=120), limit: int = Query(default=10, ge=1, le=20)) -> dict:
    return novel_mod.search_novels(q, limit=limit)


@router.get("/novels/detail")
def novel_detail(site: str = Query(min_length=1, max_length=40), book_id: str = Query(min_length=1, max_length=120)) -> dict:
    return novel_mod.novel_detail(site, book_id)


@router.post("/novels/download", status_code=202)
def novel_download(body: NovelDownloadBody) -> dict:
    job_id = novel_mod.start_novel_download(
        site=body.site, book_id=body.book_id,
        chapter_ids=body.chapter_ids, all_chapters=body.all,
    )
    return {"job_id": job_id, "kind": "novel_download"}


@router.get("/novels/file/{job_id}")
def novel_file(job_id: str) -> FileResponse:
    path, filename = novel_mod.novel_file(job_id)
    return FileResponse(path, media_type="text/plain; charset=utf-8", filename=filename)


# ----------------------------------------------------------------- movies


@router.get("/movies/search")
def movie_search(q: str = Query(min_length=1, max_length=1000), limit: int = Query(default=8, ge=1, le=16)) -> dict:
    from storyvision.adapters.crawlers import movies

    return movies.search_movies(q, limit=limit)


@router.post("/movies/download", status_code=202)
def movie_download(body: MovieDownloadBody) -> dict:
    from storyvision.adapters.crawlers import movies

    job_id = movies.start_movie_download(body.model_dump())
    return {"job_id": job_id, "kind": "movie_download"}


@router.post("/movies/clips", status_code=202)
def movie_clips(body: ClipSearchBody) -> dict:
    from storyvision.adapters.crawlers import movies

    job_id = movies.start_clip_search(
        movie_job_id=body.movie_job_id.strip(), movie=body.movie,
        prompt=body.prompt.strip(), limit=body.limit,
    )
    return {"job_id": job_id, "kind": "clip_search"}


@router.get("/clips/{clip_id}/file")
def clip_file(clip_id: str, download: int = 0) -> FileResponse:
    from storyvision.adapters.crawlers import movies

    path, meta = movies.clip_file(clip_id)
    headers = {"Cache-Control": "private, max-age=3600"}
    if download:
        return FileResponse(path, media_type="video/mp4", filename=meta.get("filename") or "clip.mp4", headers=headers)
    return FileResponse(path, media_type="video/mp4", headers=headers)


@router.get("/clips/{clip_id}/thumb")
def clip_thumb(clip_id: str) -> FileResponse:
    from storyvision.adapters.crawlers import movies

    path, _ = movies.clip_thumb(clip_id)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


# ------------------------------------------------------------------- jobs


@router.get("/jobs/{job_id}")
def job_detail(job_id: str) -> dict:
    if not re.fullmatch(r"c[a-f0-9]{14}", job_id or ""):
        raise HTTPException(404, "任务不存在")
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "任务不存在或服务已重启")
    job.pop("trace", None)
    return job
