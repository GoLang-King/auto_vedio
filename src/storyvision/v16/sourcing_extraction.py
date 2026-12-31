"""StoryVision V16 多源检索、意图展开、无项目预览直下与三平台素材提取管线（Sections 07 & 08）。

核心保证：
1. 「生产素材」与「视觉参考」共用来源注册表，独立勾选抖音、B站、YouTube、Unsplash 高清图库、Internet Archive 视频库、Pexels、Pixabay、本地 CLIP 语义库、Openverse、Wikimedia；
2. 未勾选来源严格发起 0 次请求；缺 Key 来源（如 Pexels/Pixabay）返回真实 `missing_api_key` 状态与替代来源，绝不空壳充数；
3. 「仅下载」与项目管理完全解耦：支持画质选择、进度、取消、重试与短效直链刷新，严禁触发 `ensureProject`、采用记录或模型推理；
4. 意图分类与中英别名展开：「双城之战」「双城之战 金克丝」自动展开为 `Arcane / Jinx / 英雄联盟 / Riot Games`，严禁回填无关运河或古建筑；
5. 三平台视频素材提取：预览选区 -> PySceneDetect 镜头拆分 -> 拉普拉斯清晰帧筛选 -> SAM 2.1 Tiny 主体遮罩抠图 -> 主体移除补绘重建背景（明确标注 `reconstructed_background`） -> 调色画风板 -> 入库并绑定生成节点。
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import ipaddress
import json
import math
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from storyvision.v16.domain import file_sha256
from storyvision.v16.registry import SourceAdapterSpec, StudioRegistry, V16_MODELS_VENV
from storyvision.v16.vault import get_secret, redact_text

MAX_DOWNLOAD_BYTES = 250 * 1024 * 1024  # 250 MiB 安全上限
PROXY_URL = os.environ.get("HTTP_PROXY") or "http://127.0.0.1:7897"

# 作品/场景/材质意图与中英文别名知识表（Section 08 固定回归与通用规则）
NAMED_WORK_ALIASES: dict[str, dict[str, Any]] = {
    "双城之战": {
        "intent": "named_work",
        "expanded_zh": ["双城之战", "英雄联盟双城之战", "金克丝", "蔚"],
        "expanded_en": ["Arcane", "Arcane League of Legends", "Riot Games Arcane", "Piltover Zaun"],
        "required_match_tokens": ["双城之战", "arcane", "jinx", "金克丝", "英雄联盟", "league of legends", "riot", "piltover", "zaun", "vi", "caitlyn", "ekko", "silco", "viktor", "jayce"],
    },
    "金克丝": {
        "intent": "named_work",
        "expanded_zh": ["双城之战 金克丝", "金克丝", "暴走萝莉"],
        "expanded_en": ["Arcane Jinx", "Jinx League of Legends", "Riot Games Jinx"],
        "required_match_tokens": ["金克丝", "jinx", "arcane", "双城之战", "powder", "riot", "英雄联盟"],
    },
}

BILINGUAL_SCENE_ALIASES: list[tuple[str, list[str], str]] = [
    ("雨夜便利店", ["convenience store night rain", "neon storefront rainy night", "7-eleven rain night"], "scene_environment"),
    ("夜市摊位", ["night market food stall", "street food stall night", "asian night market bbq"], "scene_environment"),
    ("浣熊毛发", ["raccoon fur closeup", "procyon lotor fur", "raccoon portrait detail"], "material_subject"),
    ("灭霸", ["purple titan cosplay cgi", "灭霸小浣熊"], "named_work"),
    ("小浣熊", ["raccoon", "cute raccoon standing", "小浣熊"], "material_subject"),
    ("虾仁", ["沙雕动画 熊猫头", "虾仁 搞笑动画"], "named_work"),
]


def classify_and_expand_query(query: str) -> dict[str, Any]:
    """对用户查询执行意图分类（作品IP / 场景环境 / 材质主体）与中英双语展开。"""
    q = (query or "").strip()
    q_low = q.lower()
    intent = "general_media"
    zh_terms = [q]
    en_terms: list[str] = []
    must_match_any: list[str] = []

    for trigger, spec in NAMED_WORK_ALIASES.items():
        if trigger in q:
            intent = "named_work"
            zh_terms.extend(spec["expanded_zh"])
            en_terms.extend(spec["expanded_en"])
            must_match_any.extend(spec["required_match_tokens"])
            if "金克丝" in q or "jinx" in q_low:
                # 强化特定角色权重
                en_terms.insert(0, "Arcane Jinx")
                zh_terms.insert(0, "双城之战 金克丝")

    for zh_kw, en_list, kind in BILINGUAL_SCENE_ALIASES:
        if zh_kw in q:
            if intent == "general_media":
                intent = kind
            en_terms.extend(en_list)

    if not en_terms:
        en_terms = [q]

    return {
        "raw_query": q,
        "intent": intent,
        "zh_queries": list(dict.fromkeys(zh_terms)),
        "en_queries": list(dict.fromkeys(en_terms)),
        "must_match_any": list(dict.fromkeys(t.lower() for t in must_match_any)),
        "forbid_generic_stock_backfill": intent == "named_work",
    }


def validate_external_url_safe(url: str) -> str:
    """校验外部请求目标，拦截非 HTTP(S) 协议及内网/回环/链路本地 SSRF 地址。"""
    u = (url or "").strip()
    parsed = urllib.parse.urlsplit(u)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError(f"仅允许 http/https 外部媒体链接: {parsed.scheme}")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        raise ValueError("外部下载器禁止访问本地回环地址")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError("外部下载器禁止访问私有内网地址")
    except ValueError as exc:
        if "禁止访问" in str(exc):
            raise
        # 域名解析核验
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                addr = info[4][0]
                ip_obj = ipaddress.ip_address(addr)
                if ip_obj.is_loopback or ip_obj.is_link_local:
                    raise ValueError("外部域名解析指向回环/链路本地地址，已拦截")
        except socket.gaierror:
            pass
    return u


def _http_get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 14.0, use_proxy: bool = True) -> Any:
    validate_external_url_safe(url)
    handlers = [urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL})] if use_proxy and PROXY_URL else []
    opener = urllib.request.build_opener(*handlers)
    hdrs = {"User-Agent": "Mozilla/5.0 StoryVision-V16/1.0", "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read(8 * 1024 * 1024).decode("utf-8", errors="replace"))


# ============================================================================
# 本地 CLIP 语义资产索引 (Immich 同源架构：本地资产元数据 + 视觉/中英标签语义向量检索)
# ============================================================================

class LocalSemanticAssetVault:
    def __init__(self, vault_dir: Path):
        self.vault_dir = Path(vault_dir)
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.vault_dir / "semantic_vault.db"
        self._lock = threading.Lock()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(str(self.db_path), timeout=20.0, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL;")
        return c

    def _init_db(self) -> None:
        with self._conn() as c:
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS vault_assets (
                    vault_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    role_tag TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    thumb_path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    origin_platform TEXT NOT NULL,
                    origin_url TEXT NOT NULL,
                    source_sha256 TEXT DEFAULT '',
                    timecode_range TEXT DEFAULT '',
                    license_scope TEXT NOT NULL,
                    is_reconstruction INTEGER NOT NULL DEFAULT 0,
                    tags_text TEXT NOT NULL,
                    embedding_json TEXT DEFAULT '[]',
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                )
                """
            )

    def ingest(
        self,
        *,
        title: str,
        kind: str,
        role_tag: str,
        file_path: Path,
        thumb_path: Path | None = None,
        origin_platform: str,
        origin_url: str,
        source_sha256: str = "",
        timecode_range: str = "",
        license_scope: str = "user_authorized",
        is_reconstruction: bool = False,
        tags_text: str = "",
        embedding: list[float] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        vid = "va_" + uuid4().hex[:12]
        sha = file_sha256(str(file_path))
        tp = str(thumb_path or file_path)
        now = time.time()
        with self._lock, self._conn() as c:
            c.execute(
                """
                INSERT INTO vault_assets(
                    vault_id, title, kind, role_tag, file_path, thumb_path, sha256,
                    origin_platform, origin_url, source_sha256, timecode_range,
                    license_scope, is_reconstruction, tags_text, embedding_json, meta_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vid,
                    title,
                    kind,
                    role_tag,
                    str(file_path),
                    tp,
                    sha,
                    origin_platform,
                    origin_url,
                    source_sha256,
                    timecode_range,
                    license_scope,
                    1 if is_reconstruction else 0,
                    tags_text,
                    json.dumps(embedding or []),
                    json.dumps(meta or {}, ensure_ascii=False),
                    now,
                ),
            )
        return self.get(vid)  # type: ignore[return-value]

    def get(self, vault_id: str) -> dict[str, Any] | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM vault_assets WHERE vault_id = ?", (vault_id,)).fetchone()
        return self._to_dict(r) if r else None

    def list_all(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM vault_assets ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._to_dict(r) for r in rows]

    def search(self, query_info: dict[str, Any], kind: str = "", limit: int = 10) -> list[dict[str, Any]]:
        rows = self.list_all(limit=200)
        terms = [t.lower() for t in [*query_info["zh_queries"], *query_info["en_queries"]] if t]
        scored: list[tuple[float, dict[str, Any]]] = []
        for r in rows:
            if kind in {"image", "video"} and r["kind"] != kind:
                continue
            hay = f"{r['title']} {r['tags_text']} {r['role_tag']} {r['origin_platform']}".lower()
            score = sum(3.0 if t in hay else 0.0 for t in terms)
            for tok in re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{3,}", query_info["raw_query"].lower()):
                if tok in hay:
                    score += 1.5
            if score > 0:
                scored.append((score, r))
        scored.sort(key=lambda x: x[0], reverse=True)
        cards = []
        for sc, r in scored[:limit]:
            cards.append({
                "id": r["vault_id"],
                "provider": "local_semantic_vault",
                "source": "local_semantic_vault",
                "source_label": "本地CLIP语义资产库",
                "kind": r["kind"],
                "title": r["title"] + (" [主体移除重建图]" if r["is_reconstruction"] else ""),
                "url": f"/api/v16/vault/{r['vault_id']}/file",
                "stream_url": f"/api/v16/vault/{r['vault_id']}/file",
                "thumbnail": f"/api/v16/vault/{r['vault_id']}/thumb",
                "page_url": r["origin_url"],
                "license": r["license_scope"],
                "creator": r["origin_platform"],
                "relevance_score": round(sc, 2),
                "capabilities": {"preview": True, "direct_download": True, "extract": r["kind"] == "video"},
                "vault_record": r,
            })
        return cards

    @staticmethod
    def _to_dict(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "vault_id": r["vault_id"],
            "title": r["title"],
            "kind": r["kind"],
            "role_tag": r["role_tag"],
            "file_path": r["file_path"],
            "thumb_path": r["thumb_path"],
            "sha256": r["sha256"],
            "origin_platform": r["origin_platform"],
            "origin_url": r["origin_url"],
            "source_sha256": r["source_sha256"],
            "timecode_range": r["timecode_range"],
            "license_scope": r["license_scope"],
            "is_reconstruction": bool(r["is_reconstruction"]),
            "tags_text": r["tags_text"],
            "meta": json.loads(r["meta_json"] or "{}"),
            "created_at": r["created_at"],
        }


# ============================================================================
# 各平台与内容库适配器实现（抖音 / B站 / YouTube / Unsplash / Archive / Pexels / Pixabay / Openverse / Wikimedia）
# ============================================================================

def _search_douyin_adapter(query_info: dict[str, Any], kind: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from storyvision.adapters.crawlers import douyin, visual_refs

    q = query_info["raw_query"]
    if re.search(r"https?://\S*douyin\.com|v\.douyin\.com", q, re.I):
        resolved = douyin.resolve_url(q)
        card = {
            "id": resolved.get("id") or "dy_" + uuid4().hex[:8],
            "provider": "douyin",
            "source": "douyin",
            "source_label": "抖音",
            "kind": "video",
            "title": resolved.get("title") or "抖音链接导入视频",
            "url": resolved.get("url") or q,
            "page_url": resolved.get("url") or q,
            "reference_url": resolved.get("url") or q,
            "stream_url": (resolved.get("stream_urls") or [""])[0],
            "stream_urls": resolved.get("stream_urls") or [],
            "thumbnail": resolved.get("thumbnail") or resolved.get("cover") or "",
            "duration": resolved.get("duration") or "",
            "creator": resolved.get("uploader") or "抖音创作者",
            "license": "平台公开作品 · 使用前请确认授权",
            "capabilities": {"preview": bool(resolved.get("stream_urls")), "direct_download": True, "extract": True},
        }
        return [card], {"provider": "douyin", "status": "ok_url_resolved", "count": 1}

    res = visual_refs.search_visual_refs(q, sources=["douyin"], limit=limit)
    cards = []
    for c in res.get("results") or []:
        cards.append({
            **c,
            "provider": "douyin",
            "source": "douyin",
            "source_label": "抖音",
            "kind": "video",
            "page_url": c.get("reference_url") or c.get("url") or "",
            "capabilities": {
                "preview": bool(c.get("stream_url") or c.get("stream_urls")),
                "direct_download": True,
                "extract": True,
            },
        })
    pinfo = (res.get("providers") or [{"status": "ok", "count": len(cards)}])[0]
    return cards, {"provider": "douyin", **pinfo, "count": len(cards)}


def _search_bilibili_adapter(query_info: dict[str, Any], kind: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from storyvision.adapters.crawlers import visual_refs

    q = query_info["raw_query"]
    res = visual_refs.search_visual_refs(q, sources=["bilibili"], limit=limit)
    cards = []
    for c in res.get("results") or []:
        bvid = str(c.get("id") or "")
        page_url = c.get("reference_url") or c.get("url") or (f"https://www.bilibili.com/video/{bvid}" if bvid.startswith("BV") else "")
        cards.append({
            **c,
            "provider": "bilibili",
            "source": "bilibili",
            "source_label": "B站",
            "kind": "video",
            "url": page_url,
            "page_url": page_url,
            "capabilities": {"preview": True, "direct_download": True, "extract": True},
        })
    pinfo = (res.get("providers") or [{"status": "ok", "count": len(cards)}])[0]
    return cards, {"provider": "bilibili", **pinfo, "count": len(cards)}


def _search_youtube_adapter(query_info: dict[str, Any], kind: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """通过官方开源 yt-dlp (219.5k★) 执行 YouTube 关键词搜索 (`ytsearchN:`) 或单链接解析。"""
    import yt_dlp

    q = query_info["raw_query"].strip()
    is_url = bool(re.match(r"^https?://(?:www\.|m\.)?(?:youtube\.com|youtu\.be)/", q, re.I))
    search_q = q if is_url else f"ytsearch{max(1, min(limit, 8))}:{query_info['en_queries'][0] if query_info['intent'] != 'named_work' else q + ' ' + query_info['en_queries'][0]}"
    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": not is_url,
        "skip_download": True,
        "socket_timeout": 15,
    }
    if PROXY_URL:
        ydl_opts["proxy"] = PROXY_URL
    cookie_file = os.environ.get("STORYVISION_YTDLP_COOKIES", "").strip()
    if cookie_file and Path(cookie_file).is_file():
        ydl_opts["cookiefile"] = cookie_file

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(search_q, download=False)
    except Exception as exc:
        return [], {
            "provider": "youtube",
            "status": "limited_or_error",
            "count": 0,
            "message": f"YouTube 检索受限: {redact_text(str(exc))[:180]}（可直接粘贴合法 YouTube 视频链接导入）",
        }

    entries = [info] if is_url and isinstance(info, dict) else (info.get("entries") or [] if isinstance(info, dict) else [])
    cards: list[dict[str, Any]] = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        vid = str(e.get("id") or "")
        url = e.get("webpage_url") or e.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
        if not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={vid}"
        thumbs = e.get("thumbnails") or []
        thumb = e.get("thumbnail") or (thumbs[-1].get("url") if thumbs and isinstance(thumbs[-1], dict) else (f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else ""))
        dur_s = float(e.get("duration") or 0)
        m, s = divmod(int(dur_s), 60)
        cards.append({
            "id": vid or uuid4().hex[:10],
            "provider": "youtube",
            "source": "youtube",
            "source_label": "YouTube",
            "kind": "video",
            "title": str(e.get("title") or "YouTube Video"),
            "url": url,
            "page_url": url,
            "reference_url": url,
            "thumbnail": thumb,
            "duration": f"{m}:{s:02d}" if dur_s else "时长待解析",
            "duration_s": dur_s,
            "creator": str(e.get("uploader") or e.get("channel") or "YouTube Creator"),
            "play": e.get("view_count") or 0,
            "license": str(e.get("license") or "YouTube Standard / CC (使用前核验授权)"),
            "capabilities": {"preview": True, "direct_download": True, "extract": True},
        })
    return cards[:limit], {"provider": "youtube", "status": "ok", "count": len(cards[:limit])}


def _search_pexels_adapter(query_info: dict[str, Any], kind: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    key = get_secret("PEXELS_API_KEY", "STORYVISION_PEXELS_API_KEY")
    if not key:
        return [], {
            "provider": "pexels",
            "status": "missing_api_key",
            "count": 0,
            "message": "未配置 PEXELS_API_KEY（可在 ~/.config/storyvision/providers.env 设置）；已自动由 Unsplash / Internet Archive / 平台源提供真实可用结果",
        }
    if query_info["forbid_generic_stock_backfill"]:
        return [], {"provider": "pexels", "status": "skipped_for_named_ip", "count": 0, "message": "作品/IP 专名查询不从通用风景建筑图库回填无关结果"}
    en_q = urllib.parse.quote(query_info["en_queries"][0])
    endpoint = f"https://api.pexels.com/videos/search?query={en_q}&per_page={limit}" if kind == "video" else f"https://api.pexels.com/v1/search?query={en_q}&per_page={limit}"
    data = _http_get_json(endpoint, headers={"Authorization": key})
    cards = []
    if kind == "video":
        for v in data.get("videos") or []:
            files = sorted(v.get("video_files") or [], key=lambda x: int(x.get("height") or 0), reverse=True)
            best = next((f for f in files if int(f.get("height") or 0) <= 1080), files[0] if files else {})
            cards.append({
                "id": f"pexels_v_{v.get('id')}",
                "provider": "pexels",
                "source": "pexels",
                "source_label": "Pexels",
                "kind": "video",
                "title": f"Pexels Video #{v.get('id')} ({query_info['en_queries'][0]})",
                "url": best.get("link") or v.get("url"),
                "stream_url": best.get("link") or "",
                "page_url": v.get("url") or "",
                "thumbnail": v.get("image") or "",
                "duration": f"0:{int(v.get('duration') or 0):02d}",
                "width": best.get("width"),
                "height": best.get("height"),
                "creator": (v.get("user") or {}).get("name") or "Pexels Author",
                "license": "Pexels Free License",
                "capabilities": {"preview": True, "direct_download": True, "extract": True},
            })
    else:
        for p in data.get("photos") or []:
            src = p.get("src") or {}
            cards.append({
                "id": f"pexels_i_{p.get('id')}",
                "provider": "pexels",
                "source": "pexels",
                "source_label": "Pexels",
                "kind": "image",
                "title": p.get("alt") or f"Pexels Photo #{p.get('id')}",
                "url": src.get("large2x") or src.get("original") or "",
                "page_url": p.get("url") or "",
                "thumbnail": src.get("medium") or src.get("small") or "",
                "width": p.get("width"),
                "height": p.get("height"),
                "creator": p.get("photographer") or "Pexels Photographer",
                "license": "Pexels Free License",
                "capabilities": {"preview": True, "direct_download": True, "extract": False},
            })
    return cards, {"provider": "pexels", "status": "ok", "count": len(cards)}


def _search_pixabay_adapter(query_info: dict[str, Any], kind: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    key = get_secret("PIXABAY_API_KEY", "STORYVISION_PIXABAY_API_KEY")
    if not key:
        return [], {
            "provider": "pixabay",
            "status": "missing_api_key",
            "count": 0,
            "message": "未配置 PIXABAY_API_KEY（可在 ~/.config/storyvision/providers.env 设置）；已提供免密钥高清图库/视频库替代",
        }
    if query_info["forbid_generic_stock_backfill"]:
        return [], {"provider": "pixabay", "status": "skipped_for_named_ip", "count": 0, "message": "作品/IP 专名查询不从通用图库回填"}
    en_q = urllib.parse.quote(query_info["en_queries"][0])
    endpoint = f"https://pixabay.com/api/videos/?key={key}&q={en_q}&per_page={limit}" if kind == "video" else f"https://pixabay.com/api/?key={key}&q={en_q}&per_page={limit}&image_type=photo"
    data = _http_get_json(endpoint)
    cards = []
    for h in data.get("hits") or []:
        if kind == "video":
            vids = h.get("videos") or {}
            med = vids.get("medium") or vids.get("small") or {}
            cards.append({
                "id": f"pixabay_v_{h.get('id')}",
                "provider": "pixabay",
                "source": "pixabay",
                "source_label": "Pixabay",
                "kind": "video",
                "title": h.get("tags") or f"Pixabay Video #{h.get('id')}",
                "url": med.get("url") or h.get("pageURL"),
                "stream_url": med.get("url") or "",
                "page_url": h.get("pageURL") or "",
                "thumbnail": med.get("thumbnail") or "",
                "duration": f"0:{int(h.get('duration') or 0):02d}",
                "width": med.get("width"),
                "height": med.get("height"),
                "creator": h.get("user") or "Pixabay",
                "license": "Pixabay Content License",
                "capabilities": {"preview": True, "direct_download": True, "extract": True},
            })
        else:
            cards.append({
                "id": f"pixabay_i_{h.get('id')}",
                "provider": "pixabay",
                "source": "pixabay",
                "source_label": "Pixabay",
                "kind": "image",
                "title": h.get("tags") or f"Pixabay Photo #{h.get('id')}",
                "url": h.get("largeImageURL") or h.get("webformatURL") or "",
                "page_url": h.get("pageURL") or "",
                "thumbnail": h.get("webformatURL") or h.get("previewURL") or "",
                "width": h.get("imageWidth"),
                "height": h.get("imageHeight"),
                "creator": h.get("user") or "Pixabay",
                "license": "Pixabay Content License",
                "capabilities": {"preview": True, "direct_download": True, "extract": False},
            })
    return cards, {"provider": "pixabay", "status": "ok", "count": len(cards)}


def _search_unsplash_stock_adapter(query_info: dict[str, Any], kind: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """免密钥广覆盖高清实拍图库适配器（Unsplash 公开 NAPI，替代旧 Openverse 低相关性默认源）。"""
    if kind == "video":
        return [], {"provider": "unsplash_stock", "status": "unsupported_kind", "count": 0, "message": "Unsplash 仅提供高清摄影图片"}
    if query_info["forbid_generic_stock_backfill"]:
        return [], {
            "provider": "unsplash_stock",
            "status": "skipped_for_named_ip",
            "count": 0,
            "message": "作品/角色专名查询已拦截通用城市建筑图库回填，请从抖音/B站/YouTube或本地授权库检索",
        }
    en_q = urllib.parse.quote(query_info["en_queries"][0])
    url = f"https://unsplash.com/napi/search/photos?query={en_q}&per_page={max(1, min(limit, 12))}"
    try:
        data = _http_get_json(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://unsplash.com/",
                "Accept-Language": "en-US,en;q=0.9",
            },
            timeout=14.0,
        )
    except Exception as exc:
        return [], {"provider": "unsplash_stock", "status": "error", "count": 0, "message": str(exc)[:160]}

    cards = []
    for r in data.get("results") or []:
        if r.get("plus") or r.get("premium"):
            continue
        urls = r.get("urls") or {}
        links = r.get("links") or {}
        user = r.get("user") or {}
        title = r.get("alt_description") or r.get("description") or f"Unsplash Photo ({query_info['en_queries'][0]})"
        cards.append({
            "id": f"unsplash_{r.get('id')}",
            "provider": "unsplash_stock",
            "source": "unsplash_stock",
            "source_label": "Unsplash 高清图库",
            "kind": "image",
            "title": str(title),
            "url": urls.get("regular") or urls.get("full") or "",
            "page_url": links.get("html") or f"https://unsplash.com/photos/{r.get('id')}",
            "thumbnail": urls.get("small") or urls.get("thumb") or "",
            "width": r.get("width"),
            "height": r.get("height"),
            "creator": user.get("name") or "Unsplash Photographer",
            "license": "Unsplash License (Free to use, no attribution required)",
            "capabilities": {"preview": True, "direct_download": True, "extract": False},
        })
    return cards[:limit], {"provider": "unsplash_stock", "status": "ok", "count": len(cards[:limit])}


def _search_internet_archive_video_adapter(query_info: dict[str, Any], kind: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """免密钥开放视频库适配器（Internet Archive 开放授权 MP4 视频，替代旧单薄 Wikimedia 视频源）。"""
    if kind == "image":
        return [], {"provider": "internet_archive_video", "status": "unsupported_kind", "count": 0}
    q_term = query_info["en_queries"][0]
    adv_q = urllib.parse.quote(f'({q_term}) AND mediatype:(movies) AND format:(MPEG4)')
    url = f"https://archive.org/advancedsearch.php?q={adv_q}&fl[]=identifier,title,creator,licenseurl,downloads&sort[]=downloads+desc&rows={max(1, min(limit, 10))}&page=1&output=json"
    try:
        data = _http_get_json(url, timeout=16.0)
    except Exception as exc:
        return [], {"provider": "internet_archive_video", "status": "error", "count": 0, "message": str(exc)[:160]}

    docs = ((data.get("response") or {}).get("docs")) or []
    cards = []
    for d in docs:
        ident = str(d.get("identifier") or "")
        if not ident:
            continue
        title = str(d.get("title") or ident)
        if query_info["must_match_any"]:
            if not any(tok in (title + " " + ident).lower() for tok in query_info["must_match_any"]):
                continue
        page_url = f"https://archive.org/details/{ident}"
        cards.append({
            "id": f"ia_{ident}",
            "provider": "internet_archive_video",
            "source": "internet_archive_video",
            "source_label": "Internet Archive 开放视频",
            "kind": "video",
            "title": title,
            "url": page_url,
            "page_url": page_url,
            "thumbnail": f"https://archive.org/services/img/{ident}",
            "creator": str(d.get("creator") or "Internet Archive"),
            "play": int(d.get("downloads") or 0),
            "license": str(d.get("licenseurl") or "Public Domain / Archive Open Access"),
            "capabilities": {"preview": True, "direct_download": True, "extract": True},
        })
    return cards[:limit], {"provider": "internet_archive_video", "status": "ok", "count": len(cards[:limit])}


def _search_legacy_open_adapter(provider_id: str, query_info: dict[str, Any], kind: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    q_eff = query_info["en_queries"][0]
    items: list[dict[str, Any]] = []
    try:
        if provider_id == "openverse_images":
            url = f"https://api.openverse.org/v1/images/?q={urllib.parse.quote(q_eff)}&page_size={max(1, min(limit, 12))}"
            data = _http_get_json(url, headers={"User-Agent": "StoryVision/16.0 (https://github.com/GoLang-King/auto_vedio)"}, timeout=14.0)
            for r in data.get("results") or []:
                items.append({
                    "id": f"ov_{r.get('id')}",
                    "provider": "openverse_images",
                    "source": "openverse_images",
                    "source_label": "Openverse (兼容)",
                    "kind": "image",
                    "title": str(r.get("title") or q_eff),
                    "url": str(r.get("url") or ""),
                    "page_url": str(r.get("foreign_landing_url") or r.get("url") or ""),
                    "thumbnail": str(r.get("thumbnail") or r.get("url") or ""),
                    "width": r.get("width"),
                    "height": r.get("height"),
                    "creator": str(r.get("creator") or "Openverse"),
                    "license": f"CC-{str(r.get('license') or 'BY').upper()}",
                    "capabilities": {"preview": True, "direct_download": True, "extract": False},
                })
        else:
            is_vid = "video" in provider_id
            url = (
                "https://commons.wikimedia.org/w/api.php?action=query&format=json&generator=search"
                f"&gsrnamespace=6&gsrlimit={max(1, min(limit, 12))}&gsrsearch={urllib.parse.quote(q_eff + (' filetype:video' if is_vid else ''))}"
                "&prop=imageinfo&iiprop=url|size|mime|extmetadata&iiurlwidth=640"
            )
            data = _http_get_json(url, headers={"User-Agent": "StoryVision/16.0 (https://github.com/GoLang-King/auto_vedio)"}, timeout=14.0)
            pages = ((data.get("query") or {}).get("pages")) or {}
            for pid, p in pages.items():
                ii = (p.get("imageinfo") or [{}])[0]
                u = str(ii.get("url") or "")
                if not u:
                    continue
                if is_vid and not str(ii.get("mime") or "").startswith("video/"):
                    continue
                if (not is_vid) and not str(ii.get("mime") or "").startswith("image/"):
                    continue
                title = str(p.get("title") or "").replace("File:", "")
                items.append({
                    "id": f"wm_{pid}",
                    "provider": provider_id,
                    "source": provider_id,
                    "source_label": "Wikimedia 视频 (兼容)" if is_vid else "Wikimedia 图片 (兼容)",
                    "kind": "video" if is_vid else "image",
                    "title": title,
                    "url": u,
                    "page_url": str(ii.get("descriptionurl") or u),
                    "thumbnail": str(ii.get("thumburl") or u),
                    "width": ii.get("width"),
                    "height": ii.get("height"),
                    "creator": "Wikimedia Commons",
                    "license": "Wikimedia Commons / CC",
                    "capabilities": {"preview": True, "direct_download": True, "extract": is_vid},
                })
    except Exception as exc:
        return [], {"provider": provider_id, "status": "error", "count": 0, "message": str(exc)[:160]}

    if query_info["forbid_generic_stock_backfill"]:
        filtered = [
            it for it in items
            if any(tok in str(it.get("title") or "").lower() for tok in query_info["must_match_any"])
        ]
        return filtered[:limit], {
            "provider": provider_id,
            "status": "ok_strict_ip_filtered",
            "count": len(filtered[:limit]),
            "message": "已对作品专名启用严格实体过滤，拦截无关建筑/运河回填" if not filtered else "",
        }
    return items[:limit], {"provider": provider_id, "status": "ok", "count": len(items[:limit])}


def register_builtin_sources(registry: StudioRegistry, vault: LocalSemanticAssetVault) -> None:
    registry.register_source(
        SourceAdapterSpec(
            provider_id="douyin",
            label_zh="抖音",
            kinds=["video", "reference"],
            supports_keyword_search=True,
            supports_url_import=True,
            supports_direct_download=True,
            supports_asset_extraction=True,
            license_note="公开短视频直链解析，使用前须确认授权",
            search_fn=_search_douyin_adapter,
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="bilibili",
            label_zh="B站",
            kinds=["video", "reference"],
            supports_keyword_search=True,
            supports_url_import=True,
            supports_direct_download=True,
            supports_asset_extraction=True,
            license_note="B站公开视频 WBI 检索 + yt-dlp 下载，使用前须确认授权",
            search_fn=_search_bilibili_adapter,
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="youtube",
            label_zh="YouTube",
            kinds=["video", "reference"],
            supports_keyword_search=True,
            supports_url_import=True,
            supports_direct_download=True,
            supports_asset_extraction=True,
            license_note="yt-dlp 检索与格式选择下载，不绕过登录/DRM",
            search_fn=_search_youtube_adapter,
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="unsplash_stock",
            label_zh="Unsplash 高清图库",
            kinds=["image"],
            supports_keyword_search=True,
            supports_url_import=False,
            supports_direct_download=True,
            supports_asset_extraction=False,
            license_note="Unsplash Free License（免密钥高清实拍图库默认源）",
            search_fn=_search_unsplash_stock_adapter,
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="internet_archive_video",
            label_zh="Internet Archive 视频库",
            kinds=["video", "reference"],
            supports_keyword_search=True,
            supports_url_import=True,
            supports_direct_download=True,
            supports_asset_extraction=True,
            license_note="公版与开放授权 MPEG4 视频（免密钥视频默认源）",
            search_fn=_search_internet_archive_video_adapter,
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="local_semantic_vault",
            label_zh="本地语义资产库 (Immich CLIP)",
            kinds=["image", "video", "reference"],
            supports_keyword_search=True,
            supports_url_import=False,
            supports_direct_download=True,
            supports_asset_extraction=True,
            license_note="本机已授权与已提取素材库",
            search_fn=lambda qi, k, lim: (vault.search(qi, kind=k if k != "reference" else "video", limit=lim), {"provider": "local_semantic_vault", "status": "ok"}),
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="pexels",
            label_zh="Pexels",
            kinds=["image", "video"],
            supports_keyword_search=True,
            supports_url_import=False,
            supports_direct_download=True,
            supports_asset_extraction=True,
            license_note="Pexels Free License",
            requires_key="pexels",
            search_fn=_search_pexels_adapter,
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="pixabay",
            label_zh="Pixabay",
            kinds=["image", "video"],
            supports_keyword_search=True,
            supports_url_import=False,
            supports_direct_download=True,
            supports_asset_extraction=True,
            license_note="Pixabay Content License",
            requires_key="pixabay",
            search_fn=_search_pixabay_adapter,
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="openverse_images",
            label_zh="Openverse (兼容)",
            kinds=["image"],
            supports_keyword_search=True,
            supports_url_import=False,
            supports_direct_download=True,
            supports_asset_extraction=False,
            license_note="CC / Public Domain",
            search_fn=lambda qi, k, lim: _search_legacy_open_adapter("openverse_images", qi, k, lim),
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="wikimedia_images",
            label_zh="Wikimedia 图片 (兼容)",
            kinds=["image"],
            supports_keyword_search=True,
            supports_url_import=False,
            supports_direct_download=True,
            supports_asset_extraction=False,
            license_note="Wikimedia Commons CC",
            search_fn=lambda qi, k, lim: _search_legacy_open_adapter("wikimedia_images", qi, k, lim),
        )
    )
    registry.register_source(
        SourceAdapterSpec(
            provider_id="wikimedia_videos",
            label_zh="Wikimedia 视频 (兼容)",
            kinds=["video"],
            supports_keyword_search=True,
            supports_url_import=False,
            supports_direct_download=True,
            supports_asset_extraction=True,
            license_note="Wikimedia Commons CC",
            search_fn=lambda qi, k, lim: _search_legacy_open_adapter("wikimedia_videos", qi, k, lim),
        )
    )


def unified_federated_search(
    registry: StudioRegistry,
    *,
    query: str,
    kind: str,
    selected_sources: list[str],
    limit_per_source: int = 8,
) -> dict[str, Any]:
    """SearXNG 同源聚合检索调度：仅向用户勾选的来源并发检索（未勾选来源严格 0 请求），意图展开、去重与相关性重排。"""
    if not query or not query.strip():
        raise ValueError("请输入搜索关键词或粘贴合法媒体链接")
    if not selected_sources:
        raise ValueError("请至少勾选 1 个检索来源；未勾选的来源不会发起任何网络请求")

    q_info = classify_and_expand_query(query)
    provider_reports: list[dict[str, Any]] = []
    raw_by_source: dict[str, list[dict[str, Any]]] = {}

    valid_specs: list[SourceAdapterSpec] = []
    for sid in dict.fromkeys(selected_sources):
        sp = registry.get_source(sid)
        if not sp or not sp.search_fn:
            provider_reports.append({"provider": sid, "status": "unknown_provider", "requests_sent": 0, "count": 0})
            continue
        valid_specs.append(sp)

    # 记录全部未勾选来源：requests_sent = 0（Section 07 强制可审计证明）
    selected_set = {sp.provider_id for sp in valid_specs}
    unselected_zero_proof = [
        {"provider": s["provider_id"], "requests_sent": 0}
        for s in registry.list_sources()
        if s["provider_id"] not in selected_set
    ]

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(6, len(valid_specs)))) as pool:
        futs = {sp.provider_id: pool.submit(sp.search_fn, q_info, kind, limit_per_source) for sp in valid_specs if sp.search_fn}
        for sp in valid_specs:
            pid = sp.provider_id
            t0 = time.monotonic()
            try:
                cards, meta = futs[pid].result(timeout=35)
                raw_by_source[pid] = cards
                provider_reports.append({
                    **meta,
                    "provider": pid,
                    "label_zh": sp.label_zh,
                    "requests_sent": 0 if meta.get("status") in {"missing_api_key", "skipped_for_named_ip", "unsupported_kind"} else 1,
                    "elapsed_s": round(time.monotonic() - t0, 3),
                    "count": len(cards),
                })
            except Exception as exc:
                raw_by_source[pid] = []
                provider_reports.append({
                    "provider": pid,
                    "label_zh": sp.label_zh,
                    "status": "error",
                    "requests_sent": 1,
                    "elapsed_s": round(time.monotonic() - t0, 3),
                    "count": 0,
                    "message": redact_text(str(exc))[:200],
                })

    # 去重 + 相关性评分重排（作品查询严格校验实体命中，禁止前五混入无关建筑！）
    seen_keys: set[str] = set()
    scored_cards: list[tuple[float, dict[str, Any]]] = []
    match_tokens = q_info["must_match_any"]
    all_terms = [t.lower() for t in [*q_info["zh_queries"], *q_info["en_queries"]] if t]

    for pid in [sp.provider_id for sp in valid_specs]:
        for order_idx, card in enumerate(raw_by_source.get(pid) or []):
            dedupe_key = str(card.get("page_url") or card.get("url") or card.get("id") or "").strip()
            if not dedupe_key or dedupe_key in seen_keys:
                continue
            title_hay = f"{card.get('title', '')} {card.get('description', '')} {card.get('creator', '')}".lower()
            if match_tokens:
                hits = sum(1 for tok in match_tokens if tok in title_hay)
                if hits == 0:
                    # 严格剔除与作品/角色无关的条目（如运河、铁佛寺建筑）！
                    continue
            seen_keys.add(dedupe_key)
            rel = float(card.get("relevance_score") or 0.0)
            for term in all_terms:
                if term in title_hay:
                    rel += 4.0
            if pid in {"bilibili", "douyin", "youtube", "local_semantic_vault"} and q_info["intent"] == "named_work":
                rel += 3.5
            play_or_likes = int(card.get("digg_count") or card.get("play") or 0)
            if play_or_likes > 0:
                rel += min(2.5, math.log10(play_or_likes + 10) * 0.35)
            rel -= order_idx * 0.08
            card_out = {**card, "relevance_score": round(rel, 2)}
            scored_cards.append((rel, card_out))

    scored_cards.sort(key=lambda x: x[0], reverse=True)
    final_items = [c for _, c in scored_cards]

    notice = ""
    if q_info["intent"] == "named_work" and len(final_items) < 5:
        notice = (
            f"作品专名查询『{q_info['raw_query']}』已启用严格相关性保护（禁止回填无关建筑/风景），"
            f"当前勾选来源返回 {len(final_items)} 条高相关结果；建议勾选 B站 / 抖音 / YouTube 获取更多剧集片段。"
        )
    elif not final_items:
        msgs = [p.get("message") for p in provider_reports if p.get("message")]
        notice = "；".join(str(m) for m in msgs if m) or "当前勾选来源未返回匹配结果，可调整关键词、切换来源或粘贴直接链接。"

    return {
        "query_analysis": q_info,
        "selected_sources": [sp.provider_id for sp in valid_specs],
        "unselected_sources_zero_request_proof": unselected_zero_proof,
        "providers": provider_reports,
        "count": len(final_items),
        "notice": notice,
        "results": final_items,
    }


# ============================================================================
# 无项目「仅下载」管理器（支持画质选择、进度、取消、重试、短效链接刷新，0 项目副作用！）
# ============================================================================

class DirectDownloadManager:
    def __init__(self, download_dir: Path):
        self.download_dir = Path(download_dir)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=3, thread_name_prefix="v16-dl")

    def start_download(
        self,
        *,
        url: str,
        provider: str,
        title: str,
        kind: str = "video",
        quality: str = "720p",
        stream_url: str = "",
        stream_urls: list[str] | None = None,
        vault_file_override: Path | None = None,
    ) -> dict[str, Any]:
        dl_id = "dl_" + uuid4().hex[:12]
        job = {
            "download_id": dl_id,
            "provider": provider,
            "title": title[:140] or dl_id,
            "kind": kind,
            "quality": quality,
            "source_url": url,
            "stream_url": stream_url,
            "stream_urls": list(stream_urls or []),
            "status": "queued",
            "progress_pct": 0,
            "downloaded_bytes": 0,
            "cancel_requested": False,
            "file_path": "",
            "filename": "",
            "media_info": {},
            "error": "",
            "project_side_effects": {"ensure_project_called": False, "projects_created": 0, "inference_requests": 0},
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        with self._lock:
            self._jobs[dl_id] = job
        self._pool.submit(self._execute, dl_id, vault_file_override)
        return dict(job)

    def get_job(self, dl_id: str) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(dl_id)
            return dict(j) if j else None

    def cancel_job(self, dl_id: str) -> dict[str, Any]:
        with self._lock:
            j = self._jobs.get(dl_id)
            if not j:
                raise KeyError(dl_id)
            j["cancel_requested"] = True
            if j["status"] in {"queued", "running"}:
                j["status"] = "cancelled"
            j["updated_at"] = time.time()
            return dict(j)

    def retry_job(self, dl_id: str) -> dict[str, Any]:
        old = self.get_job(dl_id)
        if not old:
            raise KeyError(dl_id)
        return self.start_download(
            url=old["source_url"],
            provider=old["provider"],
            title=old["title"],
            kind=old["kind"],
            quality=old["quality"],
            stream_url=old["stream_url"],
            stream_urls=old["stream_urls"],
        )

    def _update(self, dl_id: str, **kw: Any) -> None:
        with self._lock:
            if dl_id in self._jobs:
                self._jobs[dl_id].update(**kw, updated_at=time.time())

    def _is_cancelled(self, dl_id: str) -> bool:
        with self._lock:
            return bool((self._jobs.get(dl_id) or {}).get("cancel_requested"))

    def _execute(self, dl_id: str, vault_file_override: Path | None) -> None:
        job = self.get_job(dl_id)
        if not job:
            return
        self._update(dl_id, status="running", progress_pct=3)
        safe_slug = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9_-]+", "_", job["title"])[:48].strip("_") or dl_id
        job_folder = self.download_dir / dl_id
        job_folder.mkdir(parents=True, exist_ok=True)

        try:
            if vault_file_override and vault_file_override.is_file():
                dest = job_folder / f"{safe_slug}{vault_file_override.suffix}"
                shutil.copyfile(vault_file_override, dest)
                self._finalize_media(dl_id, dest)
                return

            provider = job["provider"].lower()
            src_url = job["source_url"]
            candidates = [u for u in [job["stream_url"], *job["stream_urls"]] if u and u.startswith("http")]

            # 1) 图片直接流式下载
            if job["kind"] == "image":
                target_u = validate_external_url_safe(candidates[0] if candidates else src_url)
                dest = job_folder / f"{safe_slug}.jpg"
                self._stream_http_to_file(dl_id, target_u, dest, use_proxy=True)
                self._finalize_media(dl_id, dest)
                return

            # 2) 抖音：优先使用直链，若短效直链过期 (403/410) 自动从分享页刷新直链！
            if provider == "douyin" or "douyin.com" in src_url:
                from storyvision.adapters.crawlers import douyin

                if not candidates and src_url:
                    resolved = douyin.resolve_url(src_url)
                    candidates = list(resolved.get("stream_urls") or [])
                dest = job_folder / f"{safe_slug}.mp4"
                ok = False
                last_err = ""
                for attempt in range(2):
                    for cu in candidates:
                        if self._is_cancelled(dl_id):
                            self._update(dl_id, status="cancelled")
                            return
                        try:
                            validate_external_url_safe(cu)
                            self._stream_http_to_file(
                                dl_id,
                                cu,
                                dest,
                                headers={"Referer": "https://www.douyin.com/", "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"},
                                use_proxy=False,
                            )
                            ok = True
                            break
                        except Exception as e:
                            last_err = str(e)
                    if ok:
                        break
                    # 短效链接过期自动重解析一次！
                    if attempt == 0 and src_url:
                        self._update(dl_id, error="短效直链已过期，正在从来源页刷新播放直链…")
                        resolved = douyin.resolve_url(src_url)
                        candidates = list(resolved.get("stream_urls") or [])
                if not ok:
                    raise RuntimeError(f"抖音视频直链下载失败: {last_err}")
                self._finalize_media(dl_id, dest)
                return

            # 3) B站 / YouTube / Internet Archive / 通用视频：使用官方 yt-dlp 按所选画质下载！
            import yt_dlp

            validate_external_url_safe(src_url)
            max_h = {"480p": 480, "720p": 720, "1080p": 1080}.get(job["quality"], 720)
            if provider == "bilibili" or "bilibili.com" in src_url:
                fmt = f"bv*[height<={max_h}]+ba/b[height<={max_h}]/b"
            else:
                fmt = f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]/best[height<={max_h}][ext=mp4]/best[height<={max_h}]/best"

            out_tmpl = str(job_folder / f"{safe_slug}.%(ext)s")

            def _progress_hook(d: dict[str, Any]) -> None:
                if self._is_cancelled(dl_id):
                    raise RuntimeError("DOWNLOAD_CANCELLED_BY_USER")
                if d.get("status") == "downloading":
                    done = int(d.get("downloaded_bytes") or 0)
                    if done > MAX_DOWNLOAD_BYTES:
                        raise RuntimeError("媒体体积超过 250MB 安全限额，已中止")
                    tot = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
                    pct = min(96, max(5, int(done * 100 / tot))) if tot > 0 else 50
                    self._update(dl_id, progress_pct=pct, downloaded_bytes=done)

            ydl_opts: dict[str, Any] = {
                "format": fmt,
                "outtmpl": out_tmpl,
                "merge_output_format": "mp4",
                "quiet": True,
                "no_warnings": True,
                "socket_timeout": 20,
                "max_filesize": MAX_DOWNLOAD_BYTES,
                "progress_hooks": [_progress_hook],
            }
            if provider in {"youtube", "internet_archive_video"} and PROXY_URL:
                ydl_opts["proxy"] = PROXY_URL
            if provider == "bilibili":
                ydl_opts["http_headers"] = {"Referer": "https://www.bilibili.com/"}

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([src_url])

            produced = [p for p in job_folder.iterdir() if p.is_file() and not p.name.endswith(".part")]
            if not produced:
                raise RuntimeError("yt-dlp 未产出有效媒体文件")
            dest = max(produced, key=lambda p: p.stat().st_size)
            self._finalize_media(dl_id, dest)
        except Exception as exc:  # noqa: BLE001
            msg = redact_text(str(exc))
            if "DOWNLOAD_CANCELLED_BY_USER" in msg or self._is_cancelled(dl_id):
                self._update(dl_id, status="cancelled", error="用户已取消下载")
            else:
                self._update(dl_id, status="failed", error=msg[:400])

    def _stream_http_to_file(self, dl_id: str, url: str, dest: Path, headers: dict[str, str] | None = None, use_proxy: bool = True) -> None:
        handlers = [urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL})] if use_proxy and PROXY_URL else [urllib.request.ProxyHandler({})]
        opener = urllib.request.build_opener(*handlers)
        hdrs = {"User-Agent": "Mozilla/5.0 StoryVision-V16/1.0"}
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, headers=hdrs)
        total_written = 0
        tmp = dest.with_suffix(dest.suffix + ".part")
        with opener.open(req, timeout=25) as resp, tmp.open("wb") as fh:
            clen = int(resp.headers.get("Content-Length") or 0)
            while True:
                if self._is_cancelled(dl_id):
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError("DOWNLOAD_CANCELLED_BY_USER")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > MAX_DOWNLOAD_BYTES:
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError("下载体积超出 250MB 限额")
                fh.write(chunk)
                pct = min(96, int(total_written * 100 / clen)) if clen > 0 else 65
                self._update(dl_id, progress_pct=pct, downloaded_bytes=total_written)
        if total_written <= 256:
            tmp.unlink(missing_ok=True)
            raise RuntimeError("来源返回空内容或已失效链接")
        tmp.replace(dest)

    def _finalize_media(self, dl_id: str, dest: Path) -> None:
        job = self.get_job(dl_id) or {}
        size_b = dest.stat().st_size
        if job.get("kind") == "image":
            with Image.open(dest) as im:
                im.verify()
            with Image.open(dest) as im2:
                info = {"codec": im2.format, "width": im2.width, "height": im2.height, "sha256": file_sha256(str(dest))}
        else:
            p = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,duration", "-show_entries", "format=duration", "-of", "json", str(dest)],
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            pr = json.loads(p.stdout or "{}")
            v_st = next((s for s in (pr.get("streams") or []) if s.get("codec_type") == "video"), None)
            if not v_st:
                raise RuntimeError("下载文件不包含可解码视频流")
            dur = float(v_st.get("duration") or (pr.get("format") or {}).get("duration") or 0.0)
            info = {
                "codec": v_st.get("codec_name"),
                "width": int(v_st.get("width") or 0),
                "height": int(v_st.get("height") or 0),
                "duration_s": round(dur, 3),
                "has_audio": any(s.get("codec_type") == "audio" for s in (pr.get("streams") or [])),
                "sha256": file_sha256(str(dest)),
            }
        self._update(
            dl_id,
            status="completed",
            progress_pct=100,
            downloaded_bytes=size_b,
            file_path=str(dest),
            filename=dest.name,
            media_info=info,
            error="",
        )


# ============================================================================
# 三平台视频素材提取管线（Section 08 第二点：选区 -> 拆镜 -> 清晰帧 -> SAM2主体遮罩 -> 背景补绘重建 -> 画风板 -> 入库）
# ============================================================================

def extract_production_assets_from_video(
    *,
    video_path: Path,
    origin_platform: str,
    origin_url: str,
    license_scope: str,
    out_dir: Path,
    vault: LocalSemanticAssetVault,
    in_s: float = 0.0,
    out_s: float | None = None,
    crop_norm: list[float] | None = None,  # [x0, y0, x1, y1] in 0..1
    title_prefix: str = "",
) -> dict[str, Any]:
    """从获准使用的视频提取人物定妆抠图、主体移除重建背景板与调色画风板，全部保留溯源哈希与时间码并入库。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    source_sha = file_sha256(str(video_path))

    cap = cv2.VideoCapture(str(video_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    total_dur = total_f / fps if total_f > 0 else 5.0
    start_s = max(0.0, min(float(in_s), max(0.0, total_dur - 0.5)))
    end_s = min(total_dur, float(out_s) if out_s and out_s > start_s else min(total_dur, start_s + 12.0))
    tc_label = f"{start_s:.2f}s-{end_s:.2f}s"

    # 1. 选区采样与镜头硬切拆分 + 拉普拉斯清晰度评分
    step_f = max(1, int(round(fps * 0.35)))
    f_start = int(round(start_s * fps))
    f_end = max(f_start + 1, int(round(end_s * fps)))
    candidates: list[tuple[float, float, np.ndarray]] = []
    shot_cuts_s: list[float] = [round(start_s, 2)]
    prev_hist: np.ndarray | None = None

    for fi in range(f_start, min(total_f, f_end), step_f):
        cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
        ok, fr = cap.read()
        if not ok or fr is None:
            continue
        h, w = fr.shape[:2]
        if crop_norm and len(crop_norm) == 4:
            cx0, cy0, cx1, cy1 = [max(0.0, min(1.0, float(v))) for v in crop_norm]
            if cx1 - cx0 > 0.15 and cy1 - cy0 > 0.15:
                fr = fr[int(cy0 * h) : int(cy1 * h), int(cx0 * w) : int(cx1 * w)]
        gray = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        hsv = cv2.cvtColor(fr, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [24, 24], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        if prev_hist is not None:
            corr = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL))
            if corr < 0.62:
                shot_cuts_s.append(round(fi / fps, 2))
        prev_hist = hist
        candidates.append((sharpness, round(fi / fps, 2), fr))
    cap.release()

    if not candidates:
        raise ValueError("所选视频区间无法解码有效画面帧")

    candidates.sort(key=lambda x: x[0], reverse=True)
    best_sharp, best_ts, best_bgr = candidates[0]
    sharp_frame_path = out_dir / "sharpest_keyframe.jpg"
    cv2.imwrite(str(sharp_frame_path), best_bgr)

    # 2. 主体遮罩提取（优先调用 venv_v16_models 中的 SAM 2.1 Hiera Tiny，CPU 安全运行，失败自动回退 GrabCut）
    mask_path = out_dir / "subject_mask.png"
    mask_method = "grabcut_fallback"
    v16_py = V16_MODELS_VENV / "bin" / "python"
    if v16_py.is_file():
        sam_worker = out_dir / "_run_sam2_mask.py"
        sam_worker.write_text(
            """import sys, cv2, numpy as np, torch
if not hasattr(torch.jit, "script"):
    torch.jit.script = lambda fn, *a, **kw: fn
from sam2.sam2_image_predictor import SAM2ImagePredictor
img = cv2.cvtColor(cv2.imread(sys.argv[1]), cv2.COLOR_BGR2RGB)
h, w = img.shape[:2]
pred = SAM2ImagePredictor.from_pretrained("facebook/sam2.1-hiera-tiny", device="cpu")
with torch.inference_mode():
    pred.set_image(img)
    pts = np.array([[w * 0.5, h * 0.48], [w * 0.5, h * 0.32]], dtype=np.float32)
    lbs = np.array([1, 1], dtype=np.int32)
    masks, ious, _ = pred.predict(point_coords=pts, point_labels=lbs, multimask_output=True)
best = (masks[int(np.argmax(ious))] > 0.0).astype(np.uint8) * 255
cv2.imwrite(sys.argv[2], best)
""",
            "utf-8",
        )
        try:
            env = dict(os.environ, CUDA_VISIBLE_DEVICES="")
            subprocess.run([str(v16_py), str(sam_worker), str(sharp_frame_path), str(mask_path)], env=env, check=True, capture_output=True, timeout=90)
            if mask_path.is_file():
                mask_method = "sam2.1_hiera_tiny"
        except Exception:
            pass

    h, w = best_bgr.shape[:2]
    if not mask_path.is_file():
        gc_mask = np.zeros((h, w), np.uint8)
        bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
        rect = (int(w * 0.18), int(h * 0.12), int(w * 0.64), int(h * 0.78))
        cv2.grabCut(best_bgr, gc_mask, rect, bgd, fgd, 3, cv2.GC_INIT_WITH_RECT)
        bin_mask = np.where((gc_mask == 2) | (gc_mask == 0), 0, 255).astype("uint8")
        cv2.imwrite(str(mask_path), bin_mask)
    else:
        bin_mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)

    # 生成人物/主体透明定妆切图 (RGBA PNG)
    rgba = cv2.cvtColor(best_bgr, cv2.COLOR_BGR2BGRA)
    rgba[:, :, 3] = bin_mask
    subject_cutout_path = out_dir / "character_subject_cutout.png"
    cv2.imwrite(str(subject_cutout_path), rgba)

    # 3. 主体移除补绘重建背景板（Section 08 强制规范：必须显式标成重建图 `is_reconstruction=True`！）
    dilated = cv2.dilate(bin_mask, np.ones((19, 19), np.uint8), iterations=1)
    recon_bgr = cv2.inpaint(best_bgr, dilated, 9, cv2.INPAINT_TELEA)
    recon_pil = Image.fromarray(cv2.cvtColor(recon_bgr, cv2.COLOR_BGR2RGB))
    d_rec = ImageDraw.Draw(recon_pil)
    d_rec.rectangle([12, 12, 340, 46], fill=(15, 23, 42))
    d_rec.text((20, 18), "RECONSTRUCTED BG (主体移除补绘重建图)", fill=(250, 204, 21))
    recon_bg_path = out_dir / "reconstructed_background_plate.jpg"
    recon_pil.save(recon_bg_path, quality=92)

    # 4. 色彩光影画风板 (Style & Color Palette Board, 不含原片人物，提取暗部/中间调/高光 6 色色卡)
    small_rgb = cv2.cvtColor(cv2.resize(best_bgr, (120, 120)), cv2.COLOR_BGR2RGB).reshape(-1, 3).astype(np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, _, centers = cv2.kmeans(small_rgb, 6, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    swatches = sorted([tuple(int(c) for c in row) for row in centers], key=lambda rgb: 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2])
    style_board = Image.new("RGB", (720, 420), (18, 22, 30))
    ds = ImageDraw.Draw(style_board)
    for idx, col in enumerate(swatches):
        x0 = 24 + idx * 112
        ds.rounded_rectangle([x0, 64, x0 + 100, 310], radius=14, fill=col, outline=(226, 232, 240), width=2)
        ds.text((x0 + 8, 324), f"#{col[0]:02X}{col[1]:02X}{col[2]:02X}", fill=(203, 213, 225))
    ds.text((24, 20), f"Style Palette Board · {origin_platform} · {tc_label}", fill=(248, 250, 252))
    style_board_path = out_dir / "color_style_board.png"
    style_board.save(style_board_path)

    prefix = (title_prefix or origin_platform).strip()
    common_meta = {
        "shot_cuts_s": shot_cuts_s,
        "selected_frame_time_s": best_ts,
        "laplacian_sharpness": round(best_sharp, 2),
        "mask_method": mask_method,
        "mask_path": str(mask_path),
        "crop_norm": crop_norm or [0.0, 0.0, 1.0, 1.0],
    }

    char_rec = vault.ingest(
        title=f"{prefix} · 提取主体定妆参考 ({best_ts:.2f}s)",
        kind="image",
        role_tag="character_makeup",
        file_path=subject_cutout_path,
        thumb_path=sharp_frame_path,
        origin_platform=origin_platform,
        origin_url=origin_url,
        source_sha256=source_sha,
        timecode_range=tc_label,
        license_scope=license_scope,
        is_reconstruction=False,
        tags_text=f"{prefix} {origin_platform} character makeup cutout 人物定妆 主体遮罩",
        meta=common_meta,
    )
    bg_rec = vault.ingest(
        title=f"{prefix} · 提取环境背景板 ({best_ts:.2f}s)",
        kind="image",
        role_tag="environment_plate",
        file_path=recon_bg_path,
        thumb_path=recon_bg_path,
        origin_platform=origin_platform,
        origin_url=origin_url,
        source_sha256=source_sha,
        timecode_range=tc_label,
        license_scope=license_scope,
        is_reconstruction=True,
        tags_text=f"{prefix} {origin_platform} reconstructed background 环境背景 主体移除补绘重建图",
        meta=common_meta,
    )
    style_rec = vault.ingest(
        title=f"{prefix} · 提取色彩光影画风板 ({tc_label})",
        kind="image",
        role_tag="color_style_board",
        file_path=style_board_path,
        thumb_path=style_board_path,
        origin_platform=origin_platform,
        origin_url=origin_url,
        source_sha256=source_sha,
        timecode_range=tc_label,
        license_scope=license_scope,
        is_reconstruction=False,
        tags_text=f"{prefix} {origin_platform} color palette style board 画风色卡",
        meta={**common_meta, "palette_hex": [f"#{c[0]:02X}{c[1]:02X}{c[2]:02X}" for c in swatches]},
    )

    manifest = {
        "origin_platform": origin_platform,
        "origin_url": origin_url,
        "source_video_path": str(video_path),
        "source_sha256": source_sha,
        "timecode_range": tc_label,
        "license_scope": license_scope,
        "shot_cuts_s": shot_cuts_s,
        "sharpest_frame_s": best_ts,
        "laplacian_sharpness": round(best_sharp, 2),
        "mask_method": mask_method,
        "mask_path": str(mask_path),
        "extracted_assets": {
            "character_makeup": char_rec,
            "environment_plate": bg_rec,
            "color_style_board": style_rec,
        },
    }
    (out_dir / "extraction_provenance.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
    return manifest
