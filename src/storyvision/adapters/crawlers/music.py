"""Music search and authorized downloads backed by go-music-dl.

``go-music-dl`` (guohuiyuan/go-music-dl, 7.5k+ stars) is the primary engine:
NetEase, Bilibili, Soda and a dozen other sources are searched concurrently by
its local Web service. QQ metadata is queried through the public search
endpoint. Platform results without an authorized audio URL remain metadata
only and must be acquired through the source platform or uploaded locally.
"""
from __future__ import annotations

import html
import json
import re
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from .base import CrawlerError, asset_dir, atomic_write_json, clean_text, external_session, extract_url, local_session, read_json
from .tools import ensure_tool, local_get, tool_base

SOURCE_LABELS = {
    "netease": "网易云音乐",
    "qq": "QQ音乐",
    "soda": "汽水音乐",
    "bilibili": "哔哩哔哩",
    "kugou": "酷狗音乐",
    "kuwo": "酷我音乐",
    "migu": "咪咕音乐",
    "qianqian": "千千音乐",
    "fivesing": "5sing",
    "jamendo": "Jamendo",
    "joox": "JOOX",
    "apple": "Apple Music",
    "spotify": "Spotify",
}
DEFAULT_SOURCES = ["netease", "qq", "soda", "bilibili"]
_MUSIC_ID = re.compile(r"^[a-f0-9]{16}$")
_ATTR = re.compile(r"([A-Za-z0-9_-]+)=(?:\"([^\"]*)\"|'([^']*)')")
_CARD = re.compile(r"<li\s+class=\"song-card\"(.*?)>", re.S)
_ERROR = re.compile(r"<div\s+class=\"error-msg\">(.*?)</div>", re.S)
_TAG = re.compile(r"<[^>]+>")


@dataclass
class MusicResult:
    id: str
    source: str
    name: str
    artist: str = ""
    album: str = ""
    duration: int = 0
    cover: str = ""
    page_url: str = ""
    preview_url: str = ""
    extra: dict[str, Any] | None = None

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id, "source": self.source,
            "source_label": SOURCE_LABELS.get(self.source, self.source),
            "name": self.name, "artist": self.artist, "album": self.album,
            "duration": int(self.duration or 0), "cover": self.cover,
            "page_url": self.page_url, "preview_url": self.preview_url,
            "extra": self.extra or {},
        }


def _music_session() -> requests.Session:
    return external_session()


def _parse_extra(raw: str) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _parse_music_html(page: str) -> tuple[list[MusicResult], list[str]]:
    errors = []
    for block in _ERROR.findall(page):
        text = html.unescape(_TAG.sub(" ", block))
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            errors.append(text[:300])
    cards: list[MusicResult] = []
    seen: set[str] = set()
    for raw_attrs in _CARD.findall(page):
        attrs = {(k[5:] if k.startswith("data-") else k): html.unescape(a or b or "")
                 for k, a, b in _ATTR.findall(raw_attrs)}
        ident = attrs.get("id", "").strip()
        source = attrs.get("source", "").strip()
        name = attrs.get("name", "").strip()
        if not ident or not source or not name:
            continue
        key = f"{source}:{ident}"
        if key in seen:
            continue
        seen.add(key)
        try:
            duration = int(float(attrs.get("duration") or 0))
        except ValueError:
            duration = 0
        extra = _parse_extra(attrs.get("extra", ""))
        cards.append(MusicResult(
            id=ident, source=source, name=name,
            artist=attrs.get("artist", "").strip(),
            album=attrs.get("album", "").strip(),
            duration=duration, cover=attrs.get("cover", "").strip(),
            page_url=(attrs.get("page_url", "").strip()
                      or str(extra.get("page_url") or extra.get("webpage_url") or "").strip()),
            preview_url=(attrs.get("preview_url", "").strip()
                         or str(extra.get("preview_url") or extra.get("play_url") or "").strip()),
            extra=extra,
        ))
    return cards, errors


