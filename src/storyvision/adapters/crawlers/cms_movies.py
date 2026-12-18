"""Full-movie sourcing through LibreTV-compatible Apple CMS collections.

LibreTV (https://github.com/LibreSpark/LibreTV, 25k+ stars) aggregates public
Apple CMS V10 playback sources.  We deliberately reuse that ecosystem instead
of pretending that long Bilibili uploads are full movies: search results from
these collections are episode/quality metadata and can be filtered to a single
feature film ("正片") before showing them to the user.  Playback URLs are handed
to yt-dlp for the actual download.

Configuration:

* ``STORYVISION_MOVIE_CMS_SOURCES``: JSON list (``[{"name": "...", "url": "..."}]``)
  or comma separated API URLs.
* ``STORYVISION_MOVIE_CMS_SUBSCRIPTION``: LibreTV-SourceList JSON URL.
* ``STORYVISION_MOVIE_CMS_DISABLE=1``: turn the provider off.

The built-in subscription is a public LibreTV source list.  A curated fallback
list keeps the feature useful when that gist is temporarily unreachable.
"""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

from .base import UA, CrawlerError, atomic_write_json, clean_text, crawler_root, external_session, read_json

DEFAULT_SUBSCRIPTION = (
    "https://gist.githubusercontent.com/yifanwang-yet/"
    "dbb7af044d90b5f51c1f32d0e0a200f6/raw"
)

# Verified LibreTV-compatible public endpoints.  These are only a fallback when
# the subscription cannot be fetched; all of them can be overridden by env.
FALLBACK_SOURCES: list[dict[str, str]] = [
    {"name": "暴风资源", "url": "https://bfzyapi.com/api.php/provide/vod"},
    {"name": "非凡资源", "url": "https://cj.ffzyapi.com/api.php/provide/vod"},
    {"name": "量子资源", "url": "https://cj.lziapi.com/api.php/provide/vod"},
    {"name": "光速资源", "url": "https://api.guangsuapi.com/api.php/provide/vod"},
    {"name": "极速资源", "url": "https://jszyapi.com/api.php/provide/vod"},
    {"name": "优酷资源", "url": "https://api.ukuapi88.com/api.php/provide/vod"},
    {"name": "360资源", "url": "https://360zy.com/api.php/provide/vod"},
    {"name": "如意资源", "url": "https://cj.rycjapi.com/api.php/provide/vod"},
]

_EXCLUDE_RE = re.compile(
    r"(?:解说|预告|花絮|混剪|影评|解析|一口气|速看|盘点|reaction|trailer|teaser|"
    r"behind\s+the\s+scenes|movie\s+recap|recap|explained|review|commentary|"
    r"片段|精彩|cut\b|合集|电视剧|连续剧|剧集|综艺|动漫|番剧|短剧|"
    r"第\s*\d+\s*[集期话]|更新至|ep\s*\d+|episode\s*\d+)",
    re.I,
)
_EDITION_RE = re.compile(
    r"(?:电影解说|影视解说|完整版|高清|超清|蓝光|4k|1080p|720p|480p|"
    r"中文字幕|中字|国语版|粤语版|普通话版|国语|粤语|普通话|终极版|"
    r"导演剪辑版|加长版|修复版|重制版|原版|版|full\s*movie|movie|film)",
    re.I,
)
_EPISODE_LABEL_RE = re.compile(
    r"(?:第\s*\d+\s*[集期话]|更新至|ep\s*\d+|episode\s*\d+|^\d{1,3}$)", re.I
)
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_lock = threading.RLock()
_cache: dict[str, Any] = {"at": 0.0, "sources": [], "subscription": "", "error": ""}
_source_health: dict[str, dict[str, Any]] = {}


def disabled() -> bool:
    return os.environ.get("STORYVISION_MOVIE_CMS_DISABLE", "").strip().lower() in {"1", "true", "yes"}


