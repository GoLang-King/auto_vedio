"""Keyword search for visual-reference videos on Bilibili and Douyin.

Results are metadata only; the selected video is downloaded with yt-dlp and
then analyzed by the existing reference pipeline (frames, palette, cuts, and
optional vision-model reading).  Bilibili search works anonymously through the
same public endpoint used for clip sourcing.  Douyin keyword search requires a
logged-in browser cookie (``STORYVISION_DOUYIN_COOKIE`` or a Netscape
``cookies.txt`` at ``STORYVISION_YTDLP_COOKIES``); without it the provider
reports a clear ``needs_cookie`` status instead of failing the whole search.
"""
from __future__ import annotations

import os
import re
import urllib.parse
import math
from pathlib import Path
from typing import Any

import requests

from .base import UA, CrawlerError, clean_text, external_session, looks_like_url

_DOUYIN_SEARCH_API = "https://www.douyin.com/aweme/v1/web/general/search/single/"
_DOUYIN_EXCLUDE_RE = re.compile(
    r"(?:教程|教学|课程|直播|录播|游戏实况|游戏解说|reaction|盘点|排行榜|解说|预告|花絮|合集)",
    re.I,
)
_BILI_EXCLUDE_RE = re.compile(
    r"(?:教程|教学|课程|直播|录播|游戏实况|游戏解说|实机演示|编程|reaction|reaction视频|"
    r"reaction合集|盘点|排行榜|解说|电影解说|预告片|预告|花絮|搬运|录屏|网课|公开课|"
    r"无损|hi-?res|lofi|壁纸|wallpaper|纯音乐|钢琴|翻唱|歌单|歌曲|音乐mv|官方mv|"
    r"\bmv\b|visualizer|混剪|dj|remix|翻跳|广告|优惠|推荐|影评|说电影|剧情介绍|"
    r"禁片|尺度|性感|全果|色情|成人|偷窥|床戏|一脱成名|限制级|美女色诱)",
    re.I,
)


def _fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds or 0))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _ninja_cookie_file() -> Path | None:
    raw = os.environ.get("STORYVISION_YTDLP_COOKIES", "").strip()
    if raw:
        path = Path(raw).expanduser()
        if path.is_file():
            return path
    return None


def _douyin_cookie_header() -> tuple[str, str]:
    """Return ``(cookie_header, source)`` from env or a Netscape cookies.txt."""
    direct = os.environ.get("STORYVISION_DOUYIN_COOKIE", "").strip()
    if direct:
        return direct, "env"
    path = _ninja_cookie_file()
    if path:
        pairs: list[str] = []
        try:
            for line in path.read_text("utf-8", errors="ignore").splitlines():
                if not line.strip() or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 7:
                    continue
                domain, name, value = parts[0], parts[5], parts[6]
                if "douyin.com" in domain and name and value:
                    pairs.append(f"{name}={value}")
        except OSError:
            pairs = []
        if pairs:
            return "; ".join(pairs), str(path)
    return "", ""


