"""No-login Douyin video search and link resolver.

The desktop ``www.douyin.com`` search page is protected by two independent
walls: an Argus click-captcha (solveable but only leads to the second wall)
and a hard login requirement on ``/aweme/v1/web/general/search/single/``
(status_code 2483).  Simply setting a Cookie env var cannot solve that for a
fresh install.

This module uses the **mobile H5 search surface** built into
``so.douyin.com`` instead.  It obtains an anonymous ``ttwid`` through the
public union-registration endpoint, calls the H5 general-search API, and
parses the returned ``douyin.doctype_aweme_video`` cards.  The endpoint does
not require a Douyin account, a login cookie, or a captcha; it is the same
public surface the mobile web search page uses for guests.

Reliability additions:

* a fresh anonymous session per query (the H5 endpoint rate-limits reuse);
* anti-bot nil classification (``verify_check`` / ``antispam_check``) with
  fresh-session retries, optional proxy-pool rotation, and jitter;
* query simplification fallback (e.g. ``"Joker 2019"`` -> ``"Joker"``);
* direct signed CDN stream URLs plus the no-cookie
  ``aweme.snssdk.com/aweme/v1/play/`` fallback, so yt-dlp login errors and
  watermarked previews are avoided;
* share-link resolution through the public ``iesdouyin.com`` SSR page.
"""
from __future__ import annotations

import json
import random
import re
import time
import urllib.parse
from typing import Any, Iterator

from .base import CrawlerError, clean_text, looks_like_url
from .net import (
    crawler_session, request_retry,
)

TTWID_REGISTER = "https://ttwid.bytedance.com/ttwid/union/register/"
MSITE_SEARCH = "https://so.douyin.com/aweme/v2/search/msite/general/search/single/"
SHARE_TEMPLATE = "https://www.iesdouyin.com/share/video/{aweme_id}/"
_AWEME_ID_RE = re.compile(r"(?:/video/|/note/|/slides/|modal_id=|aweme_id=)(\d{8,24})")
_ROUTER_RE = re.compile(r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*;?\s*</script>", re.S)
_ITEMINFO_API = "https://www.iesdouyin.com/web/api/v2/aweme/iteminfo/"
_NIL_RETRY = {"verify_check", "antispam_check", "params_check"}
_TTWID_REGISTER_BODY = {
    "region": "cn",
    "aid": 581610,
    "needFid": False,
    "service": "so.douyin.com",
    "migrate_info": {"ticket": "", "source": "node"},
    "cbUrlProtocol": "https",
    "union": True,
}
_session_count = 0


def _fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds or 0))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _has_ttwid(session: Any) -> bool:
    try:
        return any(str(name) == "ttwid" and value for name, value in session.cookies.items())
    except Exception:
        return False


def _register_session() -> Any:
    """Create a fresh anonymous session holding a valid ``ttwid`` cookie."""
    global _session_count
    last_error: Exception | None = None
    for attempt in range(2):
        session = crawler_session(
            mobile=True, referer="https://so.douyin.com/", origin="https://so.douyin.com",
            accept_json=True,
        )
        try:
            response = request_retry(
                session, "POST", TTWID_REGISTER, json=_TTWID_REGISTER_BODY,
                retries=1, backoff=0.7, timeout=12,
            )
            payload = response.json()
            if payload.get("status_code") not in (0, None):
                raise CrawlerError(f"ttwid 注册失败：{payload.get('message') or payload}")
            redirect = str(payload.get("redirect_url") or "")
            if redirect.startswith("https://"):
                request_retry(session, "GET", redirect, retries=1, timeout=12, backoff=0.5)
            if not _has_ttwid(session):
                raise CrawlerError("ttwid 注册后未获得 cookie")
            _session_count += 1
            return session
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(0.7 + attempt * 0.8 + random.random() * 0.4)
    raise CrawlerError(f"抖音匿名会话注册失败：{str(last_error)[:160]}", status_code=502)


def _query_variants(query: str) -> list[str]:
    q = re.sub(r"\s+", " ", (query or "").strip())
    variants = [q] if q else []
    simplified = re.sub(r"\b(?:19|20)\d{2}\b", "", q)
    simplified = re.sub(r"\s+", " ", simplified).strip(" -_")
    if simplified and simplified != q and len(simplified) >= 2:
        variants.append(simplified)
    return variants[:2]


