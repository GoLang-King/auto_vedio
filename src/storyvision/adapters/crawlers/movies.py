"""Full-movie and character-clip sourcing.

Tooling choices (all verified against live sources):

* **yt-dlp** (yt-dlp/yt-dlp, 216k stars) downloads Bilibili/Internet Archive (and
  Douyin/YouTube when the operator supplies a cookies.txt).
* **Bilibili search + view API** (protocol documented by bilibili-API-collect,
  20k stars) finds full movies and short character clips.  Bilibili's public
  search needs an anonymous homepage cookie warm-up and a Referer; every movie
  candidate is re-checked through the view API (single-part, 40–240 min, no
  commentary/audiobook noise).
* **Internet Archive** advancedsearch + metadata is the reliable source for
  public-domain/classic films and their sidecar ``.asr.srt`` subtitles.
* **ffmpeg** matches subtitle cues to the prompt, snaps to scene cuts and cuts
  clips from the downloaded movie.

Douyin and YouTube keyword search need a logged-in cookie, so they are exposed
only as optional URL download sources (set STORYVISION_YTDLP_COOKIES).  Nothing
here claims to verify what a clip actually shows: subtitle/平台标题 matching is
heuristic and the subtitle snippet is always returned for user review.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

from .base import (
    UA, CrawlerError, asset_dir, atomic_write_json, clean_text, crawler_root,
    external_session, extract_url, read_json,
)
from .runtime import jobs

_BV = re.compile(r"^BV[0-9A-Za-z]{10}$")
_CLIP_ID = re.compile(r"^[a-f0-9]{16}$")
_ARCHIVE_ID = re.compile(r"^[A-Za-z0-9._-]{1,180}$")
_MOVIE_JOB = re.compile(r"^c[a-f0-9]{14}$")

# --------------------------------------------------------------------------
# Prompt / title keyword helpers
# --------------------------------------------------------------------------

_CN_STOP_RE = re.compile(
    r"(?:帮我|请帮我|请|找一下|找|找到|搜索|下载|按照|根据|提示词|电影片段|电影|影片|视频|片段|"
    r"角色|场景|镜头|完整版|高清|中文字幕|字幕|一个|这个|那个|其中|里面|里的|中的|然后|以及|"
    r"还有|出现|表演|饰演|主演|的|了|在|是|和|与|及|把|被|给|我|要|想|看|中|里|上|下|里|个|段|"
    r"，|。|；|、|！|？|,|\.|;|!|\?)"
)
_EN_STOP = {
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "from", "with", "and",
    "or", "but", "is", "are", "was", "were", "be", "been", "that", "this", "these",
    "those", "his", "her", "their", "its", "my", "your", "find", "search", "download",
    "clip", "clips", "scene", "scenes", "movie", "film", "video", "character", "where",
    "when", "how", "me", "please", "full", "part", "about", "into", "as", "by", "it",
}
_EXCLUDE_FULL = (
    "解说", "解析", "一口气", "万字", "精讲", "拉片", "reaction", "花絮", "预告", "trailer",
    "混剪", "歌单", "lofi", "有声书", "听书", "说电影", "影评", "盘点", "排行榜", "直播",
    "录播", "合集", "公开课", "课程", "教学", "AI测试", "AI生成", "速看", "抢先版", "枪版",
    "zbrush", "雕刻", "雕塑", "手办", "游戏电影", "游戏剧情", "实况", "通关", "解压", "模拟器",
    "手游", "端游", "游戏录播", "游戏实况", "游戏解说", "你不知道", "细节", "觉悟", "密码",
    "治愈", "深度解读", "看懂", "剧情回顾", "原著", "读书", "朗读", "书评", "有声",
    "点播", "推荐", "音轨", "原声", "ost", "电影原声", "原声音乐", "主题曲", "插曲", "片尾曲",
    "电影解说", "影视解说", "reaction", "movie recap", "recap", "explained", "review",
    "commentary", "teaser", "behind the scenes", "电视剧", "连续剧", "老港剧", "港剧",
    "美剧", "韩剧", "日剧", "国产剧", "短剧", "综艺", "动漫", "番剧", "更新至", "电影片段",
)
_EXCLUDE_CLIP = (
    "解说", "解析", "一口气", "万字", "精讲", "拉片", "花絮", "预告", "trailer", "reaction",
    "混剪", "合集", "录播", "直播", "歌单", "有声书", "说电影", "影评", "盘点", "排行榜",
    "完整版", "full movie", "movie recap", "compilation", "top10", "盘点",
    "原著", "读书", "朗读", "书评", "有声", "你不知道", "细节", "深度解读", "看懂",
    "豆瓣", "影史", "评分", "排名", "主角", "冷知识",
)
_CN_TITLE_STOP_BIGRAMS = {
    "电影", "完整", "整版", "片段", "视频", "角色", "场景", "镜头", "一个", "这个", "那个",
    "下载", "找到", "帮我", "我们", "你的", "我的", "里面", "中的", "里的", "然后", "以及",
    "还是", "就是", "可以", "按照", "根据", "提示", "指定", "出现", "表演", "饰演", "主演",
}


def _strip_tags(text: str) -> str:
    value = html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()
    # Bilibili titles sometimes space out Chinese characters ("安 迪 速 通 肖 申 克").
    return re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", value)


def _cjk_bigrams(text: str) -> list[str]:
    out: list[str] = []
    for run in re.findall(r"[\u3400-\u9fff]+", text or ""):
        if len(run) == 1:
            continue
        if len(run) <= 4:
            out.append(run)
        out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return [tok for tok in dict.fromkeys(out) if tok not in _CN_TITLE_STOP_BIGRAMS]


def _key_tokens(text: str) -> list[str]:
    text = (text or "").strip().lower()
    tokens: list[str] = []
    for run in re.findall(r"[\u3400-\u9fff]+", text):
        if len(run) <= 2:
            tokens.append(run)
        else:
            tokens.extend(t for t in _cjk_bigrams(run))
            if len(run) <= 6:
                tokens.append(run)
    for word in re.findall(r"[a-z0-9]{3,}", text):
        if word not in _EN_STOP:
            tokens.append(word)
    return list(dict.fromkeys(tokens))


def _core_query(query: str) -> str:
    q = (query or "").lower()
    q = re.sub(r"[\s\"'“”‘’《》<>【】\[\]()（）]+", " ", q)
    q = re.sub(r"(完整版|电影|影片|full movie|full film|movie|\bfilm\b|\b(?:19|20)\d{2}\b)", " ", q)
    return re.sub(r"\s+", " ", q).strip()


def _display_query_title(query: str) -> str:
    """A clean search title for clip queries (removes 完整版/年份/电影 suffixes, keeps case)."""
    q = re.sub(r"https?://\S+", " ", query or "")
    q = re.sub(r"(完整版|电影|影片|full\s+movie|full\s+film|movie)", " ", q, flags=re.I)
    q = re.sub(r"\b(?:19|20)\d{2}\b", " ", q)
    q = re.sub(r"[\s\"'“”‘’《》<>【】\[\]()（）]+", " ", q).strip(" -_/")
    return q or (query or "").strip()


def _matches_title(haystack: str, query: str) -> bool:
    text = (haystack or "").lower()
    core = _core_query(query)
    if not core:
        return True
    if core in text:
        return True
    tokens = _key_tokens(core)
    if not tokens:
        return True
    matched = [token for token in tokens if token in text]
    if len(tokens) >= 2:
        # Multi-word/multi-character titles need at least two independent hits, otherwise
        # "The Great Train Robbery" would match any film with "train" in its title.
        return len(matched) >= min(2, len(tokens))
    return bool(matched)


def _has_any(text: str, words: tuple[str, ...]) -> bool:
    low = (text or "").lower()
    return any(word.lower() in low for word in words)


def _lean_title(value: str) -> str:
    """Normalize a title for exact-ish feature-film matching (keeps CJK/Latin)."""
    text = html.unescape(re.sub(r"<[^>]+>", "", value or "")).lower()
    text = re.sub(
        r"(?:完整版|电影解说|影视解说|高清|超清|蓝光|中文字幕|中字|国语版|粤语版|普通话版|"
        r"国语|粤语|普通话|终极版|导演剪辑版|加长版|修复版|重制版|原版|正片|full\s*movie|"
        r"full\s*film|movie|film|hd|bd|4k|1080p|720p|480p)",
        "",
        text,
        flags=re.I,
    )
    text = re.sub(r"\b(?:19|20)\d{2}\b", "", text)
    return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", text)


def _is_verified_full_title(title: str, desc: str, query: str) -> bool:
    """Reject long commentary/reaction uploads that merely mention the film name.

    A candidate passes only when its title is essentially the film title, or it
    explicitly advertises a full feature (完整版/full movie/正片/中文字幕) while
    containing the requested title.  Length alone is never treated as proof.
    """
    combined = f"{title or ''} {desc or ''}"
    if _has_any(combined, _EXCLUDE_FULL):
        return False
    core = _lean_title(_core_query(query) or query)
    title_key = _lean_title(title)
    if not core or not title_key:
        return False
    if title_key == core:
        return True
    if not (title_key.startswith(core) or core in title_key):
        return False
    explicit = ("完整版", "full movie", "full film", "正片", "中文字幕", "高清电影", "电影完整版")
    return _has_any((title or "").lower(), explicit)


def _extract_prompt_chunks(prompt: str, movie_title: str) -> list[str]:
    """Extract character/action phrases from a natural-language prompt without an LLM."""
    title = _core_query(movie_title)
    text = (prompt or "").strip()
    # Keep quoted phrases first: e.g. 找“安迪”在雨中呼喊的片段
    quoted = re.findall(r"[“\"'「『]([^”\"'」』]{1,30})[”\"'」』]", text)
    cleaned = _CN_STOP_RE.sub(" ", text)
    chunks: list[str] = []
    for raw in quoted:
        cleaned = cleaned.replace(raw, " ")
        cleaned += " " + raw

    def add_chunk(value: str) -> None:
        value = value.strip().strip("-_/|")
        if not value or value.lower() in _EN_STOP:
            return
        low = value.lower()
        title_low = title.lower()
        if title_low and (low == title_low or (len(low) >= 3 and low in title_low)):
            return
        if re.fullmatch(r"[\u3400-\u9fff]{1}", value) or len(value) < 2:
            return
        # Drop pure generic Chinese words left over after stop-word splitting.
        if value in {"片段", "电影", "视频", "角色", "镜头", "场景", "画面", "剧情", "内容", "作品"}:
            return
        if low not in [c.lower() for c in chunks]:
            chunks.append(value)

    for part in re.split(r"[\s,，。.;；、!?！？:：/\\|()（）\[\]【】《》<>~～]+", cleaned):
        part = part.strip()
        if not part:
            continue
        # Mixed Chinese/English runs: keep CJK chunks and English words.
        cjk = re.findall(r"[\u3400-\u9fff]+", part)
        latin = re.findall(r"[A-Za-z0-9][A-Za-z0-9'_-]*", part)
        for run in cjk:
            if len(run) <= 8:
                add_chunk(run)
            else:
                add_chunk(run[:8])
                add_chunk(run[8:16])
        for word in latin:
            if word.lower() in _EN_STOP or len(word) < 2:
                continue
            # Split multi-word English phrases preserved as one token
            if re.search(r"[A-Za-z]", word):
                add_chunk(word)
    return chunks[:8]


def _score_text(text: str, chunks: list[str]) -> tuple[float, list[str]]:
    low = (text or "").lower()
    score = 0.0
    hits: list[str] = []
    for chunk in chunks:
        c = chunk.lower().strip()
        if not c:
            continue
        if c in low:
            score += 2.0 + min(len(c), 5)
            hits.append(chunk)
            continue
        if re.search(r"[\u3400-\u9fff]", c):
            grams = [c[i:i + 2] for i in range(len(c) - 1)]
            matched = [g for g in grams if g in low]
            if matched:
                score += 0.5 * len(matched)
                hits.append("+".join(matched))
        else:
            words = [w for w in re.split(r"\s+", c) if len(w) > 2]
            matched = [w for w in words if w in low]
            if matched:
                score += 0.7 * len(matched)
                hits.append("+".join(matched))
    return score, hits


# --------------------------------------------------------------------------
# Bilibili public search (anonymous cookie warm-up + polite pacing)
# --------------------------------------------------------------------------

_bili_lock = threading.RLock()
_bili_session: requests.Session | None = None
_bili_last_call = 0.0
_bili_view_cache: dict[str, tuple[float, dict]] = {}


def _new_bili_session() -> requests.Session:
    from .net import crawler_session, request_retry

    session = crawler_session(
        referer="https://www.bilibili.com/", origin="https://www.bilibili.com",
        accept_json=True,
    )
    try:
        request_retry(session, "GET", "https://www.bilibili.com/", retries=1, timeout=12)
    except Exception:
        pass
    return session


def _bili_get_session(refresh: bool = False) -> requests.Session:
    global _bili_session
    if _bili_session is None or refresh:
        _bili_session = _new_bili_session()
    return _bili_session


def _bili_api(path: str, params: dict[str, Any], *, timeout: float = 20.0, attempts: int = 2,
              min_gap: float = 0.35) -> dict:
    """Call a read-only Bilibili API with polite pacing and one cookie-refresh retry."""
    global _bili_last_call
    with _bili_lock:
        last_error: Exception | None = None
        for attempt in range(attempts + 1):
            wait = max(0.25, min_gap) - (time.time() - _bili_last_call)
            if wait > 0:
                time.sleep(min(wait, 3.0))
            session = _bili_get_session(refresh=attempt > 0)
            try:
                response = session.get("https://api.bilibili.com" + path, params=params, timeout=timeout)
                _bili_last_call = time.time()
            except Exception as exc:
                last_error = CrawlerError(f"哔哩哔哩请求失败：{exc}", status_code=502)
                time.sleep(0.8)
                continue
            if response.status_code == 412 or not response.content.strip():
                last_error = CrawlerError(
                    f"哔哩哔哩接口限流或返回空响应（HTTP {response.status_code}）", status_code=502)
                time.sleep(1.5)
                continue
            if response.status_code != 200:
                raise CrawlerError(f"哔哩哔哩接口返回 HTTP {response.status_code}", status_code=502)
            try:
                payload = response.json()
            except ValueError as exc:
                last_error = CrawlerError("哔哩哔哩接口返回了非 JSON 响应", status_code=502)
                continue
            if payload.get("code") != 0:
                last_error = CrawlerError(
                    f"哔哩哔哩接口错误 code={payload.get('code')} {payload.get('message', '')}".strip(),
                    status_code=502)
                continue
            return payload.get("data") or {}
        raise last_error or CrawlerError("哔哩哔哩请求失败", status_code=502)


def _parse_duration(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    parts = text.split(":")
    try:
        nums = [int(float(p)) for p in parts]
    except ValueError:
        return 0
    total = 0
    for num in nums:
        total = total * 60 + num
    return total


def _fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds or 0))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _bili_search_raw(keyword: str, *, duration: int | None = None, order: str | None = None) -> list[dict]:
    # Prefer the WBI-signed curl_cffi client (survives 412/empty risk control);
    # only fall back to the legacy bare-requests path if the new path fails.
    from . import bilibili

    try:
        rows = bilibili.search_videos(keyword, duration=duration, order=order, page_size=30)
        if rows:
            return rows
    except CrawlerError:
        pass
    params: dict[str, Any] = {"search_type": "video", "keyword": keyword, "page": 1}
    if duration:
        params["duration"] = str(duration)
    if order:
        params["order"] = order
    data = _bili_api("/x/web-interface/search/type", params, min_gap=1.0)
    rows = data.get("result") or []
    return [row for row in rows if isinstance(row, dict) and row.get("bvid")]


def _bili_view(bvid: str) -> dict:
    from . import bilibili

    try:
        return bilibili.video_view(bvid)
    except CrawlerError:
        pass
    now = time.time()
    cached = _bili_view_cache.get(bvid)
    if cached and now - cached[0] < 300:
        return cached[1]
    data = _bili_api("/x/web-interface/view", {"bvid": bvid}, min_gap=0.3)
    _bili_view_cache[bvid] = (now, data)
    return data


def _bili_result_card(row: dict, view: dict | None = None) -> dict[str, Any]:
    bvid = str(row.get("bvid") or (view or {}).get("bvid") or "")
    title = _strip_tags((view or {}).get("title") or row.get("title") or bvid)
    duration = int((view or {}).get("duration") or _parse_duration(row.get("duration")))
    pic = str((view or {}).get("pic") or row.get("pic") or "")
    if pic.startswith("//"):
        pic = "https:" + pic
    description = clean_text((view or {}).get("desc") or row.get("description") or "", 500)
    uploader = clean_text((view or {}).get("owner", {}).get("name") or row.get("author") or "", 120)
    return {
        "source": "bilibili", "source_label": "哔哩哔哩", "id": bvid,
        "title": title, "uploader": uploader, "cover": pic,
        "duration": duration, "duration_text": _fmt_duration(duration),
        "url": f"https://www.bilibili.com/video/{bvid}",
        "description": description,
        "play": int(row.get("play") or (view or {}).get("stat", {}).get("view") or 0),
        "videos": int((view or {}).get("videos") or 1),
        "verified": bool(view),
    }


def _bili_full_movie_candidates(query: str, limit: int) -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    q = query.strip()
    has_cjk = bool(re.search(r"[\u3400-\u9fff]", q))
    if has_cjk:
        queries = [q if "完整版" in q else f"{q} 完整版"]
        queries.append(f"{q} 电影 完整版" if "完整版" not in q else f"{q} 电影")
    else:
        queries = [q if "full movie" in q.lower() else f"{q} full movie", f"{q} 完整版"]
    queries = list(dict.fromkeys(queries))[:2]
    found: list[dict] = []
    seen: set[str] = set()
    for qi, keyword in enumerate(queries):
        try:
            rows = _bili_search_raw(keyword, duration=4)
        except CrawlerError as exc:
            errors.append(str(exc))
            continue
        # Pre-filter on cheap metadata before spending view-API calls.
        pre: list[dict] = []
        for row in rows:
            bvid = str(row.get("bvid") or "")
            if bvid in seen:
                continue
            title = _strip_tags(row.get("title") or "")
            desc = clean_text(row.get("description") or "", 300)
            dur = _parse_duration(row.get("duration"))
            if dur < 2400 or dur > 16200:
                continue
            if not _is_verified_full_title(title, desc, q):
                continue
            if not _matches_title(title + " " + desc, q):
                continue
            pre.append(row)
        verified: list[dict] = []
        for row in pre[:5]:
            bvid = str(row["bvid"])
            if bvid in seen:
                continue
            seen.add(bvid)
            try:
                view = _bili_view(bvid)
            except CrawlerError as exc:
                errors.append(f"{bvid}: {exc}")
                continue
            text = f"{view.get('title', '')} {view.get('desc', '')}"
            if int(view.get("videos") or 1) != 1:
                continue
            dur = int(view.get("duration") or 0)
            if dur < 2400 or dur > 16200:
                continue
            if not _is_verified_full_title(str(view.get("title") or ""), str(view.get("desc") or ""), q):
                continue
            if not _matches_title(text, q):
                continue
            card = _bili_result_card(row, view)
            # Score: explicit full-movie wording + title match + popularity + sensible runtime.
            text_low = text.lower()
            card["score"] = round(
                (3.0 if "完整版" in text_low or "full movie" in text_low else 0.0)
                + (2.0 if _core_query(q) and _core_query(q) in text_low else 0.0)
                + math.log10(card["play"] + 10) / 2.0
                + (1.0 if 4800 <= dur <= 9600 else 0.0), 3)
            card["full_movie"] = True
            card["match_note"] = "已校验单P正片（片名精确匹配，排除解说/合集/剧集）"
            verified.append(card)
        if verified:
            found.extend(verified)
            if len(found) >= max(2, min(3, limit // 2)) or qi == len(queries) - 1:
                break
    found.sort(key=lambda row: row.get("score", 0), reverse=True)
    return found[:limit], errors


def _bili_clip_candidates(query: str, movie_title: str, chunks: list[str], limit: int) -> tuple[list[dict], list[str]]:
    """Search short Bilibili clips for a movie + character/action prompt.

    When multiple character/action chunks are requested (e.g. 韦布, 于城, 黄玲),
    query each term individually and interleave results so no single character
    crowds out the others.
    """
    errors: list[str] = []
    terms_list = [c for c in chunks[:5] if c]
    per_term_queries: list[tuple[str, str]] = []
    if len(terms_list) > 1:
        for t in terms_list:
            per_term_queries.append((t, f"{movie_title} {t} 片段"))
    elif terms_list:
        per_term_queries.append((terms_list[0], f"{movie_title} {terms_list[0]} 片段"))
    per_term_queries.append(("", f"{movie_title} 原片 片段"))
    if not re.search(r"[\u3400-\u9fff]", movie_title):
        per_term_queries.append(("", f"{movie_title} {' '.join(terms_list[:2])} clip".strip()))

    buckets: dict[str, list[dict]] = {}
    seen: set[str] = set()
    for term_key, keyword in per_term_queries:
        try:
            page_rows = _bili_search_raw(keyword, duration=1, order="click")
        except CrawlerError as exc:
            errors.append(str(exc))
            continue
        bucket = buckets.setdefault(term_key, [])
        for row in page_rows:
            bvid = str(row.get("bvid") or "")
            if not bvid or bvid in seen:
                continue
            title = _strip_tags(row.get("title") or "")
            desc = clean_text(row.get("description") or "", 300)
            dur = _parse_duration(row.get("duration"))
            if dur < 10 or dur > 780:
                continue
            if _has_any(title + " " + desc, _EXCLUDE_CLIP):
                continue
            if not _matches_title(title + " " + desc, movie_title):
                continue
            score_terms = [term_key] if term_key else terms_list
            score, hits = _score_text(title + " " + desc, score_terms) if score_terms else (0.0, [])
            play = int(row.get("play") or 0)
            rank = score * 3.0 + math.log10(play + 10) * 0.8
            # Slightly prefer clean movie clips over heavy fan-edits / commentary.
            if any(w in (title + " " + desc) for w in ("原片", "名场面", "片段", "台词", "cut")):
                rank += 1.2
            card = _bili_result_card(row)
            card.update(score=round(rank, 3), prompt_hits=hits,
                        prompt_match=bool(score > 0), query=keyword, matched_term=term_key)
            seen.add(bvid)
            bucket.append(card)
        bucket.sort(key=lambda c: c.get("score", 0), reverse=True)

    # Round-robin interleave across character buckets so every requested character is represented.
    pool: list[dict] = []
    ordered_keys = [t for t in terms_list if buckets.get(t)] + ([""] if buckets.get("") else [])
    cursors = {k: 0 for k in ordered_keys}
    while ordered_keys and len(pool) < max(limit * 3, 12):
        progressed = False
        for k in ordered_keys:
            b = buckets[k]
            if cursors[k] < len(b):
                pool.append(b[cursors[k]])
                cursors[k] += 1
                progressed = True
        if not progressed:
            break

    final: list[dict] = []
    for card in pool[: max(limit * 2, 8)]:
        if len(final) >= limit:
            break
        try:
            view = _bili_view(card["id"])
        except CrawlerError as exc:
            errors.append(f"{card['id']}: {exc}")
            continue
        if int(view.get("videos") or 1) != 1:
            continue
        dur = int(view.get("duration") or 0)
        if dur < 10 or dur > 780:
            continue
        text = f"{view.get('title', '')} {view.get('desc', '')}"
        if _has_any(text, _EXCLUDE_CLIP):
            continue
        scored = _card_from_view(view, card)
        final.append(scored)
    return final, errors


def _card_from_view(view: dict, fallback: dict | None = None) -> dict:
    fallback = fallback or {}
    bvid = str(view.get("bvid") or fallback.get("id") or "")
    card = _bili_result_card({"bvid": bvid, "duration": view.get("duration")}, view)
    card.update(
        score=fallback.get("score", 0), prompt_hits=fallback.get("prompt_hits", []),
        prompt_match=fallback.get("prompt_match", False), query=fallback.get("query", ""),
    )
    return card


# --------------------------------------------------------------------------
# Internet Archive search
# --------------------------------------------------------------------------


def _ia_get(url: str, params: dict | list | None = None, *, timeout: float = 25.0, attempts: int = 3) -> requests.Response:
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = external_session().get(url, params=params, timeout=timeout)
            if response.status_code == 200:
                return response
            last_error = CrawlerError(f"Internet Archive 返回 HTTP {response.status_code}", status_code=502)
        except requests.RequestException as exc:
            last_error = CrawlerError(f"Internet Archive 请求失败：{exc}", status_code=502)
        time.sleep(0.7 * (attempt + 1))
    raise last_error or CrawlerError("Internet Archive 请求失败", status_code=502)


def _ia_pick_video(files: list[dict]) -> tuple[dict | None, float]:
    candidates: list[tuple[int, int, dict, float]] = []
    for file in files:
        name = str(file.get("name") or "")
        ext = Path(name).suffix.lower()
        if ext not in {".mp4", ".mkv", ".webm", ".ogv", ".mov"}:
            continue
        try:
            length = float(str(file.get("length") or 0).split(":")[0]) if file.get("length") else 0.0
        except ValueError:
            length = 0.0
        if not (2400.0 <= length <= 21600.0):
            continue
        try:
            size = int(file.get("size") or 0)
        except ValueError:
            size = 0
        fmt_rank = 0 if ext == ".mp4" else 1
        # Keep the smallest valid MP4 derivative; full movies at low res are enough for clip sourcing.
        candidates.append((fmt_rank, size if size > 0 else 1 << 62, file, length))
    if not candidates:
        return None, 0.0
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, _, file, length = candidates[0]
    return file, length


def _archive_item(identifier: str, query: str = "") -> tuple[dict | None, str]:
    try:
        meta_resp = _ia_get(f"https://archive.org/metadata/{urllib.parse.quote(identifier)}", timeout=25.0)
        payload = meta_resp.json()
    except Exception as exc:  # noqa: BLE001
        return None, f"{identifier}: {exc}"
    meta = payload.get("metadata") or {}
    files = payload.get("files") or []
    video, length = _ia_pick_video(files)
    if not video:
        return None, ""
    title = clean_text(meta.get("title") or payload.get("metadata", {}).get("title") or identifier, 240)
    if query and not _matches_title(title, query):
        return None, ""
    if _has_any(title + " " + str(meta.get("description") or ""), _EXCLUDE_FULL):
        return None, ""
    name = str(video.get("name") or "")
    srt_files = []
    for file in files:
        fname = str(file.get("name") or "")
        if Path(fname).suffix.lower() in {".srt", ".vtt"}:
            srt_files.append(fname)
    # Prefer Chinese/English subtitle sidecars first, but keep all for fallback.
    srt_files.sort(key=lambda n: (0 if re.search(r"(zh|chs|cht|chinese|zh-cn|zh-hans)", n, re.I) else 1,
                                  0 if n.lower().endswith(".srt") else 1, len(n)))
    description = clean_text(meta.get("description") or "", 500)
    creator = meta.get("creator")
    if isinstance(creator, list):
        uploader = " / ".join(str(x) for x in creator[:2])
    else:
        uploader = str(creator or "Internet Archive")
    try:
        size = int(video.get("size") or 0)
    except ValueError:
        size = 0
    return {
        "source": "archive", "source_label": "Internet Archive", "id": identifier,
        "title": title, "uploader": uploader,
        "cover": f"https://archive.org/services/img/{urllib.parse.quote(identifier)}",
        "duration": int(length), "duration_text": _fmt_duration(length),
        "url": f"https://archive.org/details/{identifier}",
        "stream_url": f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(name)}",
        "file_name": name, "size_bytes": size, "year": str(meta.get("year") or ""),
        "description": description, "subtitle_files": srt_files[:5],
        "verified": True, "videos": 1,
    }, ""


def _archive_movie_search(query: str, limit: int) -> tuple[list[dict], list[str]]:
    q_core = query.strip().replace('"', " ")
    rows = max(8, min(limit * 3, 24))
    params = [
        ("q", f'title:("{q_core}") AND mediatype:movies'),
        ("fl[]", "identifier"), ("fl[]", "title"), ("fl[]", "year"),
        ("fl[]", "downloads"), ("fl[]", "language"),
        ("rows", str(rows)), ("page", "1"), ("output", "json"),
        ("sort[]", "downloads desc"),
    ]
    errors: list[str] = []
    try:
        response = _ia_get("https://archive.org/advancedsearch.php", params=params, timeout=25.0)
        docs = (response.json().get("response") or {}).get("docs") or []
    except Exception as exc:  # noqa: BLE001
        return [], [f"Internet Archive 搜索失败：{exc}"]
    ids = [str(doc.get("identifier")) for doc in docs if doc.get("identifier")][: max(limit * 2, 8)]
    found: list[dict] = []
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="ia-meta") as pool:
        futures = {pool.submit(_archive_item, ident, query): ident for ident in ids}
        for future in as_completed(futures):
            try:
                item, err = future.result()
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))
                continue
            if err:
                errors.append(err)
            if item:
                found.append(item)
    found.sort(key=lambda item: (item.get("year") or "", item.get("duration") or 0), reverse=True)
    return found[:limit], errors[:4]


# --------------------------------------------------------------------------
# Search facade
# --------------------------------------------------------------------------


def _probe_url(query: str) -> list[dict]:
    """Resolve a pasted video URL (Bilibili / Douyin / YouTube / generic) into a movie candidate."""
    url = extract_url(query)
    if not url:
        raise CrawlerError("没有识别到视频链接，请粘贴完整的 http(s) 链接或平台分享文案", status_code=422)
    if re.search(r"(?:douyin\.com|iesdouyin\.com)", url, re.I):
        # Public iesdouyin SSR page + no-login snssdk play URL; avoids yt-dlp's
        # "Fresh cookies needed" error on Douyin web pages.
        from . import douyin

        card = douyin.resolve_url(url)
        dur = float(card.get("duration") or 0)
        return [{
            "source": "douyin", "source_label": "抖音", "id": str(card.get("id") or ""),
            "title": card.get("title") or "抖音视频", "uploader": card.get("uploader") or "",
            "cover": card.get("cover") or "", "duration": dur,
            "duration_text": _fmt_duration(dur), "url": url,
            "webpage_url": card.get("url") or url,
            "description": card.get("description") or "",
            "stream_url": card.get("stream_url") or "",
            "stream_urls": card.get("stream_urls") or [],
            "verified": True, "videos": 1, "direct": True,
        }]
    bv_match = re.search(r"(BV[0-9A-Za-z]{10})", url)
    if "bilibili.com" in url and bv_match:
        view = _bili_view(bv_match.group(1))
        return [_card_from_view(view)]
    try:
        from yt_dlp import YoutubeDL
    except Exception as exc:
        raise CrawlerError("未安装 yt-dlp，无法解析视频链接", status_code=503) from exc
    opts: dict[str, Any] = {"quiet": True, "no_warnings": True, "noplaylist": False, "skip_download": True}
    cookies = os.environ.get("STORYVISION_YTDLP_COOKIES")
    if cookies:
        opts["cookiefile"] = cookies
    try:
        info = YoutubeDL(opts).extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001
        low = str(exc).lower()
        if "douyin" in url and ("cookie" in low or "login" in low):
            raise CrawlerError(
                "抖音链接需要登录 Cookie：请设置 STORYVISION_YTDLP_COOKIES 指向 cookies.txt 后重试", status_code=422) from exc
        raise CrawlerError(f"无法解析该视频链接：{str(exc)[:300]}", status_code=422) from exc
    if info.get("_type") == "playlist" and info.get("entries"):
        entries = [e for e in info["entries"] if e]
        if not entries:
            raise CrawlerError("链接中没有可下载的视频", status_code=422)
        info = entries[0]
    source = "douyin" if "douyin" in url else ("bilibili" if "bilibili" in url else ("youtube" if "youtube" in url or "youtu.be" in url else "url"))
    webpage = str(info.get("webpage_url") or url)
    dur = int(info.get("duration") or 0)
    return [{
        "source": source, "source_label": {"douyin": "抖音", "bilibili": "哔哩哔哩", "youtube": "YouTube"}.get(source, "视频链接"),
        "id": str(info.get("id") or hashlib.sha1(url.encode()).hexdigest()[:12]),
        "title": clean_text(info.get("title") or url, 240),
        "uploader": clean_text(info.get("uploader") or info.get("channel") or "", 120),
        "cover": str(info.get("thumbnail") or ""),
        "duration": dur, "duration_text": _fmt_duration(dur),
        "url": url, "webpage_url": webpage, "description": clean_text(info.get("description") or "", 500),
        "verified": True, "videos": 1, "direct": True,
    }]


def search_movies(query: str, limit: int = 8) -> dict[str, Any]:
    query = (query or "").strip()
    if not query:
        raise CrawlerError("请输入电影名或视频链接", status_code=422)
    limit = max(1, min(int(limit or 8), 16))
    link = extract_url(query)
    if link:
        results = _probe_url(link)
        for row in results:
            row.setdefault("clip_title", _display_query_title(row.get("title") or query))
        return {
            "query": query, "results": results[:limit],
            "providers": [{"key": "url", "label": "视频链接", "status": "ok"}],
            "warnings": [],
        }
    results: list[dict] = []
    providers: list[dict] = []
    warnings: list[str] = []
    query_title = _display_query_title(query)

    # 1) LibreTV-compatible Apple CMS collections first.  These expose real
    # single-film ("正片") metadata and direct HLS streams; yt-dlp downloads
    # them.  This replaces the old heuristic that presented long Bilibili
    # commentary/reaction uploads as "complete movies".
    from . import cms_movies

    try:
        cms = cms_movies.search_cms(query, limit=max(4, limit))
        cms_rows = cms.get("results") or []
        cms_errors = cms.get("errors") or []
        if cms_rows:
            cached = _find_cached_local_movie(query_title)
            for row in cms_rows:
                row.setdefault("clip_title", query_title)
                if cached:
                    cmeta, _ = cached
                    row["local_job_id"] = cmeta.get("job_id") or ""
                    row["local_size_bytes"] = cmeta.get("size_bytes") or 0
                    row["local_duration_s"] = cmeta.get("duration_s") or 0
            providers.append({
                "key": "libretv", "label": "LibreTV 采集源",
                "status": "ok", "count": len(cms_rows),
                "message": "仅返回单集正片，已排除解说、剧集与预告",
            })
            return {
                "query": query, "results": cms_rows[:limit],
                "providers": providers, "warnings": cms_errors[:3],
            }
        providers.append({"key": "libretv", "label": "LibreTV 采集源", "status": "empty",
                          "count": 0, "message": cms_errors[0] if cms_errors else "未找到单集正片"})
        warnings.extend(cms_errors[:2])
    except Exception as exc:  # noqa: BLE001 - fall back to Archive/Bilibili below
        message = f"LibreTV 采集源检索失败：{str(exc)[:160]}"
        providers.append({"key": "libretv", "label": "LibreTV 采集源", "status": "error", "message": message})
        warnings.append(message)

    def run_bili() -> tuple[list[dict], list[str], str | None]:
        try:
            rows, errs = _bili_full_movie_candidates(query, max(4, limit - 2))
            return rows, errs, None
        except CrawlerError as exc:
            return [], [], str(exc)

    def run_archive() -> tuple[list[dict], list[str], str | None]:
        try:
            rows, errs = _archive_movie_search(query, min(4, max(2, limit // 2)))
            return rows, errs, None
        except Exception as exc:  # noqa: BLE001
            return [], [], str(exc)

    # The two providers are independent; fan them out so the slower one doesn't serialize the UI.
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="movie-search") as pool:
        bili_future = pool.submit(run_bili)
        arch_future = pool.submit(run_archive)
        bili, bili_errors, bili_error = bili_future.result()
        archive, ia_errors, ia_error = arch_future.result()
    if bili_error:
        providers.append({"key": "bilibili", "label": "哔哩哔哩", "status": "error", "message": bili_error})
        warnings.append(bili_error)
    else:
        providers.append({"key": "bilibili", "label": "哔哩哔哩", "status": "ok" if bili else "empty",
                          "count": len(bili), "message": bili_errors[0] if bili_errors and not bili else ""})
        results.extend(bili)
        warnings.extend(bili_errors[:2])
    if ia_error:
        providers.append({"key": "archive", "label": "Internet Archive", "status": "error", "message": ia_error})
        warnings.append(ia_error)
    else:
        providers.append({"key": "archive", "label": "Internet Archive", "status": "ok" if archive else "empty",
                          "count": len(archive), "message": ia_errors[0] if ia_errors and not archive else ""})
        results.extend(archive)
        warnings.extend(ia_errors[:2])
    for row in results:
        row.setdefault("clip_title", query_title)
    # Interleave one archive result per three Bilibili results, preserving relevance.
    bili_rows = [r for r in results if r["source"] == "bilibili"]
    arch_rows = [r for r in results if r["source"] == "archive"]
    merged: list[dict] = []
    while bili_rows or arch_rows:
        for _ in range(3):
            if bili_rows:
                merged.append(bili_rows.pop(0))
        if arch_rows:
            merged.append(arch_rows.pop(0))
    return {"query": query, "results": merged[: limit + 4], "providers": providers, "warnings": warnings[:4]}


# --------------------------------------------------------------------------
# Movie download
# --------------------------------------------------------------------------

_SOURCE_LABELS = {"cms": "LibreTV 采集源", "bilibili": "哔哩哔哩", "archive": "Internet Archive",
                  "douyin": "抖音", "youtube": "YouTube", "url": "视频链接"}


def _has_cookie_file() -> bool:
    path = os.environ.get("STORYVISION_YTDLP_COOKIES", "").strip()
    return bool(path and Path(path).is_file())


def _ytdlp_download(url: str, dest_dir: Path, *, fmt: str, headers: dict | None = None,
                    hook=None, prefix: str = "source") -> Path:
    """Download one URL with yt-dlp and return the merged media file."""
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError
    except Exception as exc:
        raise CrawlerError("未安装 yt-dlp，请运行 pip install yt-dlp", status_code=503) from exc
    dest_dir.mkdir(parents=True, exist_ok=True)
    outtmpl = str(dest_dir / f"{prefix}.%(ext)s")

    def _hook(data: dict) -> None:
        if not hook:
            return
        if data.get("status") == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            done = data.get("downloaded_bytes") or 0
            hook(int(done * 100 / total) if total else 0, done, total, data.get("speed") or 0)
        elif data.get("status") == "finished":
            hook(100, 0, 0, 0)

    opts: dict[str, Any] = {
        "format": fmt,
        "outtmpl": outtmpl,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 40,
        "progress_hooks": [_hook],
        "overwrites": True,
        "windowsfilenames": False,
        "concurrent_fragment_downloads": 1,
    }
    if headers:
        opts["http_headers"] = headers
    cookies = os.environ.get("STORYVISION_YTDLP_COOKIES", "").strip()
    if cookies and Path(cookies).is_file():
        opts["cookiefile"] = cookies
    try:
        with YoutubeDL(opts) as ydl:
            ydl.download([url])
    except DownloadError as exc:
        msg = str(exc)
        low = msg.lower()
        if "cookie" in low or "sign in" in low or "login" in low:
            raise CrawlerError(
                "该平台需要登录 Cookie 才能下载。请导出 cookies.txt 并设置 STORYVISION_YTDLP_COOKIES 后重试；"
                f"原始错误：{msg[:220]}", status_code=422) from exc
        raise CrawlerError(f"下载失败：{msg[:400]}", status_code=502) from exc
    except Exception as exc:  # noqa: BLE001
        raise CrawlerError(f"下载失败：{str(exc)[:400]}", status_code=502) from exc
    files = [p for p in dest_dir.glob(f"{prefix}.*")
             if p.is_file() and not p.name.endswith((".part", ".ytdl", ".json", ".jpg", ".webp", ".png"))
             and p.suffix.lower() in {".mp4", ".mkv", ".webm", ".flv", ".mov", ".m4a", ".ts"}]
    files = [p for p in files if not p.name.endswith(".part")]
    if not files:
        raise CrawlerError("yt-dlp 执行结束但没有找到媒体文件", status_code=502)
    files.sort(key=lambda p: p.stat().st_size, reverse=True)
    return files[0]


def _to_mp4(source: Path, target: Path) -> Path:
    """Ensure the downloaded media is an MP4 that browsers and ffmpeg can handle."""
    if source.resolve() == target.resolve():
        return target
    if source.suffix.lower() == ".mp4":
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.unlink()
        source.replace(target)
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", str(source),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", str(target),
    ], capture_output=True, text=True, errors="replace")
    if proc.returncode != 0 or not target.is_file():
        # Fall back to a stream-copy remux; some codecs cannot be transcoded quickly.
        proc2 = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(source),
                                "-c", "copy", "-movflags", "+faststart", str(target)],
                               capture_output=True, text=True, errors="replace")
        if proc2.returncode != 0 or not target.is_file():
            raise CrawlerError(f"下载完成但转换为 MP4 失败：{(proc.stderr or proc2.stderr)[-300:]}", status_code=502)
    try:
        source.unlink()
    except OSError:
        pass
    return target


def _probe_media(path: Path) -> dict[str, Any]:
    try:
        from storyvision.core.editors import assemble as ed
        streams = ed.probe_streams(path)
        duration = ed.probe_duration(path)
    except Exception:
        streams, duration = [], 0.0
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    return {
        "duration_s": round(float(duration or 0.0), 3),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "has_audio": has_audio,
        "has_video": bool(video),
    }


def _stream_to_file(url: str, dest: Path, *, progress=None, attempts: int = 3) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            with external_session().get(url, stream=True, timeout=(20, 120)) as response:
                response.raise_for_status()
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                with tmp.open("wb") as handle:
                    for chunk in response.iter_content(1 << 18):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total)
            if tmp.stat().st_size < 100_000:
                raise CrawlerError("下载文件过小，可能不是有效视频", status_code=502)
            tmp.replace(dest)
            return dest
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(0.8 * (attempt + 1))
    raise CrawlerError(f"下载失败：{str(last_error)[:300]}", status_code=502)


def _save_archive_subtitles(identifier: str, dest_dir: Path) -> str:
    """Download the best sidecar subtitle from Internet Archive (usually .asr.srt)."""
    try:
        meta_resp = _ia_get(f"https://archive.org/metadata/{urllib.parse.quote(identifier)}", timeout=25.0)
        files = meta_resp.json().get("files") or []
    except Exception:
        return ""
    names = [str(f.get("name") or "") for f in files
             if Path(str(f.get("name") or "")).suffix.lower() in {".srt", ".vtt"}]
    names.sort(key=lambda n: (0 if re.search(r"(zh|chs|cht|chinese|zh-cn|zh-hans)", n, re.I) else 1,
                              0 if n.lower().endswith(".srt") else 1, len(n)))
    for name in names[:3]:
        url = f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(name)}"
        try:
            response = _ia_get(url, timeout=40.0)
            target = dest_dir / ("subtitles.srt" if name.lower().endswith(".srt") else "subtitles.vtt")
            target.write_bytes(response.content)
            if target.stat().st_size > 200:
                return target.name
        except Exception:
            continue
    return ""


def _save_bilibili_subtitles(bvid: str, dest_dir: Path) -> str:
    """Try Bilibili CC/AI subtitles when the uploader provided them (often absent)."""
    try:
        view = _bili_view(bvid)
        entries = ((view.get("subtitle") or {}).get("list") or [])
        for entry in entries:
            sub_url = str(entry.get("subtitle_url") or "")
            if sub_url.startswith("//"):
                sub_url = "https:" + sub_url
            if not sub_url.startswith("http"):
                continue
            response = external_session().get(sub_url, timeout=20)
            body = (response.json().get("body") or [])
            if not body:
                continue

            def ts(seconds: float) -> str:
                ms = int(round(float(seconds) * 1000))
                h, rem = divmod(ms, 3600000)
                m, rem = divmod(rem, 60000)
                s, milli = divmod(rem, 1000)
                return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"

            lines = []
            for idx, cue in enumerate(body, 1):
                lines.append(f"{idx}\n{ts(cue.get('from', 0))} --> {ts(cue.get('to', 0))}\n{cue.get('content', '').strip()}\n")
            target = dest_dir / "subtitles.srt"
            target.write_text("\n".join(lines), "utf-8")
            return target.name
    except Exception:
        return ""
    return ""


def _public_movie(meta: dict) -> dict:
    return {k: v for k, v in meta.items() if k not in {"path", "subtitle_path"}}


def _run_movie_download(ctx, item: dict) -> dict:
    source = str(item.get("source") or "").strip().lower()
    title = clean_text(item.get("title"), 240)
    if source not in _SOURCE_LABELS:
        raise CrawlerError("不支持的电影来源", status_code=422)
    job_dir = asset_dir("movies") / ctx.job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    subtitle_name = ""
    played = 0.0

    def progress(pct: int, done: int = 0, total: int = 0, speed: float = 0, note: str = "") -> None:
        nonlocal played
        played = max(played, min(100, pct))
        if note:
            ctx.progress(4 + int(played * 0.84), note)
        elif total:
            ctx.progress(4 + int(played * 0.84),
                         f"下载中 {done / 1048576:.1f} / {total / 1048576:.1f} MiB")
        else:
            ctx.progress(4 + int(played * 0.84), f"下载中 {done / 1048576:.1f} MiB")

    def hook(pct: int, done: int, total: int, speed: float) -> None:
        progress(pct, done, total, speed)

    max_height = int(os.environ.get("STORYVISION_MOVIE_MAX_HEIGHT", "480") or 480)
    if source == "bilibili":
        bvid = str(item.get("id") or "")
        if not _BV.fullmatch(bvid):
            raise CrawlerError("哔哩哔哩视频 BV 号无效", status_code=422)
        url = f"https://www.bilibili.com/video/{bvid}"
        fmt = (f"bv*[height<={max_height}]+ba/b[height<={max_height}]/"
               f"bv*[width<={max_height}]+ba/b[width<={max_height}]/bv*+ba/b")
        progress(2, note=f"正在通过 yt-dlp 下载哔哩哔哩完整版（≤{max_height}p）…")
        downloaded = _ytdlp_download(url, job_dir, fmt=fmt, prefix="source", hook=hook,
                                     headers={"Referer": "https://www.bilibili.com/", "User-Agent": UA})
        movie_path = _to_mp4(downloaded, job_dir / "movie.mp4")
        progress(92, note="尝试获取 CC/AI 字幕…")
        subtitle_name = _save_bilibili_subtitles(bvid, job_dir)
        page_url = url
    elif source == "archive":
        identifier = str(item.get("id") or "")
        if not _ARCHIVE_ID.fullmatch(identifier):
            raise CrawlerError("Internet Archive 条目 ID 无效", status_code=422)
        progress(2, note="读取 Internet Archive 元数据…")
        meta_resp = _ia_get(f"https://archive.org/metadata/{urllib.parse.quote(identifier)}", timeout=25.0)
        payload = meta_resp.json()
        files = payload.get("files") or []
        video, length = _ia_pick_video(files)
        if not video:
            raise CrawlerError("该条目没有可用 MP4 全片文件", status_code=422)
        file_name = str(video.get("name") or "")
        title = clean_text((payload.get("metadata") or {}).get("title") or title, 240) or title
        progress(5, note=f"从 Internet Archive 下载 {file_name}（约 {int(video.get('size') or 0) / 1048576:.0f} MiB）…")
        url = f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(file_name)}"
        raw_path = job_dir / ("source" + (Path(file_name).suffix or ".mp4"))
        _stream_to_file(url, raw_path, progress=lambda done, total: progress(
            int(done * 100 / total) if total else 0, done, total or int(video.get("size") or 0)))
        movie_path = _to_mp4(raw_path, job_dir / "movie.mp4")
        progress(92, note="下载 Internet Archive 字幕…")
        subtitle_name = _save_archive_subtitles(identifier, job_dir)
        page_url = f"https://archive.org/details/{identifier}"
    elif source == "cms":
        from . import cms_movies

        candidates = cms_movies.raw_candidates(item)
        if not candidates:
            raise CrawlerError("缺少完整版播放地址，请重新搜索该电影", status_code=422)
        failures: list[str] = []
        downloaded: Path | None = None
        page_url = str(item.get("url") or item.get("source_url") or "")
        for index, row in enumerate(candidates[:4]):
            label = str(row.get("label") or "正片")[:30]
            try:
                progress(2, note=f"正在解析 LibreTV 正片地址（{label}）…")
                stream_url, headers = cms_movies.resolve_candidate(row)
                progress(4, note=f"正在通过 yt-dlp 下载 LibreTV 完整版（{label}）…")
                fmt = f"best[height<={max_height}]/best"
                downloaded = _ytdlp_download(
                    stream_url, job_dir, fmt=fmt, prefix="source", hook=hook, headers=headers
                )
                page_url = str(item.get("url") or row.get("url") or stream_url)
                break
            except CrawlerError as exc:
                failures.append(str(exc)[:180])
                # Remove failed partial output before trying the next collection/stream.
                for stale in job_dir.glob("source.*"):
                    if stale.suffix.lower() not in {".json", ".jpg", ".webp", ".png"}:
                        stale.unlink(missing_ok=True)
        if downloaded is None:
            raise CrawlerError(
                "完整版下载失败：" + ("；".join(failures[:2]) or "没有可用的正片播放地址"),
                status_code=502,
            )
        movie_path = _to_mp4(downloaded, job_dir / "movie.mp4")
    else:
        url = str(item.get("url") or item.get("webpage_url") or "").strip()
        if not re.match(r"^https?://", url):
            raise CrawlerError("该来源需要有效的视频链接", status_code=422)
        direct_done = False
        downloaded: Path | None = None
        if source == "douyin":
            # Prefer direct CDN/no-cookie play URLs from the H5 search card or
            # the public share-page resolver; this bypasses yt-dlp's login wall.
            from . import douyin as douyin_mod
            from .net import download_media

            streams = [str(u) for u in (item.get("stream_urls") or []) if str(u).startswith("http")]
            if item.get("stream_url") and item["stream_url"] not in streams:
                streams.insert(0, str(item["stream_url"]))
            page_url = str(item.get("webpage_url") or url)
            if not streams:
                try:
                    resolved = douyin_mod.resolve_url(url)
                    streams = list(resolved.get("stream_urls") or [])
                    page_url = resolved.get("url") or page_url
                    title = title or str(resolved.get("title") or "")
                except CrawlerError:
                    streams = []
            if streams:
                progress(2, note="正在通过抖音免登录直链下载（自动尝试无水印播放源）…")
                try:
                    downloaded = download_media(
                        streams, job_dir, prefix="source",
                        headers={"Referer": "https://www.douyin.com/", "Accept": "*/*"},
                        mobile=True, hook=hook,
                    )
                    movie_path = _to_mp4(downloaded, job_dir / "movie.mp4")
                    direct_done = True
                except CrawlerError:
                    direct_done = False
        if not direct_done:
            if source in {"douyin", "youtube"} and not _has_cookie_file():
                raise CrawlerError(
                    f"{_SOURCE_LABELS[source]} yt-dlp 回退通道需要登录 Cookie（直链通道也不可用）。"
                    "请导出 cookies.txt 并设置 STORYVISION_YTDLP_COOKIES 后重试，或改用哔哩哔哩/Internet Archive。",
                    status_code=422)
            fmt = (f"bv*[height<={max_height}]+ba/b[height<={max_height}]/"
                   f"bv*[width<={max_height}]+ba/b[width<={max_height}]/bv*+ba/b")
            progress(2, note=f"正在通过 yt-dlp 下载{_SOURCE_LABELS[source]}视频…")
            downloaded = _ytdlp_download(url, job_dir, fmt=fmt, prefix="source", hook=hook,
                                         headers={"User-Agent": UA})
            movie_path = _to_mp4(downloaded, job_dir / "movie.mp4")
            page_url = str(item.get("webpage_url") or url)

    probe = _probe_media(movie_path)
    if not probe["has_video"]:
        raise CrawlerError("下载的文件不含视频流", status_code=502)
    try:
        min_full_s = max(5.0, float(os.environ.get("STORYVISION_MOVIE_MIN_FULL_SECONDS", "60")))
    except ValueError:
        min_full_s = 60.0
    if source == "cms" and probe["duration_s"] < min_full_s:
        raise CrawlerError(
            f"下载结果只有 {probe['duration_s']:.0f} 秒，疑似预告/片段而不是完整正片；"
            f"已拒绝把它当作完整版保存（完整片下限 {min_full_s:.0f} 秒，可用 "
            "STORYVISION_MOVIE_MIN_FULL_SECONDS 调整）。",
            status_code=502,
        )
    progress(96, note="校验成片并写入元数据…")
    meta = {
        "job_id": ctx.job_id, "movie_id": ctx.job_id,
        "title": title, "clip_title": clean_text(item.get("clip_title") or title, 240),
        "source": source, "source_label": _SOURCE_LABELS[source],
        "source_url": page_url, "id": str(item.get("id") or ""),
        "uploader": clean_text(item.get("uploader"), 120),
        "cover": str(item.get("cover") or ""),
        "path": str(movie_path), "filename": "movie.mp4",
        "duration_s": probe["duration_s"], "width": probe["width"], "height": probe["height"],
        "size_bytes": movie_path.stat().st_size,
        "subtitles": subtitle_name,
        "subtitle_path": str(job_dir / subtitle_name) if subtitle_name else "",
        "downloaded_at": time.time(),
    }
    atomic_write_json(job_dir / "movie.json", meta)
    ctx.progress(100, "完整版电影已下载")
    return _public_movie(meta)


def start_movie_download(item: dict[str, Any]) -> str:
    source = str(item.get("source") or "").strip().lower()
    if source not in _SOURCE_LABELS:
        raise CrawlerError("不支持的电影来源", status_code=422)
    if source == "bilibili" and not _BV.fullmatch(str(item.get("id") or "")):
        raise CrawlerError("哔哩哔哩视频 BV 号无效", status_code=422)
    if source == "archive" and not _ARCHIVE_ID.fullmatch(str(item.get("id") or "")):
        raise CrawlerError("Internet Archive 条目 ID 无效", status_code=422)
    if source == "cms":
        from . import cms_movies

        if cms_movies.disabled():
            raise CrawlerError("LibreTV 采集源已关闭", status_code=422)
        if not cms_movies.raw_candidates(item):
            raise CrawlerError("缺少完整版播放地址，请重新搜索该电影", status_code=422)
    if source in {"douyin", "youtube", "url"} and not re.match(r"^https?://", str(item.get("url") or "")):
        raise CrawlerError("该来源需要有效的视频链接", status_code=422)
    if not str(item.get("title") or "").strip():
        raise CrawlerError("缺少电影标题", status_code=422)
    payload = {k: item.get(k) for k in (
        "source", "id", "title", "clip_title", "url", "duration", "uploader", "cover", "description",
        "stream_url", "stream_urls", "play_url", "play_from", "direct", "stream_candidates",
        "source_name", "year",
    )}
    return jobs.submit("movie_download", lambda ctx: _run_movie_download(ctx, payload),
                       meta={"title": item.get("title"), "source": source})


def _movie_meta(job_id: str) -> dict:
    job_id = (job_id or "").strip()
    if not _MOVIE_JOB.fullmatch(job_id):
        raise CrawlerError("电影任务 ID 无效", status_code=422)
    meta = read_json(asset_dir("movies") / job_id / "movie.json")
    if not meta or not Path(meta.get("path") or "").is_file():
        raise CrawlerError("完整版电影尚未下载完成或文件已丢失", status_code=404)
    return meta


# --------------------------------------------------------------------------
# Subtitles, scene cutting and clip search
# --------------------------------------------------------------------------

_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*"
    r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")


def _ts_to_seconds(hours: str | None, minutes: str, seconds: str, fraction: str) -> float:
    # Internet Archive ASR SRT uses centiseconds ("00:01:01,95"), not milliseconds.
    millis = int((fraction or "0").ljust(3, "0")[:3])
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + millis / 1000.0


def _parse_subtitles(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    cues: list[dict[str, Any]] = []
    for block in re.split(r"\n\s*\n", raw):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        ts_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if ts_index is None:
            continue
        match = _TIME_RE.search(lines[ts_index])
        if not match:
            continue
        start = _ts_to_seconds(*match.groups()[:4])
        end = _ts_to_seconds(*match.groups()[4:])
        text = " ".join(lines[ts_index + 1:])
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\{\\[^}]*\}", " ", text)
        text = html.unescape(text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text or end <= start:
            continue
        cues.append({"start": start, "end": end, "text": text})
    cues.sort(key=lambda c: c["start"])
    return cues


def _scene_cuts(path: Path, *, timeout: float = 40.0) -> list[float]:
    """Best-effort scene boundaries from keyframes; never block clip extraction on this."""
    try:
        proc = subprocess.run([
            "ffmpeg", "-hide_banner", "-nostats", "-skip_frame", "nokey", "-i", str(path),
            "-vf", "scale=160:-2,select='gt(scene,0.3)',metadata=print", "-an", "-f", "null", "-",
        ], capture_output=True, text=True, errors="replace", timeout=timeout)
        cuts = [float(x) for x in re.findall(r"pts_time:([\d.]+)", proc.stderr)]
        return sorted(set(cuts))
    except Exception:
        return []


def _subtitle_candidates(path: Path, terms: list[str], *, limit: int, duration: float,
                         cuts: list[float] | None = None) -> list[dict[str, Any]]:
    cues = _parse_subtitles(path)
    if not cues or not terms:
        return []
    scored: list[tuple[float, int, list[str]]] = []
    for idx, cue in enumerate(cues):
        score, hits = _score_text(cue["text"], terms)
        if score > 0:
            scored.append((score, idx, hits))
    if not scored:
        return []
    scored.sort(key=lambda item: (-item[0], item[1]))
    cuts = cuts or []
    picked: list[dict[str, Any]] = []
    used_windows: list[tuple[float, float]] = []

    def snap(start: float, end: float) -> tuple[float, float]:
        if not cuts:
            return start, end
        before = [c for c in cuts if c <= start + 0.4]
        after = [c for c in cuts if c >= end - 0.4]
        if before and 0 <= start - before[-1] <= 3.0:
            start = before[-1]
        if after and 0 <= after[0] - end <= 3.0:
            end = after[0]
        return start, end

    for score, idx, hits in scored:
        if len(picked) >= limit:
            break
        cue = cues[idx]
        start = max(0.0, cue["start"] - 1.0)
        end = min(duration or (cue["end"] + 2.0), cue["end"] + 1.4)
        # Add adjacent cues when they are close, without exceeding a 20 s highlight.
        if idx > 0 and cue["start"] - cues[idx - 1]["end"] <= 1.2:
            candidate_start = max(0.0, cues[idx - 1]["start"] - 0.4)
            if cue["end"] - candidate_start <= 19.0:
                start = min(start, candidate_start)
        if idx + 1 < len(cues) and cues[idx + 1]["start"] - cue["end"] <= 1.2:
            candidate_end = cues[idx + 1]["end"] + 0.5
            if candidate_end - start <= 19.0:
                end = max(end, candidate_end)
        if end - start > 20.0:
            start = max(0.0, cue["start"] - 1.0)
            end = start + min(20.0, max(6.0, cue["end"] - cue["start"] + 2.5))
        if duration and end > duration:
            end = duration
        if end - start < 2.0:
            end = start + 2.0
        start, end = snap(start, end)
        if end - start < 1.5:
            end = start + min(4.0, 2.0)
        # Skip duplicates / heavily overlapping windows.
        if any(abs(start - a) < 1.5 and abs(end - b) < 1.5 for a, b in used_windows):
            continue
        if any(min(end, b) - max(start, a) > 0.7 * min(end - start, b - a) for a, b in used_windows):
            continue
        used_windows.append((start, end))
        snippet_parts = [cues[idx]["text"]]
        if idx + 1 < len(cues) and cues[idx + 1]["start"] - cues[idx]["end"] <= 1.2:
            snippet_parts.append(cues[idx + 1]["text"])
        snippet = clean_text(" / ".join(snippet_parts), 220)
        picked.append({
            "start": round(start, 3), "end": round(end, 3), "score": round(score, 3),
            "snippet": snippet, "hits": hits, "cue_index": idx,
            "cue_start": round(cue["start"], 3), "cue_end": round(cue["end"], 3),
            "title": f"{clean_text(cue['text'], 40)} · {_fmt_duration(cue['start'])}",
        })
    return picked


def _clip_folder(clip_id: str) -> Path:
    return asset_dir("clips") / clip_id


def _clip_id_for(*parts: Any) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def _existing_clip(clip_id: str) -> dict | None:
    folder = _clip_folder(clip_id)
    meta = read_json(folder / "meta.json")
    if meta and (folder / "clip.mp4").is_file():
        return meta
    return None


def _make_thumb(video: Path, thumb: Path, duration: float) -> bool:
    point = min(max(0.2, duration * 0.3), 2.0)
    proc = subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-ss", f"{point:.2f}", "-i", str(video),
        "-frames:v", "1", "-q:v", "3", "-vf", "scale=480:-2", str(thumb),
    ], capture_output=True, text=True, errors="replace")
    return proc.returncode == 0 and thumb.is_file() and thumb.stat().st_size > 500


def _finalize_clip(video_path: Path, clip_id: str, meta: dict) -> dict:
    folder = _clip_folder(clip_id)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "clip.mp4"
    if video_path.resolve() != target.resolve():
        if target.exists():
            target.unlink()
        video_path.replace(target)
    probe = _probe_media(target)
    thumb = folder / "thumb.jpg"
    has_thumb = _make_thumb(target, thumb, probe["duration_s"])
    full = {
        **meta, "clip_id": clip_id, "filename": f"{clean_text(meta.get('title') or clip_id, 40)}.mp4".replace("/", "_"),
        "duration": probe["duration_s"], "width": probe["width"], "height": probe["height"],
        "size_bytes": target.stat().st_size, "has_audio": probe["has_audio"],
        "preview_url": f"/api/crawler/clips/{clip_id}/file",
        "download_url": f"/api/crawler/clips/{clip_id}/file?download=1",
        "thumb_url": f"/api/crawler/clips/{clip_id}/thumb" if has_thumb else "",
        "clip_path": str(target),
    }
    atomic_write_json(folder / "meta.json", full)
    return _public_clip(full)


def _public_clip(meta: dict) -> dict:
    return {k: v for k, v in meta.items() if k not in {"clip_path"}}


def _cut_movie_clip(source: Path, start: float, end: float, *, clip_id: str, meta: dict) -> dict:
    existing = _existing_clip(clip_id)
    if existing:
        return _public_clip(existing)
    if end - start < 1.0:
        raise CrawlerError("片段时长过短", status_code=422)
    folder = _clip_folder(clip_id)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "clip.mp4"
    src_probe = _probe_media(source)
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, start):.3f}", "-t", f"{end - start:.3f}",
           "-i", str(source), "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p"]
    if src_probe["has_audio"]:
        cmd += ["-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    else:
        cmd += ["-an"]
    cmd += ["-movflags", "+faststart", str(target)]
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0 or not target.is_file() or target.stat().st_size < 1000:
        raise CrawlerError(f"ffmpeg 切片失败：{proc.stderr[-240:]}", status_code=502)
    return _finalize_clip(target, clip_id, meta)


def _download_bilibili_clip(card: dict, *, clip_id: str, meta: dict, hook=None) -> dict:
    existing = _existing_clip(clip_id)
    if existing:
        return _public_clip(existing)
    folder = _clip_folder(clip_id)
    tmp_dir = folder / "_download"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    url = card.get("url") or f"https://www.bilibili.com/video/{card['id']}"
    fmt = ("bv*[height<=480]+ba/b[height<=480]/"
           "bv*[width<=480]+ba/b[width<=480]/bv*+ba/b")
    downloaded = _ytdlp_download(url, tmp_dir, fmt=fmt, prefix="source", hook=hook,
                                 headers={"Referer": "https://www.bilibili.com/", "User-Agent": UA})
    mp4 = _to_mp4(downloaded, folder / "download.mp4")
    try:
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception:
        pass
    return _finalize_clip(mp4, clip_id, meta)


def _find_cached_local_movie(title: str) -> tuple[dict, Path] | None:
    """Find an already-downloaded full movie in _crawler/movies matching `title`."""
    core = _lean_title(title)
    if not core:
        return None
    root = asset_dir("movies")
    if not root.is_dir():
        return None
    best: tuple[float, dict, Path] | None = None
    for mf in root.glob("*/movie.json"):
        meta = read_json(mf) or {}
        mp = Path(meta.get("path") or "")
        if not mp.is_file() or mp.stat().st_size < 2_000_000:
            continue
        dur = float(meta.get("duration_s") or 0)
        if dur < 300:
            continue
        cand_title = _lean_title(str(meta.get("clip_title") or meta.get("title") or ""))
        if not cand_title:
            continue
        if cand_title == core or (len(core) >= 2 and (core in cand_title or cand_title in core)):
            score = float(meta.get("size_bytes") or mp.stat().st_size) + (1e12 if cand_title == core else 0.0)
            if best is None or score > best[0]:
                best = (score, meta, mp)
    return (best[1], best[2]) if best else None


def _vlm_movie_clip_candidates(
    local_path: Path,
    movie_title: str,
    prompt: str,
    terms: list[str],
    *,
    limit: int,
    duration: float,
    ctx,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Locate character/action scenes directly inside a downloaded full movie using
    fast timeline frame sampling + contact-sheet Qwen4-VLM vision recognition.

    Never discards the user's downloaded original movie just because soft SRT
    subtitles are absent; ensures balanced multi-character coverage.
    """
    import base64
    import concurrent.futures
    import io
    import tempfile
    from PIL import Image, ImageDraw
    from storyvision.core.director.reference import vlm_settings as _vlm_settings
    from storyvision.core.models import llm

    notes: list[str] = []
    if duration <= 20:
        return [], ["电影时长过短，无法按时间轴采样。"]

    start_pad = min(max(30.0, duration * 0.03), max(5.0, duration * 0.12))
    end_pad = min(max(60.0, duration * 0.06), max(10.0, duration * 0.15))
    usable_start = start_pad
    usable_end = max(usable_start + 30.0, duration - end_pad)
    span = usable_end - usable_start

    # Sample 36 frames across the full movie -> 6 compact 2x3 contact sheets.
    sample_count = min(42, max(18, int(limit) * 3))
    timestamps = [round(usable_start + span * (i + 0.5) / sample_count, 1) for i in range(sample_count)]
    ctx.progress(12, f"原片无外挂字幕，正在对《{movie_title}》全片抽帧定位角色（{sample_count} 处采样）…")

    tmp_dir = Path(tempfile.mkdtemp(prefix="sv_movie_vlm_"))
    frames: list[tuple[int, float, Path]] = []

    def _grab(idx_t: tuple[int, float]) -> tuple[int, float, Path] | None:
        idx, ts = idx_t
        out = tmp_dir / f"f_{idx:03d}.jpg"
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-v", "error", "-ss", f"{ts:.2f}", "-i", str(local_path),
             "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", "-y", str(out)],
            capture_output=True, timeout=25,
        )
        if proc.returncode == 0 and out.is_file() and out.stat().st_size > 1500:
            return (idx, ts, out)
        return None

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            for item in pool.map(_grab, enumerate(timestamps)):
                if item:
                    frames.append(item)
        frames.sort(key=lambda x: x[0])
        if not frames:
            return [], ["原片抽帧失败。"]

        target_terms = [t for t in terms if t][:6]
        vlm_cfg = _vlm_settings()
        scored: list[dict[str, Any]] = []

        if vlm_cfg:
            # Group into 6-panel 2x3 contact sheets for fast VLM inspection.
            sheet_size = 6
            sheets = [frames[i:i + sheet_size] for i in range(0, len(frames), sheet_size)]
            for s_idx, group in enumerate(sheets):
                ctx.progress(
                    18 + int((s_idx + 1) / max(1, len(sheets)) * 32),
                    f"视觉模型识别原片角色与台词（第 {s_idx + 1}/{len(sheets)} 组）…",
                )
                cols, rows = 3, 2
                pw, ph = 420, 250
                canvas = Image.new("RGB", (cols * pw, rows * ph), (16, 16, 20))
                draw = ImageDraw.Draw(canvas)
                panel_meta: list[dict[str, Any]] = []
                for p_i, (_, ts, fpath) in enumerate(group):
                    r, c = divmod(p_i, cols)
                    try:
                        im = Image.open(fpath).convert("RGB")
                        im.thumbnail((pw, ph))
                        ox = c * pw + (pw - im.width) // 2
                        oy = r * ph + (ph - im.height) // 2
                        canvas.paste(im, (ox, oy))
                    except Exception:
                        continue
                    tag = f"#{p_i + 1} {_fmt_duration(ts)}"
                    draw.rectangle([c * pw + 4, r * ph + 4, c * pw + 135, r * ph + 28], fill=(0, 0, 0))
                    draw.text((c * pw + 10, r * ph + 9), tag, fill=(255, 235, 120))
                    panel_meta.append({"panel": p_i + 1, "ts": ts, "ts_text": _fmt_duration(ts)})

                buf = io.BytesIO()
                canvas.save(buf, format="JPEG", quality=82)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")

                term_hint = "、".join(target_terms) if target_terms else prompt
                user_text = (
                    f"这是电影《{movie_title}》原片的 {len(panel_meta)} 张时间点截图拼接图（每格左上角标注了 #1..#{len(panel_meta)} 和时间码）。\n"
                    f"用户想寻找的角色/内容：{prompt}\n"
                    f"重点目标角色/关键词：[{term_hint}]\n"
                    "请结合你对这部电影人物外貌、服装、年龄与剧情的了解，以及画面底部的硬字幕（如有），逐格判断：\n"
                    "1) 该格主要出现哪些目标角色（必须尽量从目标关键词中选择；若不确定可写可见人物特征如“青年男/女学生/中年男子”）；\n"
                    "2) 画面内容与景别简述（10-25字中文）；\n"
                    "3) 若底部有可读硬字幕请摘抄；\n"
                    "4) 构图情绪质感评分 score（1-10，黑屏/片头字幕/纯过渡给1-2，人物清晰有情绪张力给7-10）。\n"
                    "只输出 JSON：{\"panels\":[{\"panel\":1,\"matched\":[\"角色名\"],\"desc\":\"...\",\"subtitle\":\"...\",\"score\":8}]}"
                )
                try:
                    raw = llm._chat(
                        [
                            {"role": "system", "content": "你是电影拉片与角色识别专家，擅长辨认华语与世界电影原片中的主要角色与情绪镜头。只返回合法 JSON。"},
                            {"role": "user", "content": [
                                {"type": "text", "text": user_text},
                                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                            ]},
                        ],
                        **vlm_cfg,
                        max_tokens=1100,
                        temperature=0.2,
                    )
                    parsed = llm._extract_json(raw)
                    rows_out = parsed.get("panels") if isinstance(parsed, dict) else parsed
                    if not isinstance(rows_out, list):
                        rows_out = []
                except Exception as exc:
                    notes.append(f"第 {s_idx + 1} 组视觉识别降级：{str(exc)[:80]}")
                    rows_out = []

                by_panel = {int(r.get("panel") or 0): r for r in rows_out if isinstance(r, dict)}
                for pm in panel_meta:
                    info = by_panel.get(pm["panel"]) or {}
                    matched = info.get("matched") or []
                    if isinstance(matched, str):
                        matched = [matched]
                    matched = [str(m).strip() for m in matched if str(m).strip()]
                    desc = clean_text(info.get("desc") or "", 80)
                    sub = clean_text(info.get("subtitle") or "", 80)
                    # Also match target terms mentioned in desc or subtitle.
                    hits = [t for t in target_terms if any(t in m for m in matched) or t in desc or t in sub]
                    try:
                        sc = float(info.get("score") or 5.0)
                    except Exception:
                        sc = 5.0
                    if hits:
                        sc += 4.0 * len(hits)
                    scored.append({
                        "ts": pm["ts"],
                        "ts_text": pm["ts_text"],
                        "hits": hits,
                        "matched": matched,
                        "desc": desc or f"{movie_title} 原片镜头（{pm['ts_text']}）",
                        "subtitle": sub,
                        "score": round(sc, 2),
                    })
        else:
            notes.append("未配置视觉模型，已按原片时间轴均匀抽取关键片段。")
            for _, ts, _ in frames:
                scored.append({
                    "ts": ts, "ts_text": _fmt_duration(ts), "hits": [], "matched": [],
                    "desc": f"{movie_title} 原片镜头（{_fmt_duration(ts)}）", "subtitle": "", "score": 5.0,
                })

        # Select balanced, non-overlapping clips across ALL requested characters.
        clip_len = 14.0 if duration > 1200 else 10.0
        min_gap = max(clip_len + 4.0, span / max(limit * 2.2, 8))
        chosen: list[dict[str, Any]] = []

        def _can_pick(ts: float) -> bool:
            return all(abs(ts - c["ts"]) >= min_gap for c in chosen)

        if target_terms:
            per_term_pool: dict[str, list[dict[str, Any]]] = {}
            for t in target_terms:
                per_term_pool[t] = sorted(
                    [row for row in scored if t in row["hits"]],
                    key=lambda r: r["score"],
                    reverse=True,
                )
            # Round-robin across requested characters so every character gets balanced clips.
            cursors = {t: 0 for t in target_terms}
            while len(chosen) < limit:
                picked_any = False
                for t in target_terms:
                    if len(chosen) >= limit:
                        break
                    pool_t = per_term_pool[t]
                    while cursors[t] < len(pool_t):
                        cand = pool_t[cursors[t]]
                        cursors[t] += 1
                        if _can_pick(cand["ts"]):
                            cand = {**cand, "primary_role": t}
                            chosen.append(cand)
                            picked_any = True
                            break
                if not picked_any:
                    break

        # Fill remaining slots with highest-scored non-overlapping movie shots.
        for cand in sorted(scored, key=lambda r: r["score"], reverse=True):
            if len(chosen) >= limit:
                break
            if cand["score"] < 3.0:
                continue
            if _can_pick(cand["ts"]):
                chosen.append(cand)

        # Sort chronologically for clean editorial viewing.
        chosen.sort(key=lambda r: r["ts"])
        candidates: list[dict[str, Any]] = []
        for idx, c in enumerate(chosen, 1):
            st = max(0.0, round(c["ts"] - clip_len * 0.35, 1))
            ed = min(duration, round(st + clip_len, 1))
            if ed - st < 4.0:
                continue
            role_label = c.get("primary_role") or ("/".join(c["hits"]) if c["hits"] else ("/".join(c["matched"][:2]) if c["matched"] else "原片"))
            snippet = c["desc"] + (f" · 字幕：「{c['subtitle']}」" if c["subtitle"] else "")
            candidates.append({
                "start": st,
                "end": ed,
                "title": f"{role_label} · {movie_title} 原片 #{idx}（{_fmt_duration(st)}）",
                "snippet": snippet,
                "hits": c["hits"] or c["matched"],
                "score": c["score"],
            })
        return candidates, notes
    finally:
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _resolve_movie_for_clips(movie_job_id: str, movie: dict | None, prompt: str) -> tuple[dict, Path | None]:
    if movie_job_id:
        meta = _movie_meta(movie_job_id)
        return meta, Path(meta["path"])
    if movie and isinstance(movie, dict):
        source = str(movie.get("source") or "").strip().lower()
        if source not in _SOURCE_LABELS:
            raise CrawlerError("电影来源无效，请重新搜索并选择电影", status_code=422)
        title = clean_text(movie.get("title"), 240)
        if not title:
            raise CrawlerError("缺少电影标题，请重新搜索并选择电影", status_code=422)
        # Auto-reuse an already-downloaded full local movie of the same title so users
        # never lose their downloaded original movie across page switches or re-searches.
        cached = _find_cached_local_movie(title)
        if cached:
            return cached
        return {
            "job_id": "", "movie_id": "", "title": title,
            "clip_title": clean_text(movie.get("clip_title") or title, 240),
            "source": source,
            "source_label": _SOURCE_LABELS[source], "source_url": str(movie.get("url") or ""),
            "id": str(movie.get("id") or ""), "duration_s": float(movie.get("duration") or 0),
            "cover": str(movie.get("cover") or ""), "uploader": clean_text(movie.get("uploader"), 120),
            "local": False,
        }, None
    raise CrawlerError("请先搜索并选择一部电影，再输入提示词查找角色片段", status_code=422)