def _douyin_search(query: str, limit: int) -> tuple[list[dict], dict]:
    cookie, cookie_source = _douyin_cookie_header()
    provider = {"key": "douyin", "label": "抖音", "status": "ok", "count": 0, "message": ""}
    if not cookie:
        provider.update(
            status="needs_cookie",
            message="抖音关键词搜索需要登录 Cookie：设置 STORYVISION_DOUYIN_COOKIE，"
                    "或用浏览器导出 cookies.txt 后设置 STORYVISION_YTDLP_COOKIES；也可直接粘贴抖音视频链接。",
        )
        return [], provider
    params = {
        "device_platform": "webapp", "aid": "6383", "channel": "channel_pc_web",
        "search_channel": "aweme_video_web", "keyword": query, "offset": 0,
        "count": max(4, min(limit, 12)), "type": "general", "cookie_enabled": "true",
        "screen_width": "1920", "screen_height": "1080", "browser_language": "zh-CN",
        "browser_platform": "Win32", "browser_name": "Chrome",
        "browser_version": "131.0.0.0", "os_name": "Windows", "os_version": "10",
        "search_source": "normal_search", "query_correct_type": "1", "is_filter_search": "0",
        "from_group_id": "",
    }
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/search/" + urllib.parse.quote(query),
        "Accept": "application/json, text/plain, */*",
        "Cookie": cookie,
        "X-Requested-With": "XMLHttpRequest",
    }
    try:
        response = external_session().get(
            _DOUYIN_SEARCH_API, params=params, headers=headers, timeout=(6, 18)
        )
    except requests.RequestException as exc:
        provider.update(status="error", message=f"抖音搜索请求失败：{str(exc)[:150]}")
        return [], provider
    if response.status_code != 200:
        provider.update(status="error", message=f"抖音搜索返回 HTTP {response.status_code}")
        return [], provider
    try:
        payload = response.json()
    except ValueError:
        provider.update(status="blocked", message="抖音返回了反爬验证页，请更新 Cookie 或稍后重试")
        return [], provider
    if not isinstance(payload, dict):
        provider.update(status="blocked", message="抖音搜索响应格式异常")
        return [], provider
    code = payload.get("status_code")
    if code not in (0, None):
        msg = str(payload.get("status_msg") or payload.get("message") or f"status_code={code}")
        low = msg.lower()
        if "登录" in msg or "login" in low or str(code) == "2483":
            provider.update(status="needs_cookie", message=f"抖音搜索被反爬拦截（{msg}），请更新登录 Cookie")
        else:
            provider.update(status="error", message=f"抖音搜索失败：{msg[:160]}")
        return [], provider
    data = payload.get("data")
    rows: list[dict] = []
    if isinstance(data, dict):
        rows = data.get("data") or data.get("aweme_list") or []
    elif isinstance(data, list):
        rows = data
    cards: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        info = row.get("aweme_info") or row
        aweme_id = str(info.get("aweme_id") or info.get("awemeId") or "")
        if not aweme_id or re.fullmatch(r"\d{1,6}", aweme_id):
            continue
        title = clean_text(info.get("desc") or info.get("preview_title") or "抖音视频", 200)
        if not title or _DOUYIN_EXCLUDE_RE.search(title):
            continue
        video = info.get("video") or {}
        duration = int(video.get("duration") or info.get("duration") or 0) / 1000.0
        if duration and not (4 <= duration <= 600):
            continue
        cover = ""
        cover_info = video.get("cover") or video.get("origin_cover") or {}
        if isinstance(cover_info, dict):
            urls = cover_info.get("url_list") or []
            cover = str(urls[0]) if urls else ""
        author = info.get("author") or {}
        cards.append({
            "source": "douyin", "source_label": "抖音", "id": aweme_id,
            "title": title, "cover": cover, "duration": round(duration, 1),
            "duration_text": _fmt_duration(duration) if duration else "",
            "uploader": clean_text(author.get("nickname") or "", 80),
            "url": f"https://www.douyin.com/video/{aweme_id}",
            "description": clean_text(info.get("caption") or title, 220),
            "reference_url": f"https://www.douyin.com/video/{aweme_id}",
            "verified": True, "provider": "douyin",
        })
        if len(cards) >= limit:
            break
    provider.update(count=len(cards), status="ok" if cards else "empty",
                    message="" if cards else "抖音没有返回可用视频")
    if cookie_source and cookie_source != "env":
        provider["cookie_source"] = cookie_source
    return cards[:limit], provider