def _clean_key(value: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", "", value or ""))
    text = text.lower()
    text = _EDITION_RE.sub("", text)
    text = re.sub(r"(?:19|20)\d{2}", "", text)
    text = re.sub(r"[\s《》<>【】\[\]()（）:：·.,，。!?！？\-_/|'\"“”‘’]+", "", text)
    return text


def _clean_display_name(value: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", "", value or ""))
    text = re.sub(r"[\s]+", " ", text).strip()
    return text


def _title_core(query: str) -> str:
    q = html.unescape(re.sub(r"<[^>]+>", "", query or ""))
    q = re.sub(r"https?://\S+", " ", q)
    q = re.sub(
        r"(?:完整版|电影解说|电影|影片|高清|中文字幕|中字|full\s+movie|full\s+film|movie|film)",
        " ",
        q,
        flags=re.I,
    )
    q = re.sub(r"\b(?:19|20)\d{2}\b", " ", q)
    return re.sub(r"\s+", " ", q).strip(" -_/《》<>[]()（）")


def _query_year(query: str) -> str:
    match = _YEAR_RE.search(query or "")
    if match:
        return match.group(1)
    # Chinese titles often write 2020年; accept that too.
    match = re.search(r"((?:19|20)\d{2})\s*年", query or "")
    return match.group(1) if match else ""


def _matches_title(name: str, query: str) -> bool:
    raw_name = html.unescape(re.sub(r"<[^>]+>", "", name or "")).strip()
    if not raw_name or _EXCLUDE_RE.search(raw_name):
        return False
    core = _title_core(query)
    if not core:
        return True
    qkey = _clean_key(core)
    nkey = _clean_key(raw_name)
    if not qkey or not nkey:
        return False
    if qkey == nkey:
        return True
    if re.search(r"[\u3400-\u9fff]", qkey):
        if nkey.startswith(qkey):
            rest = nkey[len(qkey):]
            # "小丑 Joker" may append a foreign alias; "小丑女" must not match "小丑".
            return not rest or not re.search(r"[\u3400-\u9fff]", rest)
        if qkey in nkey:
            return True
    else:
        words = [w for w in re.findall(r"[a-z0-9]+", core.lower()) if w]
        name_words = set(re.findall(r"[a-z0-9]+", raw_name.lower()))
        return bool(words) and all(w in name_words for w in words)
    return False


def _source_from_env() -> tuple[list[dict[str, str]] | None, str | None]:
    raw = os.environ.get("STORYVISION_MOVIE_CMS_SOURCES", "").strip()
    if raw:
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return _sanitize_sources(parsed), None
            except ValueError:
                pass
        elif re.match(r"^https?://", raw):
            return None, raw
        else:
            return _sanitize_sources(
                [{"name": urllib.parse.urlsplit(u.strip()).hostname or f"源 {i + 1}", "url": u.strip()}
                 for i, u in enumerate(raw.split(",")) if u.strip()]
            ), None
    subscription = os.environ.get("STORYVISION_MOVIE_CMS_SUBSCRIPTION", "").strip()
    return None, subscription or None


def _sanitize_sources(rows: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows or []:
        if not isinstance(row, dict) or row.get("isAdult"):
            continue
        url = str(row.get("url") or "").strip()
        if not re.match(r"^https?://", url, re.I) or url in seen:
            continue
        seen.add(url)
        name = clean_text(row.get("name") or urllib.parse.urlsplit(url).hostname or "采集源", 40)
        out.append({"name": name, "url": url})
        if len(out) >= 16:
            break
    return out


def _cache_path() -> Path:
    path = crawler_root() / "policy"
    path.mkdir(parents=True, exist_ok=True)
    return path / "movie_sources.json"


def _fetch_subscription(url: str) -> list[dict[str, str]]:
    response = external_session().get(
        url, timeout=(5, 12), headers={"Accept": "application/json,text/plain,*/*", "User-Agent": UA}
    )
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("sources") if isinstance(payload, dict) else payload
    return _sanitize_sources(rows)


def get_sources(*, refresh: bool = False) -> tuple[list[dict[str, str]], str, str]:
    """Return ``(sources, origin, error)`` with an in-memory + disk cache."""
    env_sources, env_subscription = _source_from_env()
    if env_sources:
        return env_sources, "env", ""
    subscription = env_subscription or DEFAULT_SUBSCRIPTION
    now = time.time()
    with _lock:
        if (
            not refresh
            and _cache.get("sources")
            and _cache.get("subscription") == subscription
            and now - float(_cache.get("at") or 0) < 6 * 3600
        ):
            return list(_cache["sources"]), "memory", ""
    disk = read_json(_cache_path()) or {}
    if (
        not refresh
        and disk.get("subscription") == subscription
        and isinstance(disk.get("sources"), list)
        and now - float(disk.get("at") or 0) < 6 * 3600
    ):
        sources = _sanitize_sources(disk["sources"])
        if sources:
            with _lock:
                _cache.update(at=now, sources=sources, subscription=subscription, error="")
            return sources, "disk-cache", ""
    error = ""
    sources: list[dict[str, str]] = []
    try:
        sources = _fetch_subscription(subscription)
    except Exception as exc:  # noqa: BLE001 - provider must degrade, not crash search
        error = f"LibreTV 源订阅获取失败：{str(exc)[:160]}"
    origin = "subscription"
    if not sources:
        # No network? A stale cache is still better than no provider at all.
        cached = _sanitize_sources(disk.get("sources") or [])
        if cached:
            sources, origin = cached, "stale-cache"
        else:
            sources, origin = [dict(row) for row in FALLBACK_SOURCES], "fallback"
    with _lock:
        _cache.update(at=now, sources=sources, subscription=subscription, error=error)
    try:
        atomic_write_json(_cache_path(), {
            "at": now, "subscription": subscription, "sources": sources, "error": error,
        })
    except OSError:
        pass
    return sources, origin, error


def _source_base(api_url: str) -> str:
    parts = urllib.parse.urlsplit(api_url)
    return f"{parts.scheme}://{parts.netloc}"


def _entry_parts(entry: str) -> tuple[str, str]:
    value = entry.strip()
    if not value:
        return "", ""
    if "$" in value:
        label, url = value.split("$", 1)
        return label.strip(), url.strip()
    return "正片", value


def _parse_groups(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse Apple CMS vod_play_from / vod_play_url into aligned groups."""
    froms = str(item.get("vod_play_from") or "").split("$$$")
    urls = str(item.get("vod_play_url") or "").split("$$$")
    groups: list[dict[str, Any]] = []
    for index, raw_group in enumerate(urls):
        group_name = froms[index].strip() if index < len(froms) else ""
        entries: list[dict[str, str]] = []
        for chunk in raw_group.split("#"):
            label, url = _entry_parts(chunk)
            if re.match(r"^https?://", url, re.I):
                entries.append({"label": label or "正片", "url": url})
        if entries:
            groups.append({"group": group_name, "entries": entries})
    return groups


def _group_is_movie(group: dict[str, Any]) -> bool:
    entries = group.get("entries") or []
    labels = [str(row.get("label") or "") for row in entries]
    episode_labels = [label for label in labels if _EPISODE_LABEL_RE.search(label)]
    if episode_labels:
        return False
    if len(entries) > 8 and any(re.search(r"[\u3400-\u9fff]", label) for label in labels):
        # A long list of language/quality labels is fine; eight+ numbered-ish
        # entries are almost always a TV series or a variety show.
        return False
    return True


def _pick_group(groups: list[dict[str, Any]], query: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    movie_groups = [group for group in groups if _group_is_movie(group)]
    if not movie_groups:
        return None, []

    def score(group: dict[str, Any]) -> tuple[int, int, int]:
        name = str(group.get("group") or "").lower()
        direct = sum(1 for e in group["entries"] if ".m3u8" in str(e.get("url") or "").lower())
        preferred = int(any(k in name for k in ("m3u8", "ffm3u8", "ukm3u8", "gsm3u8", "jsm3u8")))
        return (1 if direct else 0, preferred, -len(group["entries"]))

    ordered = sorted(movie_groups, key=score, reverse=True)
    return ordered[0], ordered[1:]


def _choose_entry(entries: list[dict[str, str]], query: str) -> dict[str, str]:
    q = query or ""
    if re.search(r"粤语|cantonese", q, re.I):
        for pattern in ("粤语", "粤", "cantonese"):
            hit = next((e for e in entries if pattern in (e["label"] + e["url"]).lower()), None)
            if hit:
                return hit
    if re.search(r"国语|普通话|mandarin", q, re.I):
        for pattern in ("国语", "普通话", "mandarin"):
            hit = next((e for e in entries if pattern in (e["label"] + e["url"]).lower()), None)
            if hit:
                return hit
    hit = next((e for e in entries if "正片" in e["label"]), None)
    return hit or entries[0]


def _direct(url: str, group_name: str) -> bool:
    return ".m3u8" in url.lower() or "m3u8" in group_name.lower()


def _language_tag(text: str) -> str:
    low = (text or "").lower()
    if re.search(r"粤语|粵語|粤版|粵版|cantonese|\byue\b", low):
        return "yue"
    if re.search(r"国语|國語|普通话|普通話|mandarin|\bguo\b", low):
        return "guo"
    return ""


def _stream_candidates(groups: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in groups:
        entry = _choose_entry(group["entries"], query)
        url = entry["url"]
        if url in seen:
            continue
        seen.add(url)
        out.append({
            "url": url, "label": entry["label"], "group": group["group"],
            "direct": _direct(url, group["group"]),
        })
    # Direct m3u8 first so yt-dlp does not need to parse a player page.
    out.sort(key=lambda row: 0 if row["direct"] else 1)
    return out[:6]


def _card(source: dict[str, str], item: dict[str, Any], query: str, rank: int) -> dict[str, Any] | None:
    name = _clean_display_name(item.get("vod_name") or "")
    if not name or not _matches_title(name, query):
        return None
    content = _clean_display_name(item.get("vod_content") or item.get("vod_blurb") or "")
    if _EXCLUDE_RE.search(content[:120]):
        return None
    year = str(item.get("vod_year") or "").strip()
    qyear = _query_year(query)
    if qyear and year and year != qyear:
        return None
    groups = _parse_groups(item)
    chosen, rest = _pick_group(groups, query)
    if not chosen:
        return None
    ordered_groups = [chosen, *rest]
    streams = _stream_candidates(ordered_groups, query)
    if not streams:
        return None
    primary = streams[0]
    direct = bool(primary["direct"])
    play_label = primary.get("label") or "正片"
    core = _title_core(query) or query
    score = 0.0
    if _clean_key(name) == _clean_key(core):
        score += 4.0
    elif _clean_key(core) and _clean_key(core) in _clean_key(name):
        score += 2.5
    if year:
        score += 1.2 if qyear and year == qyear else 0.3
    if direct:
        score += 2.0
    if "正片" in play_label or "HD" in play_label.upper():
        score += 0.6
    if 1990 <= int(year or 0) <= 2035:
        score += 0.3
    score += max(0.0, 0.6 - rank * 0.03)
    source_label = f"LibreTV · {source['name']}"
    return {
        "source": "cms", "source_label": source_label, "provider": "libretv",
        "id": f"{source['name']}:{item.get('vod_id') or name}",
        "title": name, "clip_title": core, "uploader": source["name"],
        "cover": str(item.get("vod_pic") or ""),
        "duration": 0, "duration_text": "", "year": year,
        "url": _source_base(source["url"]),
        "stream_url": primary["url"],
        "play_url": primary["url"], "play_from": primary["group"],
        "direct": direct, "stream_candidates": streams,
        "description": clean_text(content, 420),
        "verified": True, "videos": 1, "full_movie": True,
        "quality": play_label,
        "source_name": source["name"],
        "score": round(score, 3),
    }


def _search_one(source: dict[str, str], query: str) -> list[dict[str, Any]]:
    started = time.time()
    params = {"ac": "videolist", "wd": query, "pg": 1}
    try:
        response = external_session().get(
            source["url"], params=params, timeout=(5, 12),
            headers={"Referer": _source_base(source["url"]) + "/", "Accept": "application/json,text/plain,*/*"},
        )
        response.raise_for_status()
        text = response.text.lstrip("\ufeff").strip()
        if not text:
            raise CrawlerError("采集源返回空响应")
        try:
            payload = json.loads(text)
        except ValueError:
            # A few CMS endpoints wrap JSON in JSONP or HTML; give a useful error.
            match = re.search(r"\{.*\}", text, re.S)
            if not match:
                raise CrawlerError("采集源返回的不是 JSON")
            payload = json.loads(match.group(0))
        rows = payload.get("list") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            rows = []
        cards: list[dict[str, Any]] = []
        for rank, item in enumerate(rows):
            if not isinstance(item, dict):
                continue
            card = _card(source, item, query, rank)
            if card:
                cards.append(card)
        with _lock:
            _source_health[source["name"]] = {
                "ok": True, "at": time.time(), "elapsed_s": round(time.time() - started, 2),
                "count": len(cards), "error": "",
            }
        return cards
    except Exception as exc:  # noqa: BLE001
        message = str(exc)[:160]
        with _lock:
            _source_health[source["name"]] = {
                "ok": False, "at": time.time(), "elapsed_s": round(time.time() - started, 2),
                "count": 0, "error": message,
            }
        return []


def search_cms(query: str, *, limit: int = 8) -> dict[str, Any]:
    """Search LibreTV-compatible collections and return single-film candidates."""
    if disabled():
        return {"results": [], "errors": [], "sources_used": [], "origin": "disabled"}
    query = (query or "").strip()
    if not query:
        raise CrawlerError("请输入电影名", status_code=422)
    limit = max(1, min(int(limit or 8), 16))
    sources, origin, sub_error = get_sources()
    if not sources:
        raise CrawlerError("没有可用的 LibreTV 采集源", status_code=503)
    errors: list[str] = []
    if sub_error:
        errors.append(sub_error)
    rows: list[dict[str, Any]] = []
    used: list[str] = []
    with ThreadPoolExecutor(max_workers=min(6, len(sources)), thread_name_prefix="cms-search") as pool:
        futures = {pool.submit(_search_one, source, query): source for source in sources}
        for future in as_completed(futures):
            source = futures[future]
            try:
                cards = future.result()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{source['name']}：{str(exc)[:120]}")
                continue
            used.append(source["name"])
            rows.extend(cards)
    # Same film can appear on several collections; keep the best stream/source
    # per (title, year) and retain the other collection names for transparency.
    deduped: dict[tuple[str, str, str], dict[str, Any]] = {}

    def merge_candidates(first: dict[str, Any], second: dict[str, Any]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        merged: list[dict[str, Any]] = []
        for row in [*(first.get("stream_candidates") or []), *(second.get("stream_candidates") or [])]:
            if not isinstance(row, dict) or not row.get("url") or row["url"] in seen:
                continue
            seen.add(row["url"])
            merged.append(row)
        merged.sort(key=lambda row: 0 if row.get("direct") else 1)
        return merged[:8]

    for card in rows:
        key = (_clean_key(card["title"]), str(card.get("year") or ""),
               _language_tag(f"{card['title']} {card.get('quality') or ''}"))
        told = deduped.get(key)
        if told is None:
            card["also_on"] = []
            card["stream_candidates"] = merge_candidates(card, {})
            deduped[key] = card
        else:
            candidates = merge_candidates(told, card)
            if card.get("source_name") and card["source_name"] != told.get("source_name"):
                told.setdefault("also_on", []).append(card["source_name"])
            if card.get("score", 0) > told.get("score", 0):
                card["also_on"] = list(dict.fromkeys([told.get("source_name"), *(told.get("also_on") or [])]))
                card["also_on"] = [name for name in card["also_on"] if name and name != card.get("source_name")]
                card["stream_candidates"] = candidates
                deduped[key] = card
            else:
                told["stream_candidates"] = candidates
    for card in deduped.values():
        card["also_on"] = list(dict.fromkeys(
            name for name in (card.get("also_on") or []) if name and name != card.get("source_name")
        ))
    ordered = sorted(deduped.values(), key=lambda c: c.get("score", 0), reverse=True)
    failed = [name for name, state in _source_health.items() if not state.get("ok")]
    if not ordered and failed:
        errors.append("采集源均未返回正片：" + "、".join(failed[:5]))
    return {
        "results": ordered[:limit],
        "errors": errors[:4],
        "sources_used": used,
        "origin": origin,
        "failed_sources": failed,
    }


def resolve_player_url(url: str, *, timeout: float = 12.0) -> str:
    """Resolve an Apple CMS share/player page to a playable m3u8 URL."""
    value = str(url or "").strip()
    if not re.match(r"^https?://", value, re.I):
        raise CrawlerError("播放地址无效", status_code=422)
    if ".m3u8" in value.lower():
        return value
    try:
        response = external_session().get(
            value, timeout=(5, timeout),
            headers={"Referer": _source_base(value) + "/", "Accept": "text/html,application/xhtml+xml,*/*"},
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        raise CrawlerError(f"无法打开发播放页：{str(exc)[:180]}", status_code=502) from exc
    text = response.text
    if text.lstrip().startswith("#EXTM3U"):
        return response.url
    match = re.search(r"player_aaaa\s*=\s*(\{.*?\})\s*;?\s*</script>", text, re.S)
    if not match:
        match = re.search(r"player_aaaa\s*=\s*(\{.*?\})\s*;?\s*(?!</script>)", text, re.S)
    if match:
        raw = match.group(1).strip()
        data: dict[str, Any] = {}
        try:
            data = json.loads(raw)
        except ValueError:
            try:
                data = json.loads(raw.replace("\\'", "'"))
            except ValueError:
                data = {}
        candidate = str(data.get("url") or "")
        if candidate:
            if str(data.get("encrypt") or "0") in {"1", "2"}:
                try:
                    candidate = urllib.parse.unquote(candidate)
                except Exception:  # noqa: BLE001
                    pass
            if candidate.startswith("//"):
                candidate = "https:" + candidate
            if re.match(r"^https?://", candidate, re.I):
                return candidate
    # Some player pages inline a m3u8 in a script; require escaped slashes too.
    candidate_match = re.search(r'https?:\\?/\\?/[^"\'\s<>]+?\.m3u8[^"\'\s<>]*', text, re.I)
    if candidate_match:
        return candidate_match.group(0).replace("\\/", "/")
    raise CrawlerError("播放页中没有解析到可播放的 m3u8 地址", status_code=502)


def raw_candidates(item: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for row in item.get("stream_candidates") or []:
        if isinstance(row, dict) and row.get("url"):
            candidates.append(row)
    for key in ("stream_url", "play_url", "url"):
        url = str(item.get(key) or "").strip()
        if re.match(r"^https?://", url, re.I) and not any(c["url"] == url for c in candidates):
            candidates.append({"url": url, "direct": ".m3u8" in url.lower() or bool(item.get("direct"))})
    return candidates


def resolve_candidate(row: dict[str, Any]) -> tuple[str, dict[str, str]]:
    url = str(row.get("url") or "").strip()
    if not re.match(r"^https?://", url, re.I):
        raise CrawlerError("播放地址无效", status_code=422)
    if not row.get("direct") and ".m3u8" not in url.lower():
        url = resolve_player_url(url)
    headers = {"User-Agent": UA}
    try:
        headers["Referer"] = _source_base(url) + "/"
    except ValueError:
        pass
    return url, headers


def prepare_download(item: dict[str, Any]) -> tuple[str, dict[str, str]]:
    """Return ``(resolved_url, headers)`` for a CMS movie download."""
    candidates = raw_candidates(item)
    if not candidates:
        raise CrawlerError("缺少完整版播放地址，请重新搜索该电影", status_code=422)
    errors: list[str] = []
    for row in candidates[:4]:
        try:
            return resolve_candidate(row)
        except CrawlerError as exc:
            errors.append(exc.message)
    raise CrawlerError("完整版播放地址解析失败：" + "；".join(errors[:2]), status_code=502)