def _run_clip_search(ctx, *, movie_job_id: str, movie: dict | None, prompt: str, limit: int) -> dict:
    meta, local_path = _resolve_movie_for_clips(movie_job_id, movie, prompt)
    title = str(meta.get("title") or "")
    search_title = str(meta.get("clip_title") or title)
    duration = float(meta.get("duration_s") or 0)
    chunks = _extract_prompt_chunks(prompt, search_title)
    title_tokens = _key_tokens(_core_query(search_title) or search_title)
    notes: list[str] = []
    clips: list[dict] = []

    # 1) Prefer subtitle matching when the full movie is local and has subtitles.
    sub_name = str(meta.get("subtitles") or "")
    sub_path = Path(meta.get("subtitle_path") or "") if meta.get("subtitle_path") else None
    if not (sub_path and sub_path.is_file()) and sub_name:
        candidate = _movie_meta(movie_job_id).get("path") if movie_job_id else ""
        if candidate:
            maybe = Path(candidate).parent / sub_name
            sub_path = maybe if maybe.is_file() else None
    if local_path and sub_path and sub_path.is_file():
        ctx.progress(8, "解析字幕并定位角色片段…")
        cuts = _scene_cuts(local_path, timeout=40.0)
        terms = chunks or title_tokens
        candidates = _subtitle_candidates(sub_path, terms, limit=limit, duration=duration, cuts=cuts)
        if not candidates and chunks and title_tokens and title_tokens != terms:
            # A character can share the movie title (e.g. 小丑); retry with title tokens.
            candidates = _subtitle_candidates(sub_path, title_tokens, limit=limit, duration=duration, cuts=cuts)
            terms = title_tokens
        if candidates:
            ctx.progress(22, f"字幕命中 {len(candidates)} 段，正在切片…")
            for i, cand in enumerate(candidates):
                clip_id = _clip_id_for("subtitle", movie_job_id or title, cand["start"], cand["end"], prompt)
                clip_meta = {
                    "title": cand["title"], "source": "subtitle", "source_label": "完整版字幕匹配",
                    "source_url": f"{meta.get('source_url') or ''}#t={cand['start']}", "movie_title": title,
                    "movie_job_id": movie_job_id, "movie_source": meta.get("source"),
                    "prompt": prompt, "keywords": terms, "snippet": cand["snippet"],
                    "hits": cand.get("hits") or [], "score": cand.get("score", 0),
                    "start": cand["start"], "end": cand["end"],
                    "start_text": _fmt_duration(cand["start"]), "end_text": _fmt_duration(cand["end"]),
                    "query": "", "match": "subtitle", "movie_duration": duration,
                }
                try:
                    clip = _cut_movie_clip(local_path, cand["start"], cand["end"], clip_id=clip_id, meta=clip_meta)
                    clips.append(clip)
                except CrawlerError as exc:
                    notes.append(f"切片失败：{exc}")
                ctx.progress(22 + int((i + 1) / max(1, len(candidates)) * 65), f"切片 {i + 1}/{len(candidates)}")
            if clips:
                ctx.progress(95, "字幕片段切片完成")
                return {
                    "movie": _public_movie_summary(meta), "prompt": prompt, "terms": terms or chunks,
                    "chunks": chunks, "strategy": "subtitle", "clips": clips, "notes": notes,
                }
        else:
            notes.append("字幕中未匹配到提示词关键词，改用平台片段检索。")
    elif local_path:
        # 1b) Full original movie is local but has no external SRT (e.g. hard-burned subs):
        # NEVER discard the original movie for Bilibili fan-edits — use VLM visual locator!
        eff_limit = max(limit, min(18, len(chunks) * 4)) if len(chunks) > 1 else limit
        vlm_cands, vlm_notes = _vlm_movie_clip_candidates(
            local_path, title, prompt, chunks or title_tokens,
            limit=eff_limit, duration=duration, ctx=ctx,
        )
        notes.extend(vlm_notes)
        if vlm_cands:
            ctx.progress(55, f"已在《{title}》原片中定位 {len(vlm_cands)} 段角色镜头，正在高清切片…")
            eff_job_id = str(meta.get("job_id") or movie_job_id or "")
            for i, cand in enumerate(vlm_cands):
                clip_id = _clip_id_for("movie_vlm", eff_job_id or title, cand["start"], cand["end"], prompt)
                clip_meta = {
                    "title": cand["title"], "source": "movie_vlm", "source_label": "电影原片·视觉定位",
                    "source_url": f"{meta.get('source_url') or ''}#t={cand['start']}", "movie_title": title,
                    "movie_job_id": eff_job_id, "movie_source": meta.get("source"),
                    "prompt": prompt, "keywords": chunks or title_tokens, "snippet": cand["snippet"],
                    "hits": cand.get("hits") or [], "score": cand.get("score", 0),
                    "start": cand["start"], "end": cand["end"],
                    "start_text": _fmt_duration(cand["start"]), "end_text": _fmt_duration(cand["end"]),
                    "query": "", "match": "movie_vlm", "movie_duration": duration,
                }
                try:
                    clip = _cut_movie_clip(local_path, cand["start"], cand["end"], clip_id=clip_id, meta=clip_meta)
                    clips.append(clip)
                except CrawlerError as exc:
                    notes.append(f"原片切片失败：{exc}")
                ctx.progress(55 + int((i + 1) / max(1, len(vlm_cands)) * 40), f"原片切片 {i + 1}/{len(vlm_cands)}")
            if clips:
                ctx.progress(96, f"已完成 {len(clips)} 段原片角色切片")
                return {
                    "movie": _public_movie_summary(meta), "prompt": prompt, "terms": chunks or title_tokens,
                    "chunks": chunks, "strategy": "movie_vlm", "clips": clips, "notes": notes,
                }
        notes.append("原片视觉定位未能切出有效片段，改用平台多角色均衡检索。")

    # 2) Platform clip search (Bilibili; cookies-enabled platforms could be added the same way).
    ctx.progress(35, "正在哔哩哔哩检索角色片段…")
    cards, errors = _bili_clip_candidates(search_title, search_title, chunks, limit)
    notes.extend(errors[:2])
    if not cards:
        notes.append("未找到匹配的角色/动作片段；可尝试更具体的角色名+动作词，或确认片名是否正确。")
    downloaded = 0
    for i, card in enumerate(cards[:limit]):
        clip_id = _clip_id_for("bilibili", card["id"], title, prompt)
        clip_meta = {
            "title": card["title"], "source": "bilibili", "source_label": "哔哩哔哩片段",
            "source_url": card["url"], "movie_title": title, "movie_job_id": movie_job_id,
            "movie_source": meta.get("source"), "prompt": prompt, "keywords": chunks,
            "snippet": clean_text(card.get("description") or card["title"], 220),
            "hits": card.get("prompt_hits") or [], "score": card.get("score", 0),
            "start": 0.0, "end": float(card.get("duration") or 0),
            "start_text": "0:00", "end_text": card.get("duration_text") or "",
            "query": card.get("query") or "", "match": "bilibili",
            "uploader": card.get("uploader") or "", "play": card.get("play") or 0,
            "movie_duration": duration,
        }

        def clip_hook(pct: int, done: int, total: int, speed: float, _i=i) -> None:
            base = 35 + int((_i + 0.05) / max(1, len(cards[:limit])) * 60)
            span = int(0.9 / max(1, len(cards[:limit])) * 60)
            ctx.progress(min(95, base + int(pct / 100 * span)),
                         f"下载片段 {_i + 1}/{min(len(cards), limit)}：{clean_text(card['title'], 28)}")

        try:
            clip = _download_bilibili_clip(card, clip_id=clip_id, meta=clip_meta, hook=clip_hook)
            clips.append(clip)
            downloaded += 1
        except CrawlerError as exc:
            notes.append(f"片段「{clean_text(card['title'], 30)}」下载失败：{exc}")
        ctx.progress(35 + int((i + 1) / max(1, min(len(cards), limit)) * 60), f"处理片段 {i + 1}/{min(len(cards), limit)}")
    strategy = "bilibili" if clips else "none"
    return {
        "movie": _public_movie_summary(meta), "prompt": prompt, "terms": chunks,
        "chunks": chunks, "strategy": strategy, "clips": clips, "notes": notes,
    }