def _bili_search(query: str, limit: int) -> tuple[list[dict], dict]:
    from . import movies as film_tools

    provider = {"key": "bilibili", "label": "哔哩哔哩", "status": "ok", "count": 0, "message": ""}
    try:
        rows = film_tools._bili_search_raw(query)
    except Exception as exc:  # noqa: BLE001
        provider.update(status="error", message=f"哔哩哔哩搜索失败：{str(exc)[:160]}")
        return [], provider
    cards: list[tuple[float, dict]] = []
    seen: set[str] = set()
    tokens = [w for w in re.findall(r"[\u3400-\u9fff]{2,}|[a-z0-9]{3,}", query.lower()) if w]
    for row in rows:
        bvid = str(row.get("bvid") or "")
        if not bvid or bvid in seen:
            continue
        title = film_tools._strip_tags(row.get("title") or "")
        desc = film_tools._strip_tags(row.get("description") or "")
        if not title or _BILI_EXCLUDE_RE.search(title + " " + desc):
            continue
        duration = int(film_tools._parse_duration(row.get("duration")) or 0)
        if not (4 <= duration <= 600):
            continue
        haystack = (title + " " + desc).lower()
        hits = sum(1 for token in tokens if token in haystack)
        if tokens and hits == 0:
            # A result that matches none of the requested words is search noise.
            continue
        seen.add(bvid)
        card = film_tools._bili_result_card(row)
        card.update({
            "reference_url": card["url"],
            "description": clean_text(desc, 220),
            "provider": "bilibili",
        })
        rank = hits * 3.0 + math.log10(int(card.get("play") or 0) + 10) * 0.7
        cards.append((rank, card))
    cards.sort(key=lambda item: item[0], reverse=True)
    cards = [card for _, card in cards[:limit]]
    provider.update(count=len(cards), status="ok" if cards else "empty",
                    message="" if cards else "没有搜到 10 分钟以内的相关视频")
    return cards, provider


def _probe_reference_url(url: str) -> tuple[list[dict], list[dict]]:
    from . import movies as film_tools

    try:
        rows = film_tools._probe_url(url)
    except CrawlerError as exc:
        return [], [{"key": "url", "label": "视频链接", "status": "error", "message": exc.message}]
    cards: list[dict] = []
    for row in rows:
        duration = float(row.get("duration") or 0)
        if duration and duration > 600:
            return [], [{"key": "url", "label": "视频链接", "status": "error",
                         "message": f"该视频时长 {_fmt_duration(duration)}，参考片最长支持 10 分钟；请换一个短视频"}]
        row = {
            **row,
            "reference_url": row.get("webpage_url") or row.get("url") or url,
            "provider": row.get("source") or "url",
        }
        cards.append(row)
    return cards, [{"key": "url", "label": "视频链接", "status": "ok", "count": len(cards)}]


def search_visual_refs(query: str, *, sources: list[str] | None = None, limit: int = 10) -> dict[str, Any]:
    query = (query or "").strip()
    if not query:
        raise CrawlerError("请输入想参考的画面关键词或粘贴视频链接", status_code=422)
    limit = max(1, min(int(limit or 10), 20))
    if looks_like_url(query):
        cards, providers = _probe_reference_url(query)
        return {"query": query, "results": cards[:limit], "providers": providers, "warnings": []}
    selected = [s.strip().lower() for s in (sources or ["bilibili", "douyin"]) if s and s.strip()]
    if not selected:
        selected = ["bilibili", "douyin"]
    results: list[dict] = []
    providers: list[dict] = []
    warnings: list[str] = []
    if "bilibili" in selected:
        cards, provider = _bili_search(query, limit)
        results.extend(cards)
        providers.append(provider)
        if provider["status"] == "error":
            warnings.append(provider["message"])
    if "douyin" in selected:
        cards, provider = _douyin_search(query, limit)
        results.extend(cards)
        providers.append(provider)
        if provider["status"] in {"needs_cookie", "blocked", "error"}:
            warnings.append(provider["message"])
    # Interleave platforms so the first screen is not single-source.
    bili = [row for row in results if row.get("source") == "bilibili"]
    dy = [row for row in results if row.get("source") == "douyin"]
    merged: list[dict] = []
    while bili or dy:
        if bili:
            merged.append(bili.pop(0))
        if dy:
            merged.append(dy.pop(0))
    return {"query": query, "results": merged[:limit], "providers": providers, "warnings": warnings[:3]}
