"""Keyword search for visual-reference videos on Bilibili and Douyin.

Both providers now use anonymous, anti-bot-aware transports instead of bare
``requests`` / login-only web APIs:

* **Bilibili** — ``bilibili.py``: curl_cffi TLS impersonation + WBI-signed
  search with cookie warm-up and 412 retries.
* **Douyin** — ``douyin.py``: the mobile H5 search endpoint with an anonymous
  ``ttwid`` union registration; no login cookie or captcha is required and each
  card carries no-watermark direct playback URLs.

Results are metadata + direct stream URLs.  The selected video is downloaded
and then analyzed by the existing reference pipeline (frames, palette, cuts,
optional VLM reading).  The legacy exports ``_douyin_search``/``_bili_search``
remain for the platform auto-edit splitter.
"""
from __future__ import annotations

import concurrent.futures
import math
import re
from typing import Any

from storyvision.core.director.reference import MAX_REFERENCE_SECONDS

from .base import CrawlerError, clean_text, extract_url

_DOUYIN_EXCLUDE_RE = re.compile(
    r"(?:教程|教学|课程|直播|录播|游戏实况|游戏解说|reaction|盘点|排行榜|解说|预告|花絮|合集|"
    r"解说版|影视解说|电影解说|AI生成)",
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
_SHARE_BOILERPLATE_RE = re.compile(
    r"(?:复制打开抖音|复制此链接|复制打开|打开抖音|抖音搜索|抖音|看看|分享|"
    r"打开|复制|本片取材|短链|链接)"
)
_SHARE_AUTHOR_BRACKET_RE = re.compile(r"【[^】]*(?:的作品|作者|发布)[^】]*】")
_SHARE_HASHTAG_RE = re.compile(r"#\s*[^\s#，。！？,.!?]+")
_SHARE_STOPWORDS = {
    "u", "f", "pm", "lcn", "http", "https", "www", "com", "douyin",
    "抖音", "分享", "打开", "复制",
}


def _fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds or 0))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _query_tokens(query: str) -> list[str]:
    tokens: list[str] = []
    for part in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]{3,}", (query or "").lower()):
        if re.fullmatch(r"[\u3400-\u9fff]+", part):
            tokens.append(part)
            if len(part) > 2:
                tokens.extend(part[index:index + 2] for index in range(len(part) - 1))
                tokens.extend(part)
        else:
            tokens.append(part)
    tokens = list(dict.fromkeys(token for token in tokens if token))
    broad = {"电影", "视频", "镜头", "素材", "画面", "剪辑", "参考", "作品"}
    specific = [token for token in tokens if token not in broad]
    return specific or tokens


def _keyword_from_share_text(text: str) -> str:
    """Extract searchable keywords from a Douyin/Bilibili share copy.

    Example::

        8.25 复制打开抖音，看看【Ai马的作品】你如果说谎你就会爆炸？#
        情感 # 光山 # 遗憾... https://v.douyin.com/xxx/ u@F.uf :4pm

    -> ``你如果说谎你就会爆炸``.  The URL itself is resolved separately, so
    the same search box handles ``link + keyword`` together.
    """
    value = re.sub(r"https?://\S+", " ", str(text or ""))
    value = _SHARE_AUTHOR_BRACKET_RE.sub(" ", value)
    value = value.replace("【", " ").replace("】", " ")
    value = _SHARE_HASHTAG_RE.sub(" ", value)
    value = _SHARE_BOILERPLATE_RE.sub(" ", value)
    words: list[str] = []
    for token in re.findall(r"[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9]*", value):
        if re.fullmatch(r"\d+", token):
            continue
        if re.fullmatch(r"[A-Za-z0-9]+", token) and len(token) <= 3:
            continue
        if token.lower() in _SHARE_STOPWORDS:
            continue
        words.append(token)
    return " ".join(dict.fromkeys(words))[:180].strip()


def _run_platform_search(query: str, selected: list[str], limit: int) -> tuple[list[dict], list[dict]]:
    tasks: dict[str, Any] = {}
    if "bilibili" in selected:
        tasks["bilibili"] = _bili_search
    if "douyin" in selected:
        tasks["douyin"] = _douyin_search
    results: dict[str, list[dict]] = {}
    provider_map: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="ref-search") as pool:
        futures = {key: pool.submit(fn, query, limit) for key, fn in tasks.items()}
        for key, future in futures.items():
            try:
                cards, provider = future.result(timeout=45)
            except Exception as exc:  # noqa: BLE001
                cards, provider = [], {"key": key, "label": key, "status": "error",
                                       "count": 0, "message": str(exc)[:160]}
            results[key] = cards
            provider_map[key] = provider
    providers = [provider_map[key] for key in ("bilibili", "douyin") if key in provider_map]
    bili = list(results.get("bilibili") or [])
    dy = list(results.get("douyin") or [])
    merged: list[dict] = []
    # Interleave platforms so the first screen is not single-source.
    while bili or dy:
        if bili:
            merged.append(bili.pop(0))
        if dy:
            merged.append(dy.pop(0))
    return merged, providers