def _search_params(keyword: str, count: int, offset: int = 0, search_id: str = "") -> dict[str, str]:
    now = time.time()
    return {
        "keyword": keyword, "offset": str(offset), "count": str(count),
        "search_id": search_id, "search_source": "normal_search",
        "query_correct_type": "1", "is_filter_search": "0", "search_entrance": "aweme",
        "aid": "581610", "app_name": "douyin_m_site", "app_type": "normal",
        "channel": "local_test", "device_platform": "android", "version_code": "260400",
        "version_name": "26.4.0", "manifest_version_code": "260400",
        "update_version_code": "26409900", "os": "android", "os_api": "30",
        "os_version": "13", "device_brand": "google", "device_model": "Pixel 7",
        "resolution": "1440*3007", "dpi": "560", "language": "zh", "ac": "wifi",
        "ssmix": "a", "ts": str(int(now)), "_rticket": str(int(now * 1000)),
        "host_abi": "arm64-v8a", "is_android_pad": "0", "is_guest_mode": "0",
        "minor_status": "0", "cpu_support64": "true", "effect_channel": "local_test",
        "pd": "video",
    }


def _raw_search(session: Any, keyword: str, count: int, offset: int = 0) -> dict[str, Any]:
    response = request_retry(
        session, "GET", MSITE_SEARCH, params=_search_params(keyword, count, offset),
        retries=1, timeout=20, backoff=0.8,
        headers={"Referer": "https://so.douyin.com/", "Accept": "application/json, text/plain, */*"},
    )
    if int(response.status_code) != 200:
        raise CrawlerError(f"抖音 H5 搜索返回 HTTP {response.status_code}", status_code=502)
    try:
        payload = response.json()
    except ValueError as exc:
        raise CrawlerError("抖音 H5 搜索返回非 JSON（疑似验证页）", status_code=502) from exc
    if not isinstance(payload, dict):
        raise CrawlerError("抖音 H5 搜索响应格式异常", status_code=502)
    return payload


def _collect_aweme(entry: Any, depth: int = 0) -> Iterator[dict[str, Any]]:
    if depth > 4 or not isinstance(entry, dict):
        return
    data = entry.get("data") if isinstance(entry.get("data"), dict) else entry
    info = data.get("aweme_info")
    if isinstance(info, dict):
        yield info
    rows = data.get("aweme_list")
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict):
                yield row
    sub = data.get("sub_card_list")
    if isinstance(sub, list):
        for row in sub:
            yield from _collect_aweme(row, depth + 1)


def _collect_stream_urls(aweme: dict[str, Any], video: dict[str, Any]) -> list[str]:
    urls: list[str] = []

    def add(value: Any) -> None:
        if not isinstance(value, str):
            return
        value = value.strip()
        if not value.startswith(("http://", "https://")):
            return
        # Prefer the no-watermark play endpoint over the playwm preview.
        clean = value.replace("/playwm/", "/play/")
        if clean not in urls:
            urls.append(clean)

    for key in ("play_addr", "play_addr_h264"):
        block = video.get(key)
        if isinstance(block, dict):
            for url in (block.get("url_list") or [])[:2]:
                add(url)
    block = video.get("play_addr") if isinstance(video.get("play_addr"), dict) else {}
    uri = str(block.get("uri") or "")
    if not uri:
        for bitrate in (video.get("bit_rate") or []):
            if isinstance(bitrate, dict) and (bitrate.get("play_addr") or {}).get("uri"):
                uri = str((bitrate.get("play_addr") or {}).get("uri"))
                break
    if uri:
        # This endpoint works anonymously and never carries the watermark.
        for ratio in ("720p", "1080p"):
            fallback = (
                "https://aweme.snssdk.com/aweme/v1/play/?"
                + urllib.parse.urlencode({"video_id": uri, "ratio": ratio, "line": "0"})
            )
            if fallback not in urls:
                urls.append(fallback)
    for key in ("play_addr_265", "play_addr_lowbr"):
        block = video.get(key)
        if isinstance(block, dict):
            for url in (block.get("url_list") or [])[:1]:
                add(url)
    for bitrate in (video.get("bit_rate") or [])[:3]:
        if isinstance(bitrate, dict):
            block = bitrate.get("play_addr") or {}
            if isinstance(block, dict):
                for url in (block.get("url_list") or [])[:1]:
                    add(url)
    return urls[:10]


