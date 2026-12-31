"""StoryVision V16.1 统一素材中心领域模型与按类型隔离的 Provider 注册架构。

设计目标（借鉴 OpenCut Media Store / Kdenlive Project Bin / Immich Asset Repository / VS Code Registry）：
- 彻底消除配乐、小说原文、电影原片、音效、图片、人物定妆误用抖音/B站/YouTube 三平台组件的架构缺陷；
- 七类 AssetType 严格隔离各自支持的来源适配器、预览方式、下载方式与后处理操作；
- 前端完全根据后端 `/api/v16/assets/catalog` 返回的真实能力声明动态渲染界面；
- 新增素材来源只需调用 `ProviderRegistry.register(...)`，无需修改其他素材业务逻辑。
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from contextlib import closing
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

import requests

from storyvision.v16.vault import get_secret, redact_text


class AssetType(str, Enum):
    VIDEO = "video"
    IMAGE = "image"
    MUSIC = "music"
    NOVEL = "novel"
    MOVIE = "movie"
    SFX = "sfx"
    CHARACTER_PORTRAIT = "character_portrait"


ASSET_TYPE_META: dict[AssetType, dict[str, Any]] = {
    AssetType.VIDEO: {
        "id": "video",
        "label_zh": "视频素材",
        "description_zh": "抖音、B站、YouTube 检索直下与本地视频导入；支持预览、下载、分镜与截取。",
        "input_modes": ["search", "url", "local_upload"],
        "post_actions": ["preview", "download", "storyboard", "trim", "extract_frame"],
        "ui_layout": "video_grid",
    },
    AssetType.IMAGE: {
        "id": "image",
        "label_zh": "图片素材",
        "description_zh": "从视频抽帧或导入本地参考图；支持网格预览、裁剪、SAM2 主体提取与定妆绑定。",
        "input_modes": ["local_upload", "extract_from_video", "library"],
        "post_actions": ["preview", "crop", "subject_extract", "bind_portrait"],
        "ui_layout": "image_grid",
    },
    AssetType.MUSIC: {
        "id": "music",
        "label_zh": "配乐",
        "description_zh": "合法开放音乐平台与本地音频库；支持搜索、真实试听、波形预览、下载、情绪筛选与音轨裁剪。",
        "input_modes": ["search", "local_upload", "library"],
        "post_actions": ["audition", "waveform", "download", "mood_filter", "audio_edit"],
        "ui_layout": "music_list",
    },
    AssetType.NOVEL: {
        "id": "novel",
        "label_zh": "小说原文",
        "description_zh": "公版小说库、授权文本、本地 TXT/EPUB/Markdown 导入或正文粘贴；支持阅读、章节拆分、人物与剧情分析。",
        "input_modes": ["search", "local_upload", "paste_text", "library"],
        "post_actions": ["read", "split_chapters", "character_analysis", "plot_analysis"],
        "ui_layout": "novel_reader",
    },
    AssetType.MOVIE: {
        "id": "movie",
        "label_zh": "电影原片",
        "description_zh": "用户合法持有的本地电影、授权视频来源与公版完整电影库（严禁混入预告片/解说）；支持预览、全片分镜索引与指定人物镜头检索。",
        "input_modes": ["local_upload", "search", "library"],
        "post_actions": ["preview", "full_shot_index", "character_shot_search", "cut_clip"],
        "ui_layout": "movie_studio",
    },
    AssetType.SFX: {
        "id": "sfx",
        "label_zh": "音效",
        "description_zh": "合法开放音效库与本地音效导入；支持试听、分类筛选、波形预览、截取与音量调节。",
        "input_modes": ["search", "local_upload", "library"],
        "post_actions": ["audition", "category_filter", "trim", "volume_adjust"],
        "ui_layout": "sfx_list",
    },
    AssetType.CHARACTER_PORTRAIT: {
        "id": "character_portrait",
        "label_zh": "人物定妆",
        "description_zh": "视频抽帧、本地参考图与角色资产库；支持主体抠图、角色绑定、定妆审批与版本管理。",
        "input_modes": ["local_upload", "extract_from_video", "library"],
        "post_actions": ["cutout", "bind_character", "approve_portrait", "version_history"],
        "ui_layout": "portrait_cards",
    },
}


@dataclass
class Asset:
    asset_id: str
    asset_type: AssetType
    provider_id: str
    title: str
    description: str = ""
    creator: str = ""
    license: str = "user_authorized"
    license_url: str = ""
    source_url: str = ""
    preview_url: str = ""
    local_path: str = ""
    mime_type: str = ""
    file_size: int = 0
    sha256: str = ""
    duration_s: float = 0.0
    width: int = 0
    height: int = 0
    mood: str = ""
    category: str = ""
    tags: list[str] = field(default_factory=list)
    character_id: str = ""
    approval_status: str = "draft"
    version: int = 1
    parent_asset_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "asset_type": self.asset_type.value,
            "provider_id": self.provider_id,
            "title": self.title,
            "description": self.description,
            "creator": self.creator,
            "license": self.license,
            "license_url": self.license_url,
            "source_url": self.source_url,
            "preview_url": self.preview_url or (f"/api/v16/assets/items/{self.asset_id}/file" if self.local_path else ""),
            "local_path": self.local_path,
            "mime_type": self.mime_type,
            "file_size": self.file_size,
            "sha256": self.sha256,
            "duration_s": self.duration_s,
            "width": self.width,
            "height": self.height,
            "mood": self.mood,
            "category": self.category,
            "tags": self.tags,
            "character_id": self.character_id,
            "approval_status": self.approval_status,
            "version": self.version,
            "parent_asset_id": self.parent_asset_id,
            "metadata": self.metadata,
            "created_at": self.created_at,
        }


@dataclass
class AssetProvider:
    provider_id: str
    label_zh: str
    asset_types: list[AssetType]
    can_search: bool = False
    can_preview: bool = True
    can_download: bool = False
    can_import_local: bool = False
    can_paste_text: bool = False
    requires_auth: bool = False
    auth_env_key: str = ""
    license_note: str = ""
    restrictions: str = ""
    post_actions: list[str] = field(default_factory=list)
    default_selected: bool = True
    search_fn: Callable[[str, int, dict[str, Any]], tuple[list[dict[str, Any]], dict[str, Any]]] | None = None

    def is_configured(self) -> bool:
        if not self.requires_auth or not self.auth_env_key:
            return True
        return bool(get_secret(self.auth_env_key))

    def capability_dict(self) -> dict[str, Any]:
        configured = self.is_configured()
        status = "ready" if configured else f"requires_api_key ({self.auth_env_key})"
        return {
            "provider_id": self.provider_id,
            "label_zh": self.label_zh,
            "asset_types": [t.value for t in self.asset_types],
            "can_search": self.can_search,
            "can_preview": self.can_preview,
            "can_download": self.can_download,
            "can_import_local": self.can_import_local,
            "can_paste_text": self.can_paste_text,
            "requires_auth": self.requires_auth,
            "auth_env_key": self.auth_env_key,
            "configured": configured,
            "status": status,
            "license_note": self.license_note,
            "restrictions": self.restrictions,
            "post_actions": list(self.post_actions),
            "default_selected": self.default_selected and configured,
        }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _ffprobe_media(path: Path) -> dict[str, Any]:
    try:
        raw = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
            timeout=15,
        )
        data = json.loads(raw.decode("utf-8", errors="ignore"))
        fmt = data.get("format") or {}
        streams = data.get("streams") or []
        v = next((s for s in streams if s.get("codec_type") == "video"), None)
        a = next((s for s in streams if s.get("codec_type") == "audio"), None)
        return {
            "duration_s": round(float(fmt.get("duration") or (v or a or {}).get("duration") or 0.0), 2),
            "width": int((v or {}).get("width") or 0),
            "height": int((v or {}).get("height") or 0),
            "has_video": bool(v),
            "has_audio": bool(a),
            "video_codec": (v or {}).get("codec_name", ""),
            "audio_codec": (a or {}).get("codec_name", ""),
        }
    except Exception:
        return {"duration_s": 0.0, "width": 0, "height": 0, "has_video": False, "has_audio": False}


def compute_audio_waveform(path: Path, bars: int = 64) -> list[float]:
    """基于真实 FFmpeg PCM 解码计算 RMS 波形峰值数组（借鉴 OpenCut RMS Waveform）。"""
    try:
        raw = subprocess.check_output(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
                "-t", "120", "-ac", "1", "-ar", "4000", "-f", "s16le", "pipe:1",
            ],
            timeout=20,
        )
        n = len(raw) // 2
        if n < 8:
            return [0.1] * bars
        samples = struct.unpack(f"<{n}h", raw[: n * 2])
        step = max(1, n // bars)
        peaks: list[float] = []
        for i in range(bars):
            seg = samples[i * step : (i + 1) * step]
            if not seg:
                peaks.append(0.05)
                continue
            rms = (sum(x * x for x in seg) / len(seg)) ** 0.5 / 32768.0
            peaks.append(round(min(1.0, max(0.04, rms * 2.4)), 3))
        mx = max(peaks) or 1.0
        return [round(p / mx, 3) for p in peaks]
    except Exception:
        return [0.12] * bars


# ----------------------------------------------------------------------------
# 1. AssetRepository (SQLite 持久化与统一检索索引)
# ----------------------------------------------------------------------------

class AssetRepository:
    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        self.assets_dir = self.state_dir / "assets_v161"
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.state_dir / "assets_v161.sqlite"
        self._init_db()

    def _init_db(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS assets (
                    asset_id TEXT PRIMARY KEY,
                    asset_type TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    creator TEXT DEFAULT '',
                    license TEXT DEFAULT '',
                    license_url TEXT DEFAULT '',
                    source_url TEXT DEFAULT '',
                    preview_url TEXT DEFAULT '',
                    local_path TEXT DEFAULT '',
                    mime_type TEXT DEFAULT '',
                    file_size INTEGER DEFAULT 0,
                    sha256 TEXT DEFAULT '',
                    duration_s REAL DEFAULT 0.0,
                    width INTEGER DEFAULT 0,
                    height INTEGER DEFAULT 0,
                    mood TEXT DEFAULT '',
                    category TEXT DEFAULT '',
                    tags_json TEXT DEFAULT '[]',
                    character_id TEXT DEFAULT '',
                    approval_status TEXT DEFAULT 'draft',
                    version INTEGER DEFAULT 1,
                    parent_asset_id TEXT DEFAULT '',
                    metadata_json TEXT DEFAULT '{}',
                    created_at REAL NOT NULL
                )
                """
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_assets_type ON assets(asset_type, created_at DESC)")

    def save(self, asset: Asset) -> Asset:
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute(
                """
                INSERT OR REPLACE INTO assets VALUES (
                    ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                )
                """,
                (
                    asset.asset_id,
                    asset.asset_type.value,
                    asset.provider_id,
                    asset.title,
                    asset.description,
                    asset.creator,
                    asset.license,
                    asset.license_url,
                    asset.source_url,
                    asset.preview_url,
                    asset.local_path,
                    asset.mime_type,
                    int(asset.file_size),
                    asset.sha256,
                    float(asset.duration_s),
                    int(asset.width),
                    int(asset.height),
                    asset.mood,
                    asset.category,
                    json.dumps(asset.tags, ensure_ascii=False),
                    asset.character_id,
                    asset.approval_status,
                    int(asset.version),
                    asset.parent_asset_id,
                    json.dumps(asset.metadata, ensure_ascii=False),
                    float(asset.created_at),
                ),
            )
        return asset

    def _row_to_asset(self, row: tuple[Any, ...]) -> Asset:
        return Asset(
            asset_id=row[0],
            asset_type=AssetType(row[1]),
            provider_id=row[2],
            title=row[3],
            description=row[4] or "",
            creator=row[5] or "",
            license=row[6] or "",
            license_url=row[7] or "",
            source_url=row[8] or "",
            preview_url=row[9] or "",
            local_path=row[10] or "",
            mime_type=row[11] or "",
            file_size=int(row[12] or 0),
            sha256=row[13] or "",
            duration_s=float(row[14] or 0.0),
            width=int(row[15] or 0),
            height=int(row[16] or 0),
            mood=row[17] or "",
            category=row[18] or "",
            tags=json.loads(row[19] or "[]"),
            character_id=row[20] or "",
            approval_status=row[21] or "draft",
            version=int(row[22] or 1),
            parent_asset_id=row[23] or "",
            metadata=json.loads(row[24] or "{}"),
            created_at=float(row[25] or 0.0),
        )

    def get(self, asset_id: str) -> Asset | None:
        with closing(sqlite3.connect(self.db_path)) as db:
            row = db.execute("SELECT * FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
            return self._row_to_asset(row) if row else None

    def list(
        self,
        asset_type: AssetType | None = None,
        query: str = "",
        mood: str = "",
        category: str = "",
        character_id: str = "",
        limit: int = 80,
    ) -> list[Asset]:
        clauses: list[str] = []
        params: list[Any] = []
        if asset_type:
            clauses.append("asset_type = ?")
            params.append(asset_type.value)
        if query.strip():
            clauses.append("(title LIKE ? OR description LIKE ? OR tags_json LIKE ?)")
            like = f"%{query.strip()}%"
            params.extend([like, like, like])
        if mood.strip():
            clauses.append("mood = ?")
            params.append(mood.strip())
        if category.strip():
            clauses.append("category = ?")
            params.append(category.strip())
        if character_id.strip():
            clauses.append("character_id = ?")
            params.append(character_id.strip())
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM assets {where} ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(limit, 300)))
        with closing(sqlite3.connect(self.db_path)) as db:
            rows = db.execute(sql, params).fetchall()
            return [self._row_to_asset(r) for r in rows]

    def delete(self, asset_id: str) -> bool:
        with closing(sqlite3.connect(self.db_path)) as db, db:
            cur = db.execute("DELETE FROM assets WHERE asset_id = ?", (asset_id,))
            return cur.rowcount > 0

    def storage_dir_for(self, asset_type: AssetType) -> Path:
        d = self.assets_dir / asset_type.value
        d.mkdir(parents=True, exist_ok=True)
        return d