def _dedupe_cards(cards: list[dict], limit: int) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for card in cards:
        keys = {
            str(card.get("id") or ""),
            str(card.get("reference_url") or ""),
            str(card.get("url") or ""),
        } - {""}
        if keys & seen:
            continue
        seen.update(keys)
        out.append(card)
        if len(out) >= limit:
            break
    return out


def _douyin_search(query: str, limit: int) -> tuple[list[dict], dict]:
    """No-login Douyin H5 search, filtered for visual-reference usefulness."""
    from . import douyin

    limit = max(1, min(int(limit or 10), 20))
    try:
        cards, provider = douyin.search_videos(
            query, limit=max(limit * 2, 12), max_duration=MAX_REFERENCE_SECONDS)
    except CrawlerError as exc:
        return [], {"key": "douyin", "label": "抖音", "status": "error",
                    "count": 0, "message": exc.message[:180]}
    tokens = _query_tokens(query)
    ranked: list[tuple[float, int, dict]] = []
    for order, card in enumerate(cards):
        title = str(card.get("title") or "")
        desc = str(card.get("description") or "")
        if _DOUYIN_EXCLUDE_RE.search(title + " " + desc):
            continue
        duration = float(card.get("duration") or 0)
        if not (4 <= duration <= MAX_REFERENCE_SECONDS):
            continue
        uploader = str(card.get("uploader") or "")
        haystack = (title + " " + desc + " " + uploader).lower()
        hits = sum(1 for token in tokens if token in haystack) if tokens else 0
        # Preserve API relevance for equal token matches; social proof breaks ties.
        rank = hits * 5.0 + math.log10(int(card.get("digg_count") or 0) + 10) * 0.25 - order * 0.01
        item = dict(card)
        item.setdefault("stream_urls", [item.get("stream_url")] if item.get("stream_url") else [])
        item["reference_url"] = item.get("url") or f"https://www.douyin.com/video/{item['id']}"
        item["provider"] = "douyin"
        ranked.append((rank, order, item))
    ranked.sort(key=lambda row: row[0], reverse=True)
    rows = [row[2] for row in ranked[:limit]]
    if rows:
        provider = {**provider, "status": "ok", "count": len(rows), "message": ""}
        return rows, provider
    if cards:
        provider = {**provider, "status": "empty", "count": 0,
                    "message": "抖音有结果，但均为讲解/超时长视频；可换关键词或直接粘贴视频链接"}
        return [], provider
    provider = {**provider, "status": provider.get("status") or "empty", "count": 0}
    return [], provider


def _bili_search(query: str, limit: int) -> tuple[list[dict], dict]:
    from . import movies as film_tools

    limit = max(1, min(int(limit or 10), 20))
    provider = {"key": "bilibili", "label": "哔哩哔哩", "status": "ok", "count": 0, "message": ""}
    try:
        rows = film_tools._bili_search_raw(query)
    except Exception as exc:  # noqa: BLE001
        provider.update(status="error", message=f"哔哩哔哩搜索失败：{str(exc)[:160]}")
        return [], provider
    tokens = _query_tokens(query)
    cards: list[tuple[float, dict]] = []
    seen: set[str] = set()
    for order, row in enumerate(rows):
        bvid = str(row.get("bvid") or "")
        if not bvid or bvid in seen:
            continue
        title = film_tools._strip_tags(row.get("title") or "")
        desc = film_tools._strip_tags(row.get("description") or "")
        if not title or _BILI_EXCLUDE_RE.search(title + " " + desc):
            continue
        duration = int(film_tools._parse_duration(row.get("duration")) or 0)
        if not (4 <= duration <= MAX_REFERENCE_SECONDS):
            continue
        seen.add(bvid)
        card = film_tools._bili_result_card(row)
        uploader = str(card.get("uploader") or "")
        haystack = (title + " " + desc + " " + uploader).lower()
        hits = sum(1 for token in tokens if token in haystack) if tokens else 0
        if tokens and not hits:
            continue
        uploader_hits = sum(1 for token in tokens if token in uploader.lower()) if tokens else 0
        card.update({
            "reference_url": card["url"],
            "description": clean_text(desc, 220),
            "provider": "bilibili",
            "query_hits": hits,
        })
        rank = (hits * 3.0 + uploader_hits * 4.0
                + math.log10(int(card.get("play") or 0) + 10) * 0.7 - order * 0.005)
        cards.append((rank, card))
    cards.sort(key=lambda item: item[0], reverse=True)
    selected = [card for _, card in cards[:limit]]
    provider.update(count=len(selected), status="ok" if selected else "empty",
                    message="" if selected else
                    f"没有搜到 {MAX_REFERENCE_SECONDS // 60} 分钟以内的相关视频")
    return selected, provider