def _music_dl_search(term: str, sources: list[str], limit_per_source: int = 12) -> tuple[list[MusicResult], dict[str, str]]:
    """Query go-music-dl's rendered result page and parse the song cards."""
    ensure_tool("music")
    params: list[tuple[str, str]] = [("q", term), ("type", "song"), ("page", "1")]
    for source in sources:
        params.append(("sources", source))
    url = tool_base("music") + "/search"
    try:
        response = local_session().get(url, params=params, timeout=55)
    except requests.RequestException as exc:
        raise CrawlerError(f"go-music-dl 搜索请求失败：{exc}", status_code=503) from exc
    if response.status_code >= 400:
        raise CrawlerError(f"go-music-dl 返回 HTTP {response.status_code}", status_code=502)
    cards, errors = _parse_music_html(response.text)
    warnings: dict[str, str] = {}
    for message in errors:
        warnings[message] = message
    # Cap per source to keep the list readable; keep original relevance order.
    counts: dict[str, int] = {}
    result: list[MusicResult] = []
    for card in cards:
        counts[card.source] = counts.get(card.source, 0) + 1
        if counts[card.source] <= limit_per_source:
            result.append(card)
    return result, warnings


def _qq_headers() -> dict[str, str]:
    return {"Referer": "https://y.qq.com/", "Origin": "https://y.qq.com"}


def qq_search(query: str, limit: int = 12) -> list[MusicResult]:
    """Public QQ Music search endpoint (the same one used by y.qq.com)."""
    url = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"
    params = {"p": 1, "n": max(1, min(limit, 30)), "w": query, "format": "json", "cr": 1, "new_json": 1}
    try:
        response = _music_session().get(url, params=params, headers=_qq_headers(), timeout=20)
    except requests.RequestException as exc:
        raise CrawlerError(f"QQ音乐搜索请求失败：{exc}", status_code=502) from exc
    if response.status_code != 200:
        raise CrawlerError(f"QQ音乐搜索返回 HTTP {response.status_code}", status_code=502)
    try:
        payload = response.json()
    except ValueError as exc:
        raise CrawlerError("QQ音乐搜索返回了非 JSON 响应", status_code=502) from exc
    if payload.get("code") != 0:
        raise CrawlerError(f"QQ音乐搜索失败：code={payload.get('code')}", status_code=502)
    songs = ((payload.get("data") or {}).get("song") or {}).get("list") or []
    results: list[MusicResult] = []
    for song in songs:
        mid = str(song.get("mid") or song.get("songmid") or "").strip()
        if not mid:
            continue
        album = song.get("album") or {}
        album_mid = str(album.get("mid") or song.get("albummid") or "")
        singers = song.get("singer") or []
        artist = " / ".join(str(s.get("name") or "").strip() for s in singers if isinstance(s, dict) and s.get("name"))
        duration = int(song.get("interval") or 0)
        cover = f"https://y.gtimg.cn/music/photo_new/T002R300x300M000{album_mid}.jpg" if album_mid else ""
        pay = song.get("pay") or {}
        results.append(MusicResult(
            id=mid, source="qq", name=str(song.get("name") or song.get("title") or "").strip(),
            artist=artist, album=str(album.get("name") or song.get("albumname") or "").strip(),
            duration=duration, cover=cover,
            page_url=f"https://y.qq.com/n/ryqq/song/{mid}",
            extra={
                "songmid": mid, "media_mid": (song.get("file") or {}).get("media_mid") or "",
                "songid": song.get("id"), "pay": pay,
                "vip_only": bool(pay.get("pay_play") and not pay.get("time_free")),
            },
        ))
    return results