def _cover_url(video: dict[str, Any]) -> str:
    for key in ("cover", "origin_cover", "dynamic_cover"):
        block = video.get(key)
        if isinstance(block, dict):
            for url in block.get("url_list") or []:
                if isinstance(url, str) and url.startswith(("http://", "https://")):
                    return url
    for thumb in video.get("big_thumbs") or []:
        if isinstance(thumb, dict):
            url = str(thumb.get("img_url") or "")
            if url.startswith(("http://", "https://")):
                return url
    return ""


def aweme_to_card(
    aweme: dict[str, Any], *,
    min_duration: float = 3.0,
    max_duration: float | None = 600.0,
) -> dict[str, Any] | None:
    if not isinstance(aweme, dict):
        return None
    aweme_id = str(aweme.get("aweme_id") or aweme.get("awemeId") or "")
    if not aweme_id or not re.fullmatch(r"\d{8,24}", aweme_id):
        return None
    video = aweme.get("video") if isinstance(aweme.get("video"), dict) else {}
    if aweme.get("media_type") == 2 or int(aweme.get("aweme_type") or 0) == 68:
        return None  # image/note post, not a video
    duration_ms = int(video.get("duration") or aweme.get("duration") or 0)
    if duration_ms <= 0:
        return None
    duration = duration_ms / 1000.0
    if duration < min_duration or (max_duration and duration > max_duration):
        return None
    streams = _collect_stream_urls(aweme, video)
    if not streams:
        return None
    desc = str(aweme.get("desc") or aweme.get("preview_title") or aweme.get("item_title") or "").strip()
    desc = re.sub(r"\r\n?", "\n", desc)
    first_line = next((line.strip() for line in desc.splitlines() if line.strip()), "")
    author = aweme.get("author") if isinstance(aweme.get("author"), dict) else {}
    stats = aweme.get("statistics") if isinstance(aweme.get("statistics"), dict) else {}
    return {
        "source": "douyin", "source_label": "抖音", "id": aweme_id,
        "title": clean_text(first_line or f"抖音视频 {aweme_id}", 140),
        "description": clean_text(desc.replace("\n", " "), 300),
        "cover": _cover_url(video),
        "duration": round(duration, 1),
        "duration_text": _fmt_duration(duration),
        "uploader": clean_text(author.get("nickname") or "", 80),
        "url": f"https://www.douyin.com/video/{aweme_id}",
        "reference_url": f"https://www.douyin.com/video/{aweme_id}",
        "stream_url": streams[0],
        "stream_urls": streams,
        "provider": "douyin",
        "verified": True,
        "play": int(stats.get("play_count") or 0),
        "digg_count": int(stats.get("digg_count") or 0),
        "comment_count": int(stats.get("comment_count") or 0),
        "share_count": int(stats.get("share_count") or 0),
        "create_time": int(aweme.get("create_time") or 0),
    }