def _public_movie_summary(meta: dict) -> dict:
    return {
        "job_id": meta.get("job_id") or "", "movie_id": meta.get("movie_id") or meta.get("job_id") or "",
        "title": meta.get("title") or "", "clip_title": meta.get("clip_title") or meta.get("title") or "",
        "source": meta.get("source") or "",
        "source_label": meta.get("source_label") or "", "source_url": meta.get("source_url") or "",
        "duration_s": meta.get("duration_s") or 0, "local": bool(meta.get("job_id")),
        "subtitles": bool(meta.get("subtitles")),
    }


def start_clip_search(*, movie_job_id: str = "", movie: dict | None = None,
                      prompt: str = "", limit: int = 9) -> str:
    prompt = (prompt or "").strip()
    if not prompt:
        raise CrawlerError("请输入要寻找的角色/动作提示词", status_code=422)
    limit = max(1, min(int(limit or 9), 24))
    # Validate synchronously so the UI gets an immediate 4xx instead of a failed job.
    if movie_job_id:
        _movie_meta(movie_job_id)
    elif movie:
        if str(movie.get("source") or "").lower() not in _SOURCE_LABELS:
            raise CrawlerError("电影来源无效，请重新搜索并选择电影", status_code=422)
        if not str(movie.get("title") or "").strip():
            raise CrawlerError("缺少电影标题", status_code=422)
    else:
        raise CrawlerError("请先搜索并选择一部电影，再输入提示词", status_code=422)
    return jobs.submit("clip_search", lambda ctx: _run_clip_search(
        ctx, movie_job_id=movie_job_id.strip(), movie=movie, prompt=prompt, limit=limit),
        meta={"prompt": prompt, "movie_job_id": movie_job_id})


def resolve_clip(clip_id: str) -> dict:
    clip_id = (clip_id or "").strip()
    if not _CLIP_ID.fullmatch(clip_id):
        raise CrawlerError("片段 ID 无效", status_code=422)
    meta = read_json(_clip_folder(clip_id) / "meta.json")
    path = Path(meta.get("clip_path") or "") if meta else None
    if not meta or not path or not path.is_file():
        raise CrawlerError("片段不存在或文件已丢失，请重新查找并下载", status_code=404)
    return {**meta, "path": str(path)}


def clip_file(clip_id: str) -> tuple[Path, dict]:
    meta = resolve_clip(clip_id)
    return Path(meta["path"]), meta


def clip_thumb(clip_id: str) -> tuple[Path, dict]:
    clip_id = (clip_id or "").strip()
    if not _CLIP_ID.fullmatch(clip_id):
        raise CrawlerError("片段 ID 无效", status_code=404)
    thumb = _clip_folder(clip_id) / "thumb.jpg"
    if not thumb.is_file():
        raise CrawlerError("片段缩略图不存在", status_code=404)
    return thumb, read_json(_clip_folder(clip_id) / "meta.json") or {}