def search_music(query: str, sources: list[str] | None = None, limit: int = 12) -> dict[str, Any]:
    query = (query or "").strip()
    if not query:
        raise CrawlerError("请输入歌名、歌手或音乐链接", status_code=422)
    requested = [s.strip().lower() for s in (DEFAULT_SOURCES if sources is None else sources) if s and s.strip()]
    if not requested or set(requested) - set(SOURCE_LABELS):
        raise CrawlerError("请选择有效的音乐来源，不会自动跨平台搜索", status_code=422)
    warnings: dict[str, str] = {}
    results: list[MusicResult] = []

    # A direct share link can be pasted here; go-music-dl parses supported URLs itself.
    link = extract_url(query)
    if link:
        from urllib.parse import urlsplit
        host = (urlsplit(link).hostname or "").lower()
        domains = {"netease": ("music.163.com", "163cn.tv"), "qq": ("y.qq.com", "c.y.qq.com"),
                   "soda": ("qishui.douyin.com", "soda.douyin.com"), "bilibili": ("bilibili.com", "b23.tv")}
        platform = next((key for key, values in domains.items() if any(host == d or host.endswith("." + d) for d in values)), None)
        if platform not in requested:
            raise CrawlerError("音乐分享链接的平台未被选中或不受支持", status_code=422)
        cards, warns = _music_dl_search(link, requested)
        warnings.update(warns)
        results.extend(cards)
        if not results:
            raise CrawlerError("未能解析该音乐链接；请确认是平台分享链接，或直接输入歌名搜索", status_code=422)
    else:
        remote_sources = [s for s in requested if s != "qq"]
        if remote_sources:
            for source in remote_sources:
                try:
                    cards, warns = _music_dl_search(query, [source], limit_per_source=limit)
                    warnings.update(warns)
                    results.extend(cards)
                except CrawlerError as exc:
                    warnings[source] = str(exc)
        if "qq" in requested:
            try:
                results.extend(qq_search(query, limit=limit))
            except CrawlerError as exc:
                warnings["QQ音乐"] = str(exc)

    # Group by source in the canonical requested order so the UI feels predictable.
    order = {source: i for i, source in enumerate(requested)}
    results = [r for r in results if r.source in requested]
    results.sort(key=lambda r: (order.get(r.source, 99), 0))
    # de-dupe by source+id and by (name, artist) across mirrored cards
    dedup: list[MusicResult] = []
    seen: set[tuple[str, str]] = set()
    for item in results:
        key = (item.source, item.id)
        if key in seen:
            continue
        seen.add(key)
        dedup.append(item)
    return {
        "query": query,
        "sources": [{"key": s, "label": SOURCE_LABELS.get(s, s),
                     "status": "error" if any(SOURCE_LABELS.get(s, s) in w for w in warnings.values()) else "ok"}
                    for s in requested],
        "results": [r.public() for r in dedup[: limit * max(1, len(requested))]],
        "warnings": list(warnings.values()),
    }


def _sniff_audio_ext(data: bytes, content_type: str, filename: str = "") -> str:
    ctype = (content_type or "").lower()
    if data[:4] == b"fLaC":
        return "flac"
    if data[:4] == b"OggS":
        return "ogg"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "mp3"
    if data[4:8] == b"ftyp" or data[:4] == b"ftyp":
        return "m4a"
    suffix = Path(urllib.parse.urlparse(filename).path).suffix.lower().lstrip(".")
    if suffix in {"mp3", "m4a", "flac", "wav", "ogg", "aac", "mp4"}:
        return suffix
    for candidate in ("flac", "m4a", "mp3", "wav", "ogg"):
        if candidate in ctype:
            return candidate
    return "mp3"


def _validate_audio_bytes(data: bytes, content_type: str) -> None:
    if len(data) < 20_000:
        head = data[:200].decode("utf-8", errors="ignore")
        raise CrawlerError(f"音频下载内容过小（{len(data)} 字节）：{head[:120]}", status_code=502)
    ctype = (content_type or "").lower()
    if "text/html" in ctype or data.lstrip()[:1] == b"<":
        head = data[:200].decode("utf-8", errors="ignore")
        raise CrawlerError(f"音频下载返回了网页而不是音频：{head[:120]}", status_code=502)


def _go_music_download(result: MusicResult) -> tuple[bytes, str, str]:
    params = {
        "id": result.id, "source": result.source, "name": result.name,
        "artist": result.artist, "album": result.album, "cover": result.cover,
        "extra": json.dumps(result.extra or {}, ensure_ascii=False, separators=(",", ":")),
    }
    ensure_tool("music")
    try:
        response = local_session().get(tool_base("music") + "/download", params=params, timeout=90)
    except requests.RequestException as exc:
        raise CrawlerError(f"音乐下载请求失败：{exc}", status_code=502) from exc
    if response.status_code != 200:
        detail = response.text[:200].strip()
        raise CrawlerError(f"下载失败（HTTP {response.status_code}）：{detail}", status_code=422)
    data = response.content
    _validate_audio_bytes(data, response.headers.get("Content-Type", ""))
    ext = _sniff_audio_ext(data, response.headers.get("Content-Type", ""),
                           response.headers.get("Content-Disposition", ""))
    return data, ext, response.headers.get("Content-Type", "")