def _probe_reference_url(url: str) -> tuple[list[dict], list[dict]]:
    from . import movies as film_tools

    try:
        rows = film_tools._probe_url(url)
    except CrawlerError as exc:
        return [], [{"key": "url", "label": "视频链接", "status": "error", "message": exc.message}]
    cards: list[dict] = []
    for row in rows:
        duration = float(row.get("duration") or 0)
        if duration and duration > MAX_REFERENCE_SECONDS:
            return [], [{"key": "url", "label": "视频链接", "status": "error",
                         "message": f"该视频时长 {_fmt_duration(duration)}，参考片最长支持 "
                                    f"{MAX_REFERENCE_SECONDS // 60} 分钟；请换一个短视频"}]
        card = {
            **row,
            "reference_url": row.get("webpage_url") or row.get("url") or url,
            "provider": row.get("source") or "url",
            "source_label": row.get("source_label") or "视频链接",
        }
        if card.get("stream_url") and not card.get("stream_urls"):
            card["stream_urls"] = [card["stream_url"]]
        if card.get("duration") and not card.get("duration_text"):
            card["duration_text"] = _fmt_duration(float(card["duration"]))
        cards.append(card)
    return cards, [{"key": "url", "label": "视频链接", "status": "ok", "count": len(cards)}]


def search_visual_refs(query: str, *, sources: list[str] | None = None, limit: int = 10) -> dict[str, Any]:
    query = (query or "").strip()
    if not query:
        raise CrawlerError("请输入想参考的画面关键词或粘贴视频链接", status_code=422)
    limit = max(1, min(int(limit or 10), 20))
    link = extract_url(query)
    selected = [s.strip().lower() for s in (["bilibili", "douyin"] if sources is None else sources) if s and s.strip()]
    if not selected or set(selected) - {"bilibili", "douyin"}:
        raise CrawlerError("请选择 B站或抖音来源", status_code=422)
    if link:
        from urllib.parse import urlsplit
        host = (urlsplit(link).hostname or "").lower()
        belongs = lambda domain: host == domain or host.endswith("." + domain)
        platform = "bilibili" if any(belongs(d) for d in ("bilibili.com", "b23.tv")) else "douyin" if any(belongs(d) for d in ("douyin.com", "iesdouyin.com")) else None
        if not platform:
            raise CrawlerError("参考链接不属于已支持的平台，请上传本地授权素材", status_code=422)
        if platform and platform not in selected:
            raise CrawlerError("分享链接的平台未被选中，请明确选择该来源", status_code=422)
    keyword = _keyword_from_share_text(query) if link else query
    if link and not keyword:
        cards, providers = _probe_reference_url(link)
        warnings = [provider["message"] for provider in providers
                    if provider.get("status") == "error" and provider.get("message")]
        return {"query": query, "results": cards[:limit], "providers": providers,
                "warnings": warnings[:3]}
    if not link:
        merged, providers = _run_platform_search(keyword, selected, limit)
        warnings = [
            provider["message"] for provider in providers
            if provider.get("message") and provider.get("status") in {"blocked", "error"}
        ]
        return {"query": query, "results": merged[:limit], "providers": providers,
                "warnings": warnings[:3]}

    # Combined link + keyword input: resolve the pasted share link and search
    # the remaining share text concurrently, then put the exact link card first
    # and dedupe keyword cards against it.
    link_cards: list[dict] = []
    link_providers: list[dict] = []
    search_cards: list[dict] = []
    search_providers: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="ref-combined") as pool:
        future_link = pool.submit(_probe_reference_url, link)
        future_search = pool.submit(_run_platform_search, keyword, selected, limit)
        try:
            link_cards, link_providers = future_link.result(timeout=25)
        except Exception as exc:  # noqa: BLE001
            link_providers = [{"key": "url", "label": "视频链接", "status": "error",
                               "count": 0, "message": str(exc)[:160]}]
        try:
            search_cards, search_providers = future_search.result(timeout=50)
        except Exception as exc:  # noqa: BLE001
            search_providers = [{"key": "search", "label": "关键词搜索", "status": "error",
                                 "count": 0, "message": str(exc)[:160]}]
    providers = link_providers + search_providers
    warnings = [
        provider["message"] for provider in providers
        if provider.get("message") and provider.get("status") in {"blocked", "error"}
    ]
    merged = _dedupe_cards(link_cards + search_cards, limit)
    return {"query": query, "results": merged, "providers": providers,
            "warnings": warnings[:3]}