def search_videos(
    query: str,
    limit: int = 10,
    *,
    min_duration: float = 3.0,
    max_duration: float | None = 600.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Search Douyin videos anonymously through the H5 msite endpoint."""
    query = (query or "").strip()
    if not query:
        raise CrawlerError("请输入抖音搜索关键词", status_code=422)
    limit = max(1, min(int(limit or 10), 30))
    count = min(30, max(20, limit * 2))
    provider: dict[str, Any] = {
        "key": "douyin", "label": "抖音", "status": "empty", "count": 0, "message": "",
        "transport": "h5-msite-ttwid",
    }
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    last_nil = ""
    last_error = ""
    for q_index, keyword in enumerate(_query_variants(query)):
        for attempt in range(2):
            try:
                session = _register_session()
                payload = _raw_search(session, keyword, count)
            except CrawlerError as exc:
                last_error = exc.message
                time.sleep(0.6 + attempt * 0.8)
                continue
            business_config = payload.get("business_config") or {}
            nil_info = business_config.get("search_nil_info") or {}
            nil = str(nil_info.get("search_nil_type") or "")
            last_nil = nil
            if nil in _NIL_RETRY:
                last_error = f"抖音反爬检查（{nil}）"
                time.sleep(0.7 + attempt * 0.9 + random.random() * 0.4)
                continue
            if nil == "service_empty":
                last_error = "抖音搜索暂无结果（service_empty）"
                break  # try simplified query variant
            for entry in payload.get("business_data") or []:
                for aweme in _collect_aweme(entry):
                    card = aweme_to_card(aweme, min_duration=min_duration, max_duration=max_duration)
                    if not card or card["id"] in seen:
                        continue
                    seen.add(card["id"])
                    cards.append(card)
            break
        if cards:
            break
    if cards:
        selected = cards[:limit]
        provider.update(status="ok", count=len(selected), message="")
        return selected, provider
    if last_error and last_nil in _NIL_RETRY:
        provider.update(status="blocked", message=(
            "抖音 H5 无登录通道暂时触发反爬（已自动更换匿名会话重试）；"
            "可在 STORYVISION_PROXY_POOL 配置代理池或稍后重试。"
        ))
    elif last_nil == "service_empty":
        provider.update(status="empty", message="抖音未返回该关键词的公开视频")
    elif last_error:
        provider.update(status="error", message=f"抖音 H5 搜索失败：{last_error[:160]}")
    else:
        provider.update(status="empty", message="抖音搜索有结果，但没有符合时长范围的视频")
    return [], provider


def _find_aweme(node: Any, aweme_id: str = "", depth: int = 0) -> dict[str, Any] | None:
    if depth > 8:
        return None
    if isinstance(node, dict):
        node_id = str(node.get("aweme_id") or "")
        if node_id and node.get("video") and (not aweme_id or node_id == aweme_id):
            return node
        for key in ("item_list", "aweme_list", "items", "videoInfoRes", "loaderData", "page"):
            found = _find_aweme(node.get(key), aweme_id, depth + 1)
            if found:
                return found
        for value in node.values():
            if isinstance(value, (dict, list)):
                found = _find_aweme(value, aweme_id, depth + 1)
                if found:
                    return found
    elif isinstance(node, list):
        for item in node:
            found = _find_aweme(item, aweme_id, depth + 1)
            if found:
                return found
    return None


def resolve_url(url: str) -> dict[str, Any]:
    """Resolve a Douyin video/share URL into a direct-stream card without login."""
    value = (url or "").strip()
    if not looks_like_url(value):
        raise CrawlerError("抖音视频链接无效", status_code=422)
    session = crawler_session(mobile=True, referer="https://www.douyin.com/", accept_json=False)
    try:
        response = request_retry(session, "GET", value, retries=1, timeout=18, backoff=0.8)
    except CrawlerError as exc:
        raise CrawlerError(f"抖音链接打开失败：{exc.message[:140]}", status_code=502) from exc
    final_url = str(response.url or value)
    html = str(response.text or "")
    match = _AWEME_ID_RE.search(final_url) or _AWEME_ID_RE.search(value) or _AWEME_ID_RE.search(html)
    aweme_id = match.group(1) if match else ""
    insecure = None
    router = _ROUTER_RE.search(html)
    if router:
        try:
            insecure = json.loads(router.group(1))
        except ValueError:
            insecure = None
    aweme = _find_aweme(insecure, aweme_id) if insecure else None
    if aweme is None and aweme_id:
        # Public share page fallback (and legacy iteminfo endpoint as a second).
        share_url = SHARE_TEMPLATE.format(aweme_id=aweme_id)
        try:
            share = request_retry(
                crawler_session(mobile=True, referer="https://www.douyin.com/", accept_json=False),
                "GET", share_url, retries=1, timeout=18, backoff=0.8,
            )
            router = _ROUTER_RE.search(str(share.text or ""))
            if router:
                aweme = _find_aweme(json.loads(router.group(1)), aweme_id)
        except Exception:
            aweme = None
        if aweme is None:
            try:
                info = request_retry(
                    crawler_session(mobile=True, referer="https://www.douyin.com/"),
                    "GET", _ITEMINFO_API, params={"item_ids": aweme_id}, retries=1, timeout=12,
                ).json()
                aweme = _find_aweme(info, aweme_id)
            except Exception:
                aweme = None
    if aweme is None:
        raise CrawlerError(
            "未能从抖音链接解析出公开视频（可能是图文/私密作品/已删除）；请换一个视频链接",
            status_code=422,
        )
    card = aweme_to_card(aweme, min_duration=0.5, max_duration=None)
    if not card:
        raise CrawlerError("该抖音链接不是可下载的视频或缺少播放地址", status_code=422)
    card["url"] = f"https://www.douyin.com/video/{card['id']}"
    card["reference_url"] = card["url"]
    return card