def _music_id(result: MusicResult) -> str:
    import hashlib

    raw = f"{result.source}|{result.id}|{result.name}|{result.artist}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def download_music(payload: dict[str, Any]) -> dict[str, Any]:
    source = str(payload.get("source") or "").strip().lower()
    ident = str(payload.get("id") or "").strip()
    name = clean_text(payload.get("name"), 300)
    if not source or not ident or not name:
        raise CrawlerError("缺少歌曲来源、ID 或名称", status_code=422)
    source = source if source in SOURCE_LABELS else source
    extra = payload.get("extra") if isinstance(payload.get("extra"), dict) else {}
    result = MusicResult(
        id=ident, source=source, name=name,
        artist=clean_text(payload.get("artist"), 300),
        album=clean_text(payload.get("album"), 300),
        duration=int(payload.get("duration") or 0),
        cover=str(payload.get("cover") or ""), extra=extra,
    )
    music_id = _music_id(result)
    folder = asset_dir("music")
    meta_path = folder / f"{music_id}.json"
    existing = read_json(meta_path)
    if existing:
        file_path = folder / existing.get("filename", "")
        if existing.get("filename") and file_path.is_file() and file_path.stat().st_size > 20_000:
            return {**existing, "cached": True}

    note = ""
    if source == "qq":
        raise CrawlerError(
            "QQ音乐搜索仅提供歌曲信息和官方详情页，不通过匿名取流或会员限制下载。"
            "请在来源平台核验授权后上传本地音频。",
            status_code=422)
    data, ext, ctype = _go_music_download(result)
    if source == "soda" and len(data) < 500_000:
        note = (note + "；" if note else "") + "汽水音乐返回的是试听片段（配置 QISHUI_SIGNER_URL 后可取完整版）"
    filename = f"{music_id}.{ext}"
    target = folder / filename
    tmp = folder / (filename + ".part")
    tmp.write_bytes(data)
    tmp.replace(target)
    record = {
        **result.public(),
        "music_id": music_id,
        "filename": filename,
        "bytes": len(data),
        "ext": ext,
        "content_type": ctype,
        "url": f"/api/crawler/music/file/{music_id}",
        "note": note,
        "downloaded_at": time.time(),
    }
    atomic_write_json(meta_path, record)
    return record


def resolve_music(music_id: str) -> dict[str, Any]:
    music_id = (music_id or "").strip()
    if not _MUSIC_ID.fullmatch(music_id):
        raise CrawlerError("配乐 ID 无效", status_code=422)
    folder = asset_dir("music")
    record = read_json(folder / f"{music_id}.json")
    if not record:
        raise CrawlerError("配乐不存在或已过期，请重新搜索并选用", status_code=404)
    path = folder / record.get("filename", "")
    if not path.is_file() or path.stat().st_size < 20_000:
        raise CrawlerError("配乐文件已丢失，请重新搜索并选用", status_code=404)
    return {**record, "path": str(path)}


def music_library() -> list[dict[str, Any]]:
    folder = asset_dir("music")
    rows = []
    for path in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        record = read_json(path)
        if record and (folder / record.get("filename", "")).is_file():
            rows.append(record)
    return rows[:50]


def music_file(music_id: str) -> Path:
    return Path(resolve_music(music_id)["path"])


def audio_selection(mode: str = "auto", music_id: str = "") -> dict[str, Any]:
    """Validate the audio mode shared by novel2video and AI auto-edit."""
    mode = (mode or "auto").strip().lower()
    if mode not in {"auto", "track", "original", "mix"}:
        raise CrawlerError("配乐模式应为 auto / track / original / mix", status_code=422)
    if mode in {"track", "mix"}:
        if not (music_id or "").strip():
            raise CrawlerError("请先在配乐搜索中选用一首音乐，或切换为“不配乐/自动配乐”", status_code=422)
        record = resolve_music(music_id.strip())
        public = {k: record.get(k) for k in (
            "music_id", "id", "source", "source_label", "name", "artist", "album",
            "duration", "cover", "url", "bytes", "ext", "note", "downloaded_at")}
        return {"audio_mode": mode, "music_id": record["music_id"],
                "bgm_path": record["path"], "music": public}
    return {"audio_mode": mode, "music_id": "", "bgm_path": "", "music": None}