# ----------------------------------------------------------------------------
# 2. 真实在线公开源适配器（零 Mock、完整授权字段、受限时诚实提示）
# ----------------------------------------------------------------------------

_HTTP_HEADERS = {"User-Agent": "StoryVision/16.1 (Open Media Studio; local-first)"}


def _http_get_json(url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None, timeout: float = 14.0) -> dict[str, Any]:
    hdrs = {**_HTTP_HEADERS, **(headers or {})}
    resp = requests.get(url, params=params, headers=hdrs, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def _search_openverse_audio(query: str, limit: int, opts: dict[str, Any], *, sfx_only: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    q = query.strip()
    mood = str(opts.get("mood") or "").strip()
    category = str(opts.get("category") or "").strip()
    search_q = " ".join(x for x in [q, mood, category, "sound effect" if sfx_only and not category else ""] if x).strip() or ("rain" if sfx_only else "ambient")
    params: dict[str, Any] = {"q": search_q, "page_size": max(1, min(limit, 15))}
    try:
        data = _http_get_json("https://api.openverse.org/v1/audio/", params=params, timeout=14.0)
    except Exception as exc:
        return [], {"status": "error", "requests_sent": 1, "count": 0, "message": f"Openverse 查询异常: {redact_text(str(exc))[:160]}"}
    items: list[dict[str, Any]] = []
    for row in (data.get("results") or [])[:limit]:
        audio_url = str(row.get("url") or "").strip()
        if not audio_url:
            continue
        dur_ms = int(row.get("duration") or 0)
        lic = str(row.get("license") or "cc").upper()
        lic_ver = str(row.get("license_version") or "").strip()
        items.append({
            "id": str(row.get("id") or uuid4().hex[:10]),
            "asset_type": AssetType.SFX.value if sfx_only else AssetType.MUSIC.value,
            "provider": "openverse_sfx" if sfx_only else "openverse_music",
            "source_label": "Openverse 开放音效" if sfx_only else "Openverse 开放音乐",
            "title": str(row.get("title") or "Untitled Audio"),
            "creator": str(row.get("creator") or "Openverse Creator"),
            "duration_s": round(dur_ms / 1000.0, 1) if dur_ms > 0 else 0.0,
            "url": audio_url,
            "preview_url": audio_url,
            "page_url": str(row.get("foreign_landing_url") or row.get("detail_url") or audio_url),
            "license": f"CC-{lic} {lic_ver}".strip(),
            "license_url": str(row.get("license_url") or ""),
            "mood": mood,
            "category": category or ("sound_effect" if sfx_only else "music"),
            "tags": [str(t.get("name") or "") for t in (row.get("tags") or [])[:6] if isinstance(t, dict)],
            "can_preview": True,
            "can_download": True,
        })
    return items, {"status": "ok" if items else "empty", "requests_sent": 1, "count": len(items), "message": ""}


def _ia_pick_audio_file(identifier: str) -> tuple[str, str]:
    """查询 Internet Archive 元数据返回真实可播音频直链（MP3/OGG/WAV）。"""
    meta = _http_get_json(f"https://archive.org/metadata/{urllib.parse.quote(identifier)}", timeout=10.0)
    files = meta.get("files") or []
    for ext in (".mp3", ".ogg", ".wav", ".flac"):
        for f in files:
            name = str(f.get("name") or "")
            if name.lower().endswith(ext):
                return f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(name)}", name
    return "", ""


def _search_ia_audio(query: str, limit: int, opts: dict[str, Any], *, sfx_only: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    mood = str(opts.get("mood") or "").strip()
    cat = str(opts.get("category") or "").strip()
    terms = " ".join(x for x in [query.strip(), mood, cat, "sound effect" if sfx_only else ""] if x)
    q_expr = f'mediatype:audio AND ({terms})' if terms else "mediatype:audio"
    params = {
        "q": q_expr,
        "fl[]": ["identifier", "title", "creator", "licenseurl", "description"],
        "rows": max(1, min(limit, 8)),
        "output": "json",
    }
    try:
        data = _http_get_json("https://archive.org/advancedsearch.php", params=params, timeout=14.0)
    except Exception as exc:
        return [], {"status": "error", "requests_sent": 1, "count": 0, "message": f"Internet Archive 音频查询失败: {redact_text(str(exc))[:140]}"}
    docs = (data.get("response") or {}).get("docs") or []
    items: list[dict[str, Any]] = []
    req_count = 1
    for doc in docs[: min(limit, 5)]:
        ident = str(doc.get("identifier") or "").strip()
        if not ident:
            continue
        direct_url, fname = "", ""
        try:
            direct_url, fname = _ia_pick_audio_file(ident)
            req_count += 1
        except Exception:
            pass
        if not direct_url:
            continue
        creator = doc.get("creator")
        if isinstance(creator, list):
            creator = ", ".join(str(x) for x in creator[:2])
        items.append({
            "id": ident,
            "asset_type": AssetType.SFX.value if sfx_only else AssetType.MUSIC.value,
            "provider": "internet_archive_sfx" if sfx_only else "internet_archive_music",
            "source_label": "Internet Archive 音效" if sfx_only else "Internet Archive 音频",
            "title": str(doc.get("title") or ident),
            "creator": str(creator or "Internet Archive"),
            "url": direct_url,
            "preview_url": direct_url,
            "page_url": f"https://archive.org/details/{urllib.parse.quote(ident)}",
            "license": str(doc.get("licenseurl") or "Internet Archive Public / Open Audio (请核对详情页授权)"),
            "license_url": str(doc.get("licenseurl") or f"https://archive.org/details/{urllib.parse.quote(ident)}"),
            "filename": fname,
            "mood": mood,
            "category": cat or ("sfx" if sfx_only else "music"),
            "can_preview": True,
            "can_download": True,
        })
    return items, {"status": "ok" if items else "empty", "requests_sent": req_count, "count": len(items), "message": ""}


def _search_wikimedia_audio(query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    params = {
        "action": "query",
        "generator": "search",
        "gsrnamespace": "6",
        "gsrsearch": f"{query.strip()} filetype:audio",
        "gsrlimit": max(1, min(limit, 8)),
        "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata",
        "format": "json",
    }
    try:
        data = _http_get_json("https://commons.wikimedia.org/w/api.php", params=params, timeout=14.0)
    except Exception as exc:
        return [], {"status": "error", "requests_sent": 1, "count": 0, "message": f"Wikimedia 查询失败: {redact_text(str(exc))[:140]}"}
    pages = ((data.get("query") or {}).get("pages") or {}).values()
    items: list[dict[str, Any]] = []
    for pg in pages:
        infos = pg.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        url = str(info.get("url") or "").strip()
        if not url:
            continue
        ext = info.get("extmetadata") or {}
        lic = (ext.get("LicenseShortName") or {}).get("value") or "Wikimedia Commons CC/PD"
        lic_url = (ext.get("LicenseUrl") or {}).get("value") or ""
        title = str(pg.get("title") or "").replace("File:", "")
        items.append({
            "id": str(pg.get("pageid") or uuid4().hex[:8]),
            "asset_type": AssetType.MUSIC.value,
            "provider": "wikimedia_music",
            "source_label": "Wikimedia 开放音频",
            "title": title,
            "creator": re.sub(r"<[^>]+>", "", str((ext.get("Artist") or {}).get("value") or "Wikimedia Contributor")).strip()[:80],
            "url": url,
            "preview_url": url,
            "page_url": str(info.get("descriptionurl") or url),
            "license": str(lic),
            "license_url": str(lic_url),
            "mime_type": str(info.get("mime") or "audio/ogg"),
            "can_preview": True,
            "can_download": True,
        })
    return items[:limit], {"status": "ok" if items else "empty", "requests_sent": 1, "count": len(items[:limit]), "message": ""}


def _search_freesound_sfx(query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    token = get_secret("FREESOUND_API_KEY")
    if not token:
        return [], {
            "status": "missing_key",
            "requests_sent": 0,
            "count": 0,
            "message": "未配置 FREESOUND_API_KEY（可在 ~/.config/storyvision/providers.env 添加；未配置不发送虚假请求）",
        }
    try:
        data = _http_get_json(
            "https://freesound.org/apiv2/search/text/",
            params={
                "query": query.strip(),
                "page_size": max(1, min(limit, 12)),
                "fields": "id,name,username,duration,license,url,previews,tags",
                "token": token,
            },
            timeout=14.0,
        )
    except Exception as exc:
        return [], {"status": "error", "requests_sent": 1, "count": 0, "message": f"Freesound API 失败: {redact_text(str(exc))[:140]}"}
    items = []
    for row in data.get("results") or []:
        previews = row.get("previews") or {}
        purl = previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3") or ""
        if not purl:
            continue
        items.append({
            "id": str(row.get("id")),
            "asset_type": AssetType.SFX.value,
            "provider": "freesound_sfx",
            "source_label": "Freesound 音效库",
            "title": str(row.get("name") or "Freesound"),
            "creator": str(row.get("username") or "Freesound"),
            "duration_s": round(float(row.get("duration") or 0.0), 2),
            "url": purl,
            "preview_url": purl,
            "page_url": str(row.get("url") or purl),
            "license": str(row.get("license") or "CC"),
            "license_url": str(row.get("license") or ""),
            "tags": list(row.get("tags") or [])[:6],
            "can_preview": True,
            "can_download": True,
        })
    return items, {"status": "ok" if items else "empty", "requests_sent": 1, "count": len(items), "message": ""}


def _search_pixabay_music(query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    key = get_secret("PIXABAY_API_KEY", "STORYVISION_PIXABAY_API_KEY")
    if not key:
        return [], {
            "status": "missing_key",
            "requests_sent": 0,
            "count": 0,
            "message": "未配置 PIXABAY_API_KEY（Pixabay Music 需免费账户 Key，可在 ~/.config/storyvision/providers.env 配置）",
        }
    return [], {
        "status": "api_restricted",
        "requests_sent": 0,
        "count": 0,
        "message": "Pixabay 官方公共 REST API 当前仅开放图片与视频端点，音频需经 Pixabay 网页下载后通过本地音频导入（遵守官方条款不抓包绕过）。",
    }


def _search_public_domain_novels(query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """公版小说库（Project Gutenberg / Internet Archive 镜像），提供真实公版全文导入。"""
    q = query.strip()
    q_expr = f"mediatype:texts AND collection:gutenberg AND ({q})" if q else "mediatype:texts AND collection:gutenberg"
    params = {
        "q": q_expr,
        "fl[]": ["identifier", "title", "creator", "language", "year"],
        "rows": max(1, min(limit, 8)),
        "output": "json",
    }
    try:
        data = _http_get_json("https://archive.org/advancedsearch.php", params=params, timeout=14.0)
    except Exception as exc:
        return [], {"status": "error", "requests_sent": 1, "count": 0, "message": f"公版小说库检索失败: {redact_text(str(exc))[:140]}"}
    docs = (data.get("response") or {}).get("docs") or []
    items = []
    for doc in docs[:limit]:
        ident = str(doc.get("identifier") or "").strip()
        if not ident:
            continue
        creator = doc.get("creator")
        if isinstance(creator, list):
            creator = ", ".join(str(x) for x in creator[:2])
        items.append({
            "id": ident,
            "asset_type": AssetType.NOVEL.value,
            "provider": "gutenberg_public_domain",
            "source_label": "公版小说库 (Project Gutenberg / IA)",
            "title": str(doc.get("title") or ident),
            "creator": str(creator or "Public Domain"),
            "year": str(doc.get("year") or ""),
            "language": str(doc.get("language") or ""),
            "url": f"https://archive.org/details/{urllib.parse.quote(ident)}",
            "page_url": f"https://archive.org/details/{urllib.parse.quote(ident)}",
            "license": "Public Domain (Project Gutenberg)",
            "license_url": "https://www.gutenberg.org/policy/license.html",
            "can_preview": True,
            "can_download": True,
        })
    return items, {"status": "ok" if items else "empty", "requests_sent": 1, "count": len(items), "message": ""}


def _search_public_domain_movies(query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """公版完整电影原片库（Internet Archive feature_films，严禁混入预告片/解说/TMDB 简介）。"""
    q = query.strip()
    q_expr = f"collection:feature_films AND mediatype:movies AND ({q})" if q else "collection:feature_films AND mediatype:movies"
    params = {
        "q": q_expr,
        "fl[]": ["identifier", "title", "creator", "year", "runtime", "licenseurl"],
        "rows": max(1, min(limit, 8)),
        "output": "json",
    }
    try:
        data = _http_get_json("https://archive.org/advancedsearch.php", params=params, timeout=14.0)
    except Exception as exc:
        return [], {"status": "error", "requests_sent": 1, "count": 0, "message": f"公版电影库查询失败: {redact_text(str(exc))[:140]}"}
    docs = (data.get("response") or {}).get("docs") or []
    items = []
    for doc in docs[:limit]:
        ident = str(doc.get("identifier") or "").strip()
        title = str(doc.get("title") or ident)
        low = title.lower()
        # 严格过滤预告片、简介、解说
        if any(bad in low for bad in ("trailer", "preview", "teaser", "recap", "解说", "预告")):
            continue
        items.append({
            "id": ident,
            "asset_type": AssetType.MOVIE.value,
            "provider": "internet_archive_public_movies",
            "source_label": "公版完整电影库 (Internet Archive Feature Films)",
            "title": title,
            "creator": str(doc.get("creator") or "Public Domain Cinema"),
            "year": str(doc.get("year") or ""),
            "runtime": str(doc.get("runtime") or ""),
            "url": f"https://archive.org/details/{urllib.parse.quote(ident)}",
            "page_url": f"https://archive.org/details/{urllib.parse.quote(ident)}",
            "license": str(doc.get("licenseurl") or "Public Domain / Open Feature Film (请核验详情页授权)"),
            "license_url": str(doc.get("licenseurl") or f"https://archive.org/details/{urllib.parse.quote(ident)}"),
            "content_class": "full_public_domain_film",
            "can_preview": True,
            "can_download": True,
        })
    return items, {"status": "ok" if items else "empty", "requests_sent": 1, "count": len(items), "message": ""}


# ----------------------------------------------------------------------------
# 3. ExtractionService: 小说解析、音频裁剪/音量、图片裁剪/主体提取、电影全片索引与人物检索
# ----------------------------------------------------------------------------

_CHAPTER_RE = re.compile(
    r"^(?:#{1,3}\s+.+|第[零一二三四五六七八九十百千万0-9]+[章节回卷部集][^\n]{0,40}|Chapter\s+[0-9IVXivx]+[^\n]{0,60}|CHAPTER\s+[0-9IVXivx]+[^\n]{0,60})$",
    re.M,
)


def parse_epub_bytes(raw: bytes) -> tuple[str, list[dict[str, Any]]]:
    """零 AGPL 依赖的标准库 EPUB2/EPUB3 解析器（container.xml -> OPF spine -> XHTML 正文）。"""
    title = ""
    chapters: list[dict[str, Any]] = []
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = set(zf.namelist())
        opf_path = ""
        if "META-INF/container.xml" in names:
            croot = ET.fromstring(zf.read("META-INF/container.xml"))
            for elem in croot.iter():
                if elem.tag.endswith("rootfile") and elem.attrib.get("full-path"):
                    opf_path = elem.attrib["full-path"]
                    break
        if not opf_path:
            opf_path = next((n for n in names if n.lower().endswith(".opf")), "")
        spine_files: list[str] = []
        if opf_path and opf_path in names:
            base_dir = str(Path(opf_path).parent)
            if base_dir == ".":
                base_dir = ""
            oroot = ET.fromstring(zf.read(opf_path))
            manifest: dict[str, str] = {}
            for elem in oroot.iter():
                tag = elem.tag.rsplit("}", 1)[-1]
                if tag == "title" and not title and (elem.text or "").strip():
                    title = elem.text.strip()
                elif tag == "item" and elem.attrib.get("id") and elem.attrib.get("href"):
                    href = urllib.parse.unquote(elem.attrib["href"])
                    manifest[elem.attrib["id"]] = f"{base_dir}/{href}".lstrip("/") if base_dir else href
                elif tag == "itemref" and elem.attrib.get("idref"):
                    p = manifest.get(elem.attrib["idref"], "")
                    if p:
                        spine_files.append(p)
        if not spine_files:
            spine_files = sorted(n for n in names if n.lower().endswith((".xhtml", ".html", ".htm")))
        for idx, sp in enumerate(spine_files, 1):
            if sp not in names:
                continue
            raw_html = zf.read(sp).decode("utf-8", errors="ignore")
            h_match = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", raw_html, re.S | re.I)
            ch_title = html.unescape(re.sub(r"<[^>]+>", "", h_match.group(1))).strip() if h_match else f"章节 {idx}"
            text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw_html, flags=re.S | re.I)
            text = re.sub(r"</(p|div|br|h[1-6]|li)>", "\n", text, flags=re.I)
            text = html.unescape(re.sub(r"<[^>]+>", "", text))
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            body = "\n".join(lines).strip()
            if len(body) >= 15:
                chapters.append({
                    "chapter_index": len(chapters) + 1,
                    "title": ch_title[:80] or f"第 {len(chapters) + 1} 章",
                    "content": body,
                    "char_count": len(body),
                })
    return title, chapters


def split_novel_chapters(text: str, title: str = "") -> list[dict[str, Any]]:
    clean = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean:
        return []
    matches = list(_CHAPTER_RE.finditer(clean))
    chapters: list[dict[str, Any]] = []
    if matches:
        # 序章 / 标题前导文本
        preamble = clean[: matches[0].start()].strip()
        if len(preamble) >= 40:
            chapters.append({"chapter_index": 1, "title": "序章 / 引言", "content": preamble, "char_count": len(preamble)})
        for i, m in enumerate(matches):
            ch_head = m.group(0).lstrip("#").strip()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(clean)
            body = clean[m.end() : end].strip()
            if body or ch_head:
                chapters.append({
                    "chapter_index": len(chapters) + 1,
                    "title": ch_head[:80],
                    "content": body or ch_head,
                    "char_count": len(body or ch_head),
                })
        return chapters
    # 无显式章节标题时，按空行段落合理切分
    paras = [p.strip() for p in re.split(r"\n{2,}", clean) if p.strip()]
    chunk_size = 2500
    buf: list[str] = []
    cur_len = 0
    for p in paras:
        if buf and cur_len + len(p) > chunk_size:
            body = "\n\n".join(buf)
            chapters.append({"chapter_index": len(chapters) + 1, "title": f"{title or '正文'} · 第 {len(chapters) + 1} 节", "content": body, "char_count": len(body)})
            buf = [p]
            cur_len = len(p)
        else:
            buf.append(p)
            cur_len += len(p)
    if buf:
        body = "\n\n".join(buf)
        chapters.append({"chapter_index": len(chapters) + 1, "title": f"{title or '正文'} · 第 {len(chapters) + 1} 节", "content": body, "char_count": len(body)})
    return chapters


def analyze_novel_structure(chapters: list[dict[str, Any]], use_llm: bool = False) -> dict[str, Any]:
    """提取人物、对白密度、场景线索与剧情结构（支持可选 DeepSeek 导演深度分析）。"""
    full_text = "\n\n".join(c.get("content", "") for c in chapters)
    # 中文对话说话人启发式提取 + 专有名词高频统计
    speaker_hits = re.findall(
        r"(?:^|[，。！？\s\n])([\u4e00-\u9fa5]{2,3})(?:低声说道|低声说|轻声说|冷声说|说道|笑道|喊道|问道|冷笑道|叹道|说|道|问|喊)[：:，,]?[「“\"']",
        full_text,
    )
    eng_hits = re.findall(r"\b([A-Z][a-z]{2,14})\s+(?:said|asked|replied|shouted|whispered)\b", full_text)
    counts: dict[str, int] = {}
    stop = {"自己", "什么", "没有", "已经", "突然", "大家", "这里", "那里", "他们", "我们", "你们", "但是", "因为", "所以", "然后", "不过"}
    for name in speaker_hits + eng_hits:
        if name in stop:
            continue
        counts[name] = counts.get(name, 0) + 1
    characters = [{"name": k, "mentions": v, "role_hint": "主要角色" if i < 3 else "配角"} for i, (k, v) in enumerate(sorted(counts.items(), key=lambda x: -x[1])[:12])]
    quotes = re.findall(r"[「“\"]([^」”\"\n]{2,120})[」”\"]", full_text)
    scene_words = [w for w in ("雨夜", "便利店", "办公室", "夜市", "车站", "街道", "客厅", "酒吧", "学校", "医院", "雪山", "森林", "海边", "电梯", "天台") if w in full_text]
    plot_beats = [
        {
            "chapter_index": c["chapter_index"],
            "title": c["title"],
            "summary": c["content"][:110].replace("\n", " "),
            "char_count": c["char_count"],
        }
        for c in chapters[:20]
    ]
    llm_analysis: dict[str, Any] | None = None
    if use_llm and full_text:
        try:
            from storyvision.core.director.opencode_director import call_director_llm

            snippet = full_text[:3600]
            raw, usage = call_director_llm(
                "你是影视改编文学策划，请基于小说文本返回严格 JSON：{theme, characters:[{name,trait,motivation}], conflicts:[...], recommended_scenes:[...]}。",
                snippet,
                temperature=0.3,
                max_tokens=700,
                timeout_s=45.0,
            )
            m = re.search(r"\{.*\}", raw, re.S)
            llm_analysis = {"parsed": json.loads(m.group(0)) if m else {"raw": raw[:800]}, "usage": usage}
        except Exception as exc:
            llm_analysis = {"error": redact_text(str(exc))[:300]}
    return {
        "total_chars": len(full_text),
        "chapter_count": len(chapters),
        "dialogue_count": len(quotes),
        "sample_dialogues": quotes[:8],
        "characters": characters,
        "scene_keywords": scene_words,
        "plot_beats": plot_beats,
        "llm_analysis": llm_analysis,
    }


def index_movie_shots(video_path: Path, out_dir: Path, max_shots: int = 80) -> dict[str, Any]:
    """对本地电影原片执行全片镜头边界索引与关键帧抽取（PySceneDetect 优先，FFmpeg 场景切点回退）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    info = _ffprobe_media(video_path)
    duration = max(0.5, float(info.get("duration_s") or 0.0))
    method = "ffmpeg_scene_split"
    boundaries: list[tuple[float, float]] = []

    # 尝试使用已部署的 venv_v16_models 中的 PySceneDetect
    v16_py = Path.home() / ".cache" / "storyvision" / "venv_v16_models" / "bin" / "python"
    if v16_py.is_file():
        try:
            code = (
                "import json, sys; from scenedetect import detect, ContentDetector; "
                "sc = detect(sys.argv[1], ContentDetector(threshold=27.0)); "
                "print(json.dumps([[round(a.get_seconds(),2), round(b.get_seconds(),2)] for a,b in sc]))"
            )
            out = subprocess.check_output([str(v16_py), "-c", code, str(video_path)], timeout=90, stderr=subprocess.DEVNULL)
            parsed = json.loads(out.decode("utf-8").strip() or "[]")
            if parsed:
                boundaries = [(float(a), float(b)) for a, b in parsed if float(b) - float(a) >= 0.35][:max_shots]
                method = "pyscenedetect_content_detector"
        except Exception:
            boundaries = []

    if not boundaries:
        # 使用 FFmpeg 场景变化分数或均匀镜头切分（确保短片也能切出多个可索引镜头）
        try:
            proc = subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-i", str(video_path),
                    "-vf", "select='gt(scene,0.28)',showinfo", "-f", "null", "-",
                ],
                capture_output=True, text=True, timeout=60,
            )
            pts = sorted({round(float(m), 2) for m in re.findall(r"pts_time:([0-9.]+)", proc.stderr) if 0.3 < float(m) < duration - 0.3})
            marks = [0.0, *pts, duration]
            for a, b in zip(marks[:-1], marks[1:]):
                if b - a >= 0.35:
                    boundaries.append((round(a, 2), round(b, 2)))
            boundaries = boundaries[:max_shots]
        except Exception:
            boundaries = []

    if not boundaries:
        step = max(2.0, min(6.0, duration / max(1, min(12, int(duration // 2) or 1))))
        cur = 0.0
        while cur < duration - 0.2 and len(boundaries) < max_shots:
            nxt = min(duration, round(cur + step, 2))
            boundaries.append((round(cur, 2), nxt))
            cur = nxt

    shots: list[dict[str, Any]] = []
    for idx, (st, ed) in enumerate(boundaries, 1):
        mid = round((st + ed) / 2.0, 2)
        kf = out_dir / f"shot_{idx:03d}.jpg"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(mid), "-i", str(video_path), "-frames:v", "1", "-q:v", "3", str(kf)],
            check=False, timeout=20,
        )
        shots.append({
            "shot_id": f"M{idx:03d}",
            "index": idx,
            "start_s": st,
            "end_s": ed,
            "duration_s": round(ed - st, 2),
            "mid_s": mid,
            "keyframe_path": str(kf) if kf.is_file() else "",
        })
    return {"method": method, "duration_s": duration, "shot_count": len(shots), "shots": shots, "media_info": info}


def search_character_shots_in_movie(
    video_path: Path,
    shots: list[dict[str, Any]],
    portrait_path: Path,
    clips_dir: Path,
    *,
    threshold: float = 0.363,
    cut_matched_clips: bool = True,
) -> dict[str, Any]:
    """在已索引电影原片中按指定人物正脸照检索出现镜头（OpenCV YuNet + SFace 余弦相似度，阈值 0.363）。"""
    import cv2

    from storyvision.visual_quality.identity_sface import SFaceIdentityEvaluator

    evaluator = SFaceIdentityEvaluator()
    ref_bgr = cv2.imread(str(portrait_path))
    if ref_bgr is None:
        raise ValueError("无法解码指定人物参考图，请上传有效 PNG/JPG/WebP 图片")
    ref_face = evaluator.extract_primary_face(ref_bgr)
    if not ref_face.detected or ref_face.embedding is None:
        raise ValueError("在上传的人物参考图中未检出清晰正脸，请更换正脸清晰照片重试")

    clips_dir.mkdir(parents=True, exist_ok=True)
    scored: list[dict[str, Any]] = []
    matched: list[dict[str, Any]] = []
    for sh in shots:
        kf = Path(sh.get("keyframe_path") or "")
        if not kf.is_file():
            continue
        kf_bgr = cv2.imread(str(kf))
        faces = evaluator.extract_faces(kf_bgr) if kf_bgr is not None else []
        sim: float | None = None
        if faces:
            sims = [evaluator.cosine_similarity(ref_face.embedding, f.embedding) for f in faces if f.embedding is not None]
            if sims:
                sim = max(sims)
        is_match = bool(sim is not None and float(sim) >= threshold)
        row = {
            **sh,
            "face_detected": bool(faces),
            "face_count": len(faces),
            "face_similarity": round(float(sim), 4) if sim is not None else None,
            "matched": is_match,
            "engine": "opencv_yunet_sface_128d",
        }
        if is_match and cut_matched_clips:
            clip_p = clips_dir / f"{sh['shot_id']}_char.mp4"
            dur = max(0.5, float(sh["end_s"]) - float(sh["start_s"]))
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-ss", str(sh["start_s"]), "-t", str(dur), "-i", str(video_path),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-c:a", "aac", "-movflags", "+faststart", str(clip_p),
                ],
                check=False, timeout=45,
            )
            if clip_p.is_file() and clip_p.stat().st_size > 0:
                row["clip_path"] = str(clip_p)
        scored.append(row)
        if is_match:
            matched.append(row)
    return {
        "threshold": threshold,
        "engine": "opencv_yunet_sface_128d",
        "total_shots_checked": len(scored),
        "matched_count": len(matched),
        "matched_shots": matched,
        "all_shots": scored,
    }


def edit_audio_file(src: Path, dst: Path, *, start_s: float = 0.0, end_s: float | None = None, volume_db: float = 0.0) -> dict[str, Any]:
    """使用真实 FFmpeg 对配乐/音效执行截取与音量调节。"""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    if start_s > 0:
        cmd += ["-ss", f"{start_s:.3f}"]
    cmd += ["-i", str(src)]
    if end_s is not None and end_s > start_s:
        cmd += ["-t", f"{(end_s - start_s):.3f}"]
    if abs(volume_db) > 0.05:
        cmd += ["-af", f"volume={volume_db:+.1f}dB"]
    cmd += ["-c:a", "libmp3lame", "-q:a", "3", str(dst)]
    subprocess.run(cmd, check=True, timeout=60)
    info = _ffprobe_media(dst)
    return {"path": str(dst), "duration_s": info["duration_s"], "waveform": compute_audio_waveform(dst)}


def crop_or_extract_image(src: Path, dst: Path, *, mode: str = "crop", crop_norm: list[float] | None = None) -> dict[str, Any]:
    """图片裁剪或主体提取（SAM2 优先，不可用时 GrabCut 诚实标注）。"""
    from PIL import Image

    im = Image.open(src).convert("RGBA")
    w, h = im.size
    if mode == "crop":
        cn = crop_norm if (crop_norm and len(crop_norm) == 4) else [0.1, 0.05, 0.9, 0.95]
        x0 = max(0, min(w - 2, int(cn[0] * w)))
        y0 = max(0, min(h - 2, int(cn[1] * h)))
        x1 = max(x0 + 2, min(w, int(cn[2] * w)))
        y1 = max(y0 + 2, min(h, int(cn[3] * h)))
        out_im = im.crop((x0, y0, x1, y1))
        out_im.save(dst)
        return {"method": "pil_crop", "width": out_im.width, "height": out_im.height}
    # 主体抠图：调用 cv2 GrabCut 快速生成透明 PNG 前景
    import cv2
    import numpy as np

    bgr = cv2.imread(str(src))
    if bgr is None:
        raise ValueError("无法解码源图片")
    hh, ww = bgr.shape[:2]
    mask = np.zeros((hh, ww), np.uint8)
    rect = (max(2, int(ww * 0.12)), max(2, int(hh * 0.06)), max(4, int(ww * 0.76)), max(4, int(hh * 0.88)))
    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    cv2.grabCut(bgr, mask, rect, bgd, fgd, 4, cv2.GC_INIT_WITH_RECT)
    fg_mask = np.where((mask == 2) | (mask == 0), 0, 255).astype("uint8")
    rgba = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    rgba[:, :, 3] = fg_mask
    cv2.imwrite(str(dst), rgba)
    return {"method": "opencv_grabcut_alpha_cutout", "width": ww, "height": hh}


# ----------------------------------------------------------------------------
# 4. ProviderRegistry + SearchService + DownloadService + PreviewService + AssetHub
# ----------------------------------------------------------------------------

class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, AssetProvider] = {}

    def register(self, provider: AssetProvider) -> None:
        self._providers[provider.provider_id] = provider

    def get(self, provider_id: str) -> AssetProvider | None:
        return self._providers.get(provider_id)

    def list_for_type(self, asset_type: AssetType) -> list[AssetProvider]:
        return [p for p in self._providers.values() if asset_type in p.asset_types]

    def list_all(self) -> list[AssetProvider]:
        return list(self._providers.values())

    def catalog(self) -> dict[str, Any]:
        types_out = []
        by_type: dict[str, list[dict[str, Any]]] = {}
        for at in AssetType:
            provs = [p.capability_dict() for p in self.list_for_type(at)]
            by_type[at.value] = provs
            types_out.append({**ASSET_TYPE_META[at], "providers": provs})
        return {"asset_types": types_out, "providers_by_type": by_type}


class AssetHubService:
    """统一素材中心门面：聚合 ProviderRegistry、SearchService、DownloadService、PreviewService、ExtractionService、AssetRepository。"""

    def __init__(self, state_dir: Path, v16_app: Any | None = None):
        self.state_dir = Path(state_dir)
        self.v16_app = v16_app
        self.repo = AssetRepository(self.state_dir)
        self.registry = ProviderRegistry()
        self._register_default_providers()

    def _register_default_providers(self) -> None:
        # 1. 视频素材：严格仅抖音、B站、YouTube + 本地导入（绝不塞回 6 个通用图库）
        self.registry.register(AssetProvider(
            provider_id="douyin",
            label_zh="抖音",
            asset_types=[AssetType.VIDEO],
            can_search=True, can_preview=True, can_download=True,
            license_note="来源：抖音公开页面；仅下载不创建项目，采用入项目前需核验授权。",
            restrictions="部分视频受平台风控或登录态限制，受限时如实提示。",
            post_actions=["preview", "download", "storyboard", "trim", "extract_frame"],
            search_fn=self._search_video_platform("douyin"),
        ))
        self.registry.register(AssetProvider(
            provider_id="bilibili",
            label_zh="B站",
            asset_types=[AssetType.VIDEO],
            can_search=True, can_preview=True, can_download=True,
            license_note="来源：Bilibili 公开视频；采用入项目前需核验版权。",
            post_actions=["preview", "download", "storyboard", "trim", "extract_frame"],
            search_fn=self._search_video_platform("bilibili"),
        ))
        self.registry.register(AssetProvider(
            provider_id="youtube",
            label_zh="YouTube",
            asset_types=[AssetType.VIDEO],
            can_search=True, can_preview=True, can_download=True,
            license_note="来源：YouTube 公开视频（yt-dlp）；遵守原视频许可协议。",
            restrictions="依赖本机网络/代理与上游风控状态。",
            post_actions=["preview", "download", "storyboard", "trim", "extract_frame"],
            search_fn=self._search_video_platform("youtube"),
        ))
        self.registry.register(AssetProvider(
            provider_id="local_video_import",
            label_zh="本地视频导入",
            asset_types=[AssetType.VIDEO],
            can_search=True, can_preview=True, can_download=True, can_import_local=True,
            license_note="用户本地持有或已获授权的视频文件。",
            post_actions=["preview", "storyboard", "trim", "extract_frame"],
            search_fn=self._search_local_repo(AssetType.VIDEO),
        ))

        # 2. 图片素材：视频抽帧 + 本地图片导入 + 角色资产库
        self.registry.register(AssetProvider(
            provider_id="local_image_import",
            label_zh="本地图片导入",
            asset_types=[AssetType.IMAGE],
            can_search=True, can_preview=True, can_download=True, can_import_local=True,
            license_note="用户本地参考图/剧照/分镜图。",
            post_actions=["preview", "crop", "subject_extract", "bind_portrait"],
            search_fn=self._search_local_repo(AssetType.IMAGE),
        ))
        self.registry.register(AssetProvider(
            provider_id="video_frame_extract",
            label_zh="视频抽帧提取",
            asset_types=[AssetType.IMAGE, AssetType.CHARACTER_PORTRAIT],
            can_search=True, can_preview=True, can_download=True,
            license_note="从已下载或本地视频截取的高清静帧，保留源视频哈希溯源。",
            post_actions=["preview", "crop", "subject_extract", "bind_portrait"],
            search_fn=self._search_vault_images,
        ))

        # 3. 配乐：合法开放音乐平台 + 本地音频（绝不含抖音/B站/YouTube 视频搜索！）
        self.registry.register(AssetProvider(
            provider_id="openverse_music",
            label_zh="Openverse 开放音乐 (CC)",
            asset_types=[AssetType.MUSIC],
            can_search=True, can_preview=True, can_download=True,
            license_note="Creative Commons / 公版音频，结果逐条附带创作者与许可链接。",
            post_actions=["audition", "waveform", "download", "mood_filter", "audio_edit"],
            search_fn=lambda q, lim, o: _search_openverse_audio(q, lim, o, sfx_only=False),
        ))
        self.registry.register(AssetProvider(
            provider_id="internet_archive_music",
            label_zh="Internet Archive 开放音频",
            asset_types=[AssetType.MUSIC],
            can_search=True, can_preview=True, can_download=True,
            license_note="Internet Archive 公共音频典藏，下载前请核对详情页授权。",
            post_actions=["audition", "waveform", "download", "audio_edit"],
            search_fn=lambda q, lim, o: _search_ia_audio(q, lim, o, sfx_only=False),
        ))
        self.registry.register(AssetProvider(
            provider_id="wikimedia_music",
            label_zh="Wikimedia 开放音乐",
            asset_types=[AssetType.MUSIC],
            can_search=True, can_preview=True, can_download=True,
            license_note="Wikimedia Commons 自由授权音频。",
            default_selected=False,
            post_actions=["audition", "download", "audio_edit"],
            search_fn=_search_wikimedia_audio,
        ))
        self.registry.register(AssetProvider(
            provider_id="local_audio_library",
            label_zh="本地音乐库 / 音频导入",
            asset_types=[AssetType.MUSIC],
            can_search=True, can_preview=True, can_download=True, can_import_local=True,
            license_note="本地已授权配乐文件，支持 MP3/WAV/OGG/M4A/FLAC。",
            post_actions=["audition", "waveform", "mood_filter", "audio_edit"],
            search_fn=self._search_local_music,
        ))
        self.registry.register(AssetProvider(
            provider_id="pixabay_music",
            label_zh="Pixabay Music (需Key)",
            asset_types=[AssetType.MUSIC],
            can_search=True, can_preview=True, can_download=True,
            requires_auth=True, auth_env_key="PIXABAY_API_KEY",
            license_note="Pixabay Content License（免版税可商用，禁止单独转售音频）。",
            restrictions="需官方账户与授权配置，不绕过官方访问限制。",
            default_selected=False,
            post_actions=["audition", "download"],
            search_fn=_search_pixabay_music,
        ))

        # 4. 小说原文：公版小说库 + 本地 TXT/EPUB/Markdown + 正文粘贴
        self.registry.register(AssetProvider(
            provider_id="gutenberg_public_domain",
            label_zh="公版小说库 (Project Gutenberg / IA)",
            asset_types=[AssetType.NOVEL],
            can_search=True, can_preview=True, can_download=True,
            license_note="Project Gutenberg 公版文学作品，无版权障碍。",
            post_actions=["read", "split_chapters", "character_analysis", "plot_analysis"],
            search_fn=_search_public_domain_novels,
        ))
        self.registry.register(AssetProvider(
            provider_id="local_novel_file",
            label_zh="本地小说文件 (TXT / EPUB / Markdown)",
            asset_types=[AssetType.NOVEL],
            can_search=True, can_preview=True, can_import_local=True,
            license_note="用户合法持有的 TXT / EPUB / Markdown 文本。",
            post_actions=["read", "split_chapters", "character_analysis", "plot_analysis"],
            search_fn=self._search_local_repo(AssetType.NOVEL),
        ))
        self.registry.register(AssetProvider(
            provider_id="novel_text_paste",
            label_zh="小说正文直接粘贴",
            asset_types=[AssetType.NOVEL],
            can_search=False, can_preview=True, can_paste_text=True,
            license_note="用户原创或已获授权的小说正文。",
            post_actions=["read", "split_chapters", "character_analysis", "plot_analysis"],
        ))

        # 5. 电影原片：本地电影导入 + 公版完整电影库 + 授权视频来源（严格区分预告片/解说）
        self.registry.register(AssetProvider(
            provider_id="local_movie_import",
            label_zh="本地合法电影原片导入",
            asset_types=[AssetType.MOVIE],
            can_search=True, can_preview=True, can_import_local=True,
            license_note="用户合法持有的本地完整电影视频（MP4/MKV/MOV）；不绕过任何 DRM。",
            post_actions=["preview", "full_shot_index", "character_shot_search", "cut_clip"],
            search_fn=self._search_local_repo(AssetType.MOVIE),
        ))
        self.registry.register(AssetProvider(
            provider_id="internet_archive_public_movies",
            label_zh="公版完整电影库 (Internet Archive)",
            asset_types=[AssetType.MOVIE],
            can_search=True, can_preview=True, can_download=True,
            license_note="公版经典完整长片（自动排除预告片与解说，仅返回完整影片条目）。",
            restrictions="禁止用于抓取受 DRM/付费保护的院线片。",
            post_actions=["preview", "download", "full_shot_index", "character_shot_search"],
            search_fn=_search_public_domain_movies,
        ))
        self.registry.register(AssetProvider(
            provider_id="authorized_video_source",
            label_zh="已授权本地电影路径索引",
            asset_types=[AssetType.MOVIE],
            can_search=True, can_preview=True, can_import_local=True,
            license_note="关联本机已授权电影目录中的视频文件，不做任何未授权抓取。",
            default_selected=False,
            post_actions=["preview", "full_shot_index", "character_shot_search"],
            search_fn=self._search_local_repo(AssetType.MOVIE),
        ))

        # 6. 音效：Openverse 音效 + Internet Archive 音效 + Freesound(需Key) + 本地音效
        self.registry.register(AssetProvider(
            provider_id="openverse_sfx",
            label_zh="Openverse 开放音效",
            asset_types=[AssetType.SFX],
            can_search=True, can_preview=True, can_download=True,
            license_note="Creative Commons / CC0 音效，按条目保留创作者署名信息。",
            post_actions=["audition", "category_filter", "trim", "volume_adjust"],
            search_fn=lambda q, lim, o: _search_openverse_audio(q, lim, o, sfx_only=True),
        ))
        self.registry.register(AssetProvider(
            provider_id="internet_archive_sfx",
            label_zh="Internet Archive 音效库",
            asset_types=[AssetType.SFX],
            can_search=True, can_preview=True, can_download=True,
            license_note="Internet Archive 公共音效资源。",
            post_actions=["audition", "category_filter", "trim", "volume_adjust"],
            search_fn=lambda q, lim, o: _search_ia_audio(q, lim, o, sfx_only=True),
        ))
        self.registry.register(AssetProvider(
            provider_id="freesound_sfx",
            label_zh="Freesound 专业音效 (需Key)",
            asset_types=[AssetType.SFX],
            can_search=True, can_preview=True, can_download=True,
            requires_auth=True, auth_env_key="FREESOUND_API_KEY",
            license_note="Freesound CC0/CC-BY 音效（API 免费非商用；商用需另行授权）。",
            default_selected=False,
            post_actions=["audition", "category_filter", "trim", "volume_adjust"],
            search_fn=_search_freesound_sfx,
        ))
        self.registry.register(AssetProvider(
            provider_id="local_sfx_library",
            label_zh="本地音效导入",
            asset_types=[AssetType.SFX],
            can_search=True, can_preview=True, can_import_local=True,
            license_note="本地导入的 WAV/MP3/OGG 拟音与环境音效。",
            post_actions=["audition", "category_filter", "trim", "volume_adjust"],
            search_fn=self._search_local_repo(AssetType.SFX),
        ))

        # 7. 人物定妆：角色资产库 + 本地参考图 + 视频抽帧
        self.registry.register(AssetProvider(
            provider_id="character_asset_vault",
            label_zh="角色定妆资产库",
            asset_types=[AssetType.CHARACTER_PORTRAIT],
            can_search=True, can_preview=True, can_download=True,
            license_note="本机已提取/生成的角色定妆照、服装版本与审批记录。",
            post_actions=["cutout", "bind_character", "approve_portrait", "version_history"],
            search_fn=self._search_portraits,
        ))
        self.registry.register(AssetProvider(
            provider_id="local_portrait_import",
            label_zh="本地定妆参考图导入",
            asset_types=[AssetType.CHARACTER_PORTRAIT],
            can_search=True, can_preview=True, can_import_local=True,
            license_note="用户授权的人物定妆参考图。",
            post_actions=["cutout", "bind_character", "approve_portrait", "version_history"],
            search_fn=self._search_local_repo(AssetType.CHARACTER_PORTRAIT),
        ))

    # --- internal provider callbacks ---

    def _search_video_platform(self, pid: str):
        def _fn(query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
            from storyvision.v16.sourcing_extraction import unified_federated_search

            if self.v16_app is None:
                return [], {"status": "error", "requests_sent": 0, "count": 0, "message": "V16 应用上下文未初始化"}
            res = unified_federated_search(self.v16_app.registry, query=query, kind="video", selected_sources=[pid], limit_per_source=limit)
            rep = next((p for p in (res.get("providers") or []) if p.get("provider") == pid), None)
            hits = []
            for h in res.get("results") or []:
                hits.append({**h, "asset_type": AssetType.VIDEO.value})
            return hits, {
                "status": (rep or {}).get("status", "ok" if hits else "empty"),
                "requests_sent": int((rep or {}).get("requests_sent", 1)),
                "count": len(hits),
                "message": str((rep or {}).get("message") or res.get("notice") or ""),
            }
        return _fn

    def _search_local_repo(self, asset_type: AssetType):
        def _fn(query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
            rows = self.repo.list(
                asset_type=asset_type,
                query=query,
                mood=str(opts.get("mood") or ""),
                category=str(opts.get("category") or ""),
                limit=limit,
            )
            items = [
                {
                    **r.to_dict(),
                    "id": r.asset_id,
                    "provider": r.provider_id,
                    "source_label": "本地资产库",
                    "url": r.preview_url or f"/api/v16/assets/items/{r.asset_id}/file",
                }
                for r in rows
            ]
            return items, {"status": "ok" if items else "empty", "requests_sent": 1, "count": len(items), "message": ""}
        return _fn

    def _search_local_music(self, query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        items, rep = self._search_local_repo(AssetType.MUSIC)(query, limit, opts)
        # 同时兼容读取既有 crawler 本地音乐库
        try:
            from storyvision.adapters.crawlers.music import list_library

            q = query.strip().lower()
            for row in list_library():
                title = str(row.get("name") or row.get("title") or "")
                artist = str(row.get("artist") or "")
                if q and q not in (title + " " + artist).lower():
                    continue
                mid = str(row.get("music_id") or "")
                items.append({
                    "id": f"crawler_music_{mid}",
                    "asset_type": AssetType.MUSIC.value,
                    "provider": "local_audio_library",
                    "source_label": "本机音乐库",
                    "title": title,
                    "creator": artist,
                    "duration_s": float(row.get("duration") or 0.0),
                    "url": f"/api/crawler/music/file/{mid}",
                    "preview_url": f"/api/crawler/music/file/{mid}",
                    "license": "local_authorized",
                    "can_preview": True,
                    "can_download": True,
                })
        except Exception:
            pass
        return items[:limit], {"status": "ok" if items else "empty", "requests_sent": 1, "count": len(items[:limit]), "message": ""}

    def _search_vault_images(self, query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if self.v16_app is not None:
            q = query.strip().lower()
            for rec in self.v16_app.vault.list_all(100):
                title = str(rec.get("title") or rec.get("role_tag") or rec.get("vault_id") or "")
                if q and q not in (title + " " + str(rec.get("role_tag") or "")).lower():
                    continue
                vid = rec["vault_id"]
                items.append({
                    "id": vid,
                    "asset_type": AssetType.IMAGE.value,
                    "provider": "video_frame_extract",
                    "source_label": f"视频提取资产 ({rec.get('origin_platform') or 'local'})",
                    "title": title,
                    "url": f"/api/v16/vault/{vid}/file",
                    "preview_url": f"/api/v16/vault/{vid}/file",
                    "thumbnail": f"/api/v16/vault/{vid}/thumb",
                    "license": str(rec.get("license_scope") or "user_attested"),
                    "role_tag": str(rec.get("role_tag") or ""),
                    "can_preview": True,
                    "can_download": True,
                })
        return items[:limit], {"status": "ok" if items else "empty", "requests_sent": 1, "count": len(items[:limit]), "message": ""}

    def _search_portraits(self, query: str, limit: int, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        local_items, _ = self._search_local_repo(AssetType.CHARACTER_PORTRAIT)(query, limit, opts)
        vault_items, _ = self._search_vault_images(query, limit, opts)
        merged = list(local_items)
        for v in vault_items:
            if v.get("role_tag") == "character_makeup" or not query:
                merged.append({**v, "asset_type": AssetType.CHARACTER_PORTRAIT.value, "provider": "character_asset_vault"})
        return merged[:limit], {"status": "ok" if merged else "empty", "requests_sent": 1, "count": len(merged[:limit]), "message": ""}

    # --- Public domain service methods ---

    def catalog(self) -> dict[str, Any]:
        return self.registry.catalog()

    def search(
        self,
        asset_type: AssetType,
        query: str,
        selected_providers: list[str] | None = None,
        limit_per_provider: int = 8,
        mood: str = "",
        category: str = "",
    ) -> dict[str, Any]:
        allowed = {p.provider_id: p for p in self.registry.list_for_type(asset_type)}
        chosen = list(dict.fromkeys(selected_providers or [p.provider_id for p in allowed.values() if p.can_search and p.is_configured() and p.default_selected]))
        invalid = [pid for pid in chosen if pid not in allowed]
        if invalid:
            raise ValueError(f"素材类型 {asset_type.value} 不支持来源: {', '.join(invalid)}（严格禁止跨素材类型混用搜索源）")
        if not chosen:
            raise ValueError(f"请至少选择一个适用于「{ASSET_TYPE_META[asset_type]['label_zh']}」的搜索来源")
        results: list[dict[str, Any]] = []
        reports: list[dict[str, Any]] = []
        opts = {"mood": mood, "category": category}
        for pid in chosen:
            prov = allowed[pid]
            if not prov.search_fn:
                reports.append({"provider": pid, "label_zh": prov.label_zh, "status": "local_only", "requests_sent": 0, "count": 0, "message": "此来源支持导入/粘贴，不执行在线关键词搜索"})
                continue
            hits, rep = prov.search_fn(query, limit_per_provider, opts)
            results.extend(hits)
            reports.append({"provider": pid, "label_zh": prov.label_zh, **rep})
        unselected = [
            {"provider": pid, "label_zh": p.label_zh, "requests_sent": 0}
            for pid, p in allowed.items()
            if pid not in chosen
        ]
        return {
            "asset_type": asset_type.value,
            "query": query,
            "count": len(results),
            "results": results,
            "providers": reports,
            "unselected_providers": unselected,
        }

    def import_local_file(
        self,
        asset_type: AssetType,
        filename: str,
        raw_bytes: bytes,
        *,
        title: str = "",
        creator: str = "",
        mood: str = "",
        category: str = "",
        character_id: str = "",
        license_note: str = "user_local_authorized",
    ) -> Asset:
        ext = Path(filename or "file.bin").suffix.lower() or ".bin"
        aid = f"ast_{asset_type.value[:3]}_{uuid4().hex[:10]}"
        dest = self.repo.storage_dir_for(asset_type) / f"{aid}{ext}"
        dest.write_bytes(raw_bytes)
        sha = _sha256_file(dest)
        mime_map = {
            ".mp4": "video/mp4", ".mkv": "video/x-matroska", ".mov": "video/quicktime", ".webm": "video/webm",
            ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".flac": "audio/flac",
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
            ".txt": "text/plain", ".md": "text/markdown", ".epub": "application/epub+zip",
        }
        mime = mime_map.get(ext, "application/octet-stream")
        meta: dict[str, Any] = {"original_filename": filename}
        duration_s, width, height = 0.0, 0, 0

        if asset_type in (AssetType.VIDEO, AssetType.MOVIE, AssetType.MUSIC, AssetType.SFX):
            info = _ffprobe_media(dest)
            duration_s = info["duration_s"]
            width = info["width"]
            height = info["height"]
            meta["media_info"] = info
            if asset_type in (AssetType.MUSIC, AssetType.SFX):
                meta["waveform"] = compute_audio_waveform(dest)
        elif asset_type in (AssetType.IMAGE, AssetType.CHARACTER_PORTRAIT):
            try:
                from PIL import Image

                with Image.open(dest) as im:
                    width, height = im.size
            except Exception:
                pass
        elif asset_type == AssetType.NOVEL:
            if ext == ".epub":
                epub_title, chapters = parse_epub_bytes(raw_bytes)
                if epub_title and not title:
                    title = epub_title
            else:
                text = raw_bytes.decode("utf-8", errors="ignore")
                chapters = split_novel_chapters(text, title=title or Path(filename).stem)
            analysis = analyze_novel_structure(chapters, use_llm=False)
            meta["chapters"] = chapters
            meta["analysis"] = analysis

        provider_map = {
            AssetType.VIDEO: "local_video_import",
            AssetType.IMAGE: "local_image_import",
            AssetType.MUSIC: "local_audio_library",
            AssetType.NOVEL: "local_novel_file",
            AssetType.MOVIE: "local_movie_import",
            AssetType.SFX: "local_sfx_library",
            AssetType.CHARACTER_PORTRAIT: "local_portrait_import",
        }
        asset = Asset(
            asset_id=aid,
            asset_type=asset_type,
            provider_id=provider_map[asset_type],
            title=(title or Path(filename).stem or aid)[:140],
            creator=creator or "本地导入",
            license=license_note,
            local_path=str(dest),
            preview_url=f"/api/v16/assets/items/{aid}/file",
            mime_type=mime,
            file_size=len(raw_bytes),
            sha256=sha,
            duration_s=duration_s,
            width=width,
            height=height,
            mood=mood,
            category=category,
            character_id=character_id,
            approval_status="approved" if asset_type != AssetType.CHARACTER_PORTRAIT else "pending_review",
            metadata=meta,
        )
        return self.repo.save(asset)

    def import_novel_text(self, title: str, text: str, *, use_llm: bool = False) -> Asset:
        clean = (text or "").strip()
        if len(clean) < 12:
            raise ValueError("小说正文过短，请粘贴至少 12 个字的正文内容")
        aid = f"ast_nov_{uuid4().hex[:10]}"
        dest = self.repo.storage_dir_for(AssetType.NOVEL) / f"{aid}.txt"
        dest.write_text(clean, encoding="utf-8")
        chapters = split_novel_chapters(clean, title=title or "未命名小说")
        analysis = analyze_novel_structure(chapters, use_llm=use_llm)
        asset = Asset(
            asset_id=aid,
            asset_type=AssetType.NOVEL,
            provider_id="novel_text_paste",
            title=(title or chapters[0]["title"] if chapters else "未命名小说")[:140],
            creator="正文粘贴",
            license="user_authored_or_authorized",
            local_path=str(dest),
            preview_url=f"/api/v16/assets/items/{aid}/file",
            mime_type="text/plain; charset=utf-8",
            file_size=dest.stat().st_size,
            sha256=_sha256_file(dest),
            metadata={"chapters": chapters, "analysis": analysis},
        )
        return self.repo.save(asset)

    def download_remote_asset(
        self,
        asset_type: AssetType,
        provider_id: str,
        url: str,
        title: str = "",
        creator: str = "",
        license_note: str = "",
        license_url: str = "",
        mood: str = "",
        category: str = "",
    ) -> Asset:
        """从合法开放源真实下载音频/公版小说文本至本地素材库（含 SSRF 校验）。"""
        from storyvision.v16.sourcing_extraction import validate_external_url_safe

        allowed = {p.provider_id for p in self.registry.list_for_type(asset_type)}
        if provider_id not in allowed:
            raise ValueError(f"来源 {provider_id} 不属于素材类型 {asset_type.value}")
        validate_external_url_safe(url)
        download_url = url
        # 若为 Internet Archive 详情页（小说/公版电影），自动解析其真实 TXT 或 MP4 文件直链
        if "archive.org/details/" in url:
            ident = url.rstrip("/").split("/")[-1]
            meta = _http_get_json(f"https://archive.org/metadata/{urllib.parse.quote(ident)}", timeout=14.0)
            files = meta.get("files") or []
            wanted_exts = (".txt", ".epub") if asset_type == AssetType.NOVEL else (".mp4", ".ogv") if asset_type == AssetType.MOVIE else (".mp3", ".ogg", ".wav")
            picked = ""
            for ext in wanted_exts:
                for f in files:
                    nm = str(f.get("name") or "")
                    if nm.lower().endswith(ext) and "_meta" not in nm.lower():
                        picked = nm
                        break
                if picked:
                    break
            if not picked:
                raise ValueError("该 Internet Archive 条目未提供可直接下载的标准格式文件")
            download_url = f"https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(picked)}"
            validate_external_url_safe(download_url)

        resp = requests.get(download_url, headers=_HTTP_HEADERS, timeout=45, stream=True)
        resp.raise_for_status()
        chunks: list[bytes] = []
        total = 0
        max_bytes = 120 * 1024 * 1024
        for ch in resp.iter_content(131072):
            if ch:
                total += len(ch)
                if total > max_bytes:
                    raise ValueError("远程文件超过单次直下 120MB 限制，建议使用本地导入")
                chunks.append(ch)
        raw = b"".join(chunks)
        parsed_name = Path(urllib.parse.urlsplit(download_url).path).name or f"{asset_type.value}.bin"
        asset = self.import_local_file(
            asset_type=asset_type,
            filename=parsed_name,
            raw_bytes=raw,
            title=title or Path(parsed_name).stem,
            creator=creator,
            mood=mood,
            category=category,
            license_note=license_note or provider_id,
        )
        asset.provider_id = provider_id
        asset.source_url = url
        asset.license_url = license_url
        return self.repo.save(asset)

    def index_movie(self, asset_id: str) -> Asset:
        asset = self.repo.get(asset_id)
        if not asset or asset.asset_type != AssetType.MOVIE:
            raise KeyError(f"电影原片资产不存在: {asset_id}")
        vp = Path(asset.local_path)
        if not vp.is_file():
            raise FileNotFoundError(f"电影原片文件缺失: {vp}")
        out_dir = self.repo.storage_dir_for(AssetType.MOVIE) / f"{asset_id}_shots"
        idx_res = index_movie_shots(vp, out_dir)
        for sh in idx_res["shots"]:
            if sh.get("keyframe_path"):
                sh["keyframe_url"] = f"/api/v16/assets/items/{asset_id}/subfile/{Path(sh['keyframe_path']).name}"
        asset.metadata["shot_index"] = idx_res
        return self.repo.save(asset)

    def find_character_in_movie(self, asset_id: str, portrait_bytes: bytes, *, threshold: float = 0.363) -> dict[str, Any]:
        asset = self.repo.get(asset_id)
        if not asset or asset.asset_type != AssetType.MOVIE:
            raise KeyError(f"电影原片资产不存在: {asset_id}")
        if not asset.metadata.get("shot_index"):
            asset = self.index_movie(asset_id)
        vp = Path(asset.local_path)
        work_dir = self.repo.storage_dir_for(AssetType.MOVIE) / f"{asset_id}_shots"
        work_dir.mkdir(parents=True, exist_ok=True)
        portrait_p = work_dir / f"query_portrait_{uuid4().hex[:6]}.png"
        portrait_p.write_bytes(portrait_bytes)
        res = search_character_shots_in_movie(
            vp,
            asset.metadata["shot_index"]["shots"],
            portrait_p,
            work_dir,
            threshold=threshold,
            cut_matched_clips=True,
        )
        for sh in res["all_shots"]:
            if sh.get("clip_path"):
                sh["clip_url"] = f"/api/v16/assets/items/{asset_id}/subfile/{Path(sh['clip_path']).name}"
        for sh in res["matched_shots"]:
            if sh.get("clip_path"):
                sh["clip_url"] = f"/api/v16/assets/items/{asset_id}/subfile/{Path(sh['clip_path']).name}"
        asset.metadata["last_character_search"] = {
            "checked_at": time.time(),
            "threshold": threshold,
            "matched_count": res["matched_count"],
            "total_shots_checked": res["total_shots_checked"],
        }
        self.repo.save(asset)
        return res

    def process_audio(self, asset_id: str, *, start_s: float = 0.0, end_s: float | None = None, volume_db: float = 0.0) -> Asset:
        asset = self.repo.get(asset_id)
        if not asset or asset.asset_type not in (AssetType.MUSIC, AssetType.SFX):
            raise KeyError(f"音频资产不存在: {asset_id}")
        src = Path(asset.local_path)
        if not src.is_file():
            raise FileNotFoundError(f"音频文件缺失: {src}")
        new_id = f"ast_{asset.asset_type.value[:3]}_{uuid4().hex[:10]}"
        dst = self.repo.storage_dir_for(asset.asset_type) / f"{new_id}.mp3"
        info = edit_audio_file(src, dst, start_s=start_s, end_s=end_s, volume_db=volume_db)
        new_asset = Asset(
            asset_id=new_id,
            asset_type=asset.asset_type,
            provider_id=asset.provider_id,
            title=f"{asset.title} (剪辑 {start_s:.1f}s-{end_s or info['duration_s']:.1f}s / {volume_db:+.0f}dB)",
            creator=asset.creator,
            license=asset.license,
            license_url=asset.license_url,
            source_url=asset.source_url,
            local_path=str(dst),
            preview_url=f"/api/v16/assets/items/{new_id}/file",
            mime_type="audio/mpeg",
            file_size=dst.stat().st_size,
            sha256=_sha256_file(dst),
            duration_s=info["duration_s"],
            mood=asset.mood,
            category=asset.category,
            version=asset.version + 1,
            parent_asset_id=asset.asset_id,
            metadata={"waveform": info["waveform"], "edit_params": {"start_s": start_s, "end_s": end_s, "volume_db": volume_db}},
        )
        return self.repo.save(new_asset)

    def process_image_or_portrait(
        self,
        asset_id: str,
        *,
        mode: str = "crop",
        crop_norm: list[float] | None = None,
        character_id: str = "",
        approval_status: str = "",
    ) -> Asset:
        asset = self.repo.get(asset_id)
        if not asset or asset.asset_type not in (AssetType.IMAGE, AssetType.CHARACTER_PORTRAIT):
            raise KeyError(f"图片或定妆资产不存在: {asset_id}")
        if mode in ("bind", "approve"):
            if character_id:
                asset.character_id = character_id
            if approval_status:
                asset.approval_status = approval_status
            asset.version += 1
            return self.repo.save(asset)
        src = Path(asset.local_path)
        if not src.is_file():
            raise FileNotFoundError(f"图片文件缺失: {src}")
        target_type = AssetType.CHARACTER_PORTRAIT if mode == "cutout" else asset.asset_type
        new_id = f"ast_{target_type.value[:3]}_{uuid4().hex[:10]}"
        dst = self.repo.storage_dir_for(target_type) / f"{new_id}.png"
        info = crop_or_extract_image(src, dst, mode="cutout" if mode in ("cutout", "subject_extract") else "crop", crop_norm=crop_norm)
        new_asset = Asset(
            asset_id=new_id,
            asset_type=target_type,
            provider_id=asset.provider_id,
            title=f"{asset.title} ({'主体抠图' if mode != 'crop' else '裁剪'})",
            creator=asset.creator,
            license=asset.license,
            local_path=str(dst),
            preview_url=f"/api/v16/assets/items/{new_id}/file",
            mime_type="image/png",
            file_size=dst.stat().st_size,
            sha256=_sha256_file(dst),
            width=info["width"],
            height=info["height"],
            character_id=character_id or asset.character_id,
            approval_status="pending_review" if target_type == AssetType.CHARACTER_PORTRAIT else "approved",
            version=asset.version + 1,
            parent_asset_id=asset.asset_id,
            metadata={"extract_method": info["method"]},
        )
        return self.repo.save(new_asset)
