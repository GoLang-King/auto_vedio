"""Novel search / chapter download backed by go-novel-dl.

``go-novel-dl`` (guohuiyuan/go-novel-dl) aggregates Qidian, QQ阅读, 番茄小说,
笔趣阁 and many other Chinese novel sites.  This adapter only adds a thin,
typed JSON facade around its local Web API and a parallel chapter downloader so
the browser can fetch one chapter or a whole book as a single TXT file.
"""
from __future__ import annotations

import re
import os
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

from .base import CrawlerError, asset_dir, atomic_write_json, clean_text, crawler_root, local_session, read_json
from .runtime import jobs
from .tools import ensure_tool, local_get, tool_base

_SITE_KEY = re.compile(r"^[a-z0-9_]{1,40}$")
_BOOK_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")
_CHAPTER_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
_meta_cache: dict[str, Any] = {"at": 0.0, "data": None}
_detail_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_search_cache: dict[tuple[str, int], tuple[float, dict]] = {}
_variant_cache: dict[tuple[str, str], list[dict]] = {}
_cache_lock = threading.RLock()
_STORY_FILL_LIMIT = max(24000, int(os.environ.get("STORYVISION_MAX_STORY_CHARS", "500000") or 500000))

# Aggregator sources generally expose full chapter text without preview cuts;
# official sites (qidian/qqreader/fanqienovel) frequently return only the free
# preview through public endpoints.  We still keep them as selectable variants,
# but list full-text sources first by default.
_FULL_SOURCE_ORDER = (
    "shuhaige", "ixdzs8", "biquge345", "biquge5", "buguxs", "fsshu", "yibige",
    "tianyabooks", "ltxswu", "alicesw", "linovelib", "ciweimao", "ciyuanji",
    "faloo", "sfacg", "qidian", "qqreader", "fanqienovel",
)
_OFFICIAL_PREVIEW_SITES = {"qidian", "qqreader", "fanqienovel"}
_RELIABLE_SITES = ["shuhaige", "qidian", "qqreader", "fanqienovel", "ixdzs8", "biquge345"]
_UNHEALTHY_DEFAULT_SITES = {"alicesw", "novalpie", "novelpia"}
_runtime_skip_sites: dict[str, float] = {}
_TERMINAL_CHARS = "。！？!?…“”’」』）)】》.~—"


def _validate_ref(site: str, book_id: str) -> tuple[str, str]:
    site = (site or "").strip()
    book_id = (book_id or "").strip()
    if not _SITE_KEY.fullmatch(site):
        raise CrawlerError("小说来源标识无效", status_code=422)
    if not _BOOK_ID.fullmatch(book_id):
        raise CrawlerError("小说 ID 无效", status_code=422)
    return site, book_id


def _meta_payload(*, refresh: bool = False) -> dict:
    now = time.time()
    with _cache_lock:
        if not refresh and _meta_cache.get("payload") and now - _meta_cache["at"] < 300:
            return _meta_cache["payload"]
    try:
        response = local_get("novel", "/api/meta", timeout=20)
        payload = response.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    with _cache_lock:
        _meta_cache.update(at=time.time(), payload=payload)
        _meta_cache["data"] = None
    return payload


def _sources_map() -> dict[str, dict]:
    now = time.time()
    with _cache_lock:
        if _meta_cache["data"] and now - _meta_cache["at"] < 300:
            return _meta_cache["data"]
    payload = _meta_payload(refresh=True)
    mapping: dict[str, dict] = {}
    for row in payload.get("all_sources") or []:
        if isinstance(row, dict) and row.get("key"):
            mapping[row["key"]] = row
        elif isinstance(row, str):
            mapping[row] = {"key": row, "display_name": row}
    with _cache_lock:
        _meta_cache.update(at=time.time(), data=mapping)
    return mapping


def _default_site_keys() -> list[str]:
    payload = _meta_payload()
    keys: list[str] = []
    for row in payload.get("default_sources") or []:
        if isinstance(row, dict) and row.get("key"):
            keys.append(str(row["key"]))
        elif isinstance(row, str):
            keys.append(row)
    if not keys:
        keys = [key for key, row in _sources_map().items() if row.get("default_available", True)]
    return list(dict.fromkeys(keys))


def _quarantined_sites() -> set[str]:
    try:
        from . import guard

        return set(guard.quarantined_sites())
    except Exception:
        return set()


def reset_caches() -> None:
    """Clear metadata/detail caches after a crawler policy remediation."""
    with _cache_lock:
        _meta_cache.update(at=0.0, data=None, payload={})
        _detail_cache.clear()


def _source_label(site: str, mapping: dict[str, dict] | None = None) -> str:
    mapping = mapping if mapping is not None else _sources_map()
    row = mapping.get(site) or {}
    return str(row.get("display_name") or row.get("name") or site)


def _post_json(path: str, payload: dict, *, timeout: float = 70.0, attempts: int = 2) -> dict:
    url = tool_base("novel") + path
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            ensure_tool("novel")
            response = local_session().post(url, json=payload, timeout=timeout)
        except CrawlerError as exc:
            last_error = exc
            time.sleep(0.4 * (attempt + 1))
            continue
        except requests.RequestException as exc:
            last_error = CrawlerError(f"go-novel-dl 请求失败：{exc}", status_code=503)
            time.sleep(0.4 * (attempt + 1))
            continue
        if response.status_code >= 400:
            detail = response.text[:300].strip()
            try:
                detail = response.json().get("error") or detail
            except Exception:
                pass
            last_error = CrawlerError(f"go-novel-dl 返回 {response.status_code}：{detail}", status_code=502)
            if response.status_code in {500, 502, 503, 504}:
                time.sleep(0.4 * (attempt + 1))
                continue
            break
        try:
            payload_out = response.json()
        except ValueError as exc:
            last_error = CrawlerError("go-novel-dl 返回了非 JSON 响应", status_code=502)
            time.sleep(0.3 * (attempt + 1))
            continue
        if isinstance(payload_out, dict):
            return payload_out
        last_error = CrawlerError("go-novel-dl 响应格式异常", status_code=502)
    raise last_error or CrawlerError("go-novel-dl 请求失败", status_code=503)


def _variant_rank(variant: dict) -> tuple[int, int, str]:
    site = str(variant.get("site") or "")
    order = _FULL_SOURCE_ORDER.index(site) if site in _FULL_SOURCE_ORDER else 50
    # Prefer complete-text aggregators; official preview endpoints remain
    # available as manual choices but are not the default download source.
    return (1 if site in _OFFICIAL_PREVIEW_SITES else 0, order, site)


def _normalize_warnings(raw: Any) -> list[str]:
    out: list[str] = []
    for item in raw or []:
        raw_msg = ""
        if isinstance(item, dict):
            site = str(item.get("site") or item.get("site_key") or "").strip()
            msg = str(item.get("error") or item.get("message") or item).strip()
            raw_msg = msg.lower()
            text = f"{site}：{msg}" if site and site not in msg else msg
        else:
            text = str(item).strip()
            raw_msg = text.lower()
        # The upstream helper sometimes embeds a full Cloudflare HTML body.
        # Collapse it into an actionable one-line warning for the workbench.
        if ("attention required" in raw_msg or "cloudflare" in raw_msg or "<!doctype" in raw_msg
                or "<html" in raw_msg):
            code = "403" if "403" in raw_msg else ("429" if "429" in raw_msg else "反爬")
            if isinstance(item, dict):
                site = str(item.get("site") or item.get("site_key") or "").strip()
                text = f"{site}：HTTP {code} 被站点反爬拦截，已自动切换其他书源" if site else f"HTTP {code} 被站点反爬拦截"
            else:
                text = f"HTTP {code} 被站点反爬拦截"
            out.append(text)
            continue
        # Upstream HTML error pages are noise in a one-line warning.
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > 160:
            hint = ""
            for keyword in ("403", "412", "429", "timeout", "deadline exceeded", "EOF", "TLS"):
                if keyword.lower() in text.lower():
                    hint = f" [{keyword}]"
                    break
            text = text[:140].rstrip() + hint + "…"
        if text and text not in out:
            out.append(text[:220])
    return out


def _record_unhealthy_from_warnings(raw: Any) -> None:
    now = time.time()
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        site = str(item.get("site") or item.get("site_key") or "").strip().lower()
        msg = str(item.get("error") or item.get("message") or "").lower()
        if site and any(k in msg for k in ("404", "403", "cloudflare", "attention required", "no such host", "connection refused")):
            _runtime_skip_sites[site] = now + 1800


def _search_sites() -> list[str]:
    now = time.time()
    runtime_blocked = {s for s, exp in list(_runtime_skip_sites.items()) if exp > now}
    blocked = _quarantined_sites() | _UNHEALTHY_DEFAULT_SITES | runtime_blocked
    defaults = [site for site in _default_site_keys() if site not in blocked]
    reliable = [site for site in _RELIABLE_SITES if site not in blocked]
    sites = defaults or reliable
    if not sites:
        sites = list(_RELIABLE_SITES)
    return sites[:24]


def search_novels(query: str, *, limit: int = 10) -> dict[str, Any]:
    query = (query or "").strip()
    if not query:
        raise CrawlerError("请输入小说书名或作者", status_code=422)
    limit = max(1, min(int(limit or 10), 30))
    cache_key = (query.lower(), limit)
    now = time.time()
    with _cache_lock:
        cached = _search_cache.get(cache_key)
        if cached and now - cached[0] < 600:
            return {**cached[1], "cache_used": True}

    sites = _search_sites()
    fallback_sites = [site for site in _RELIABLE_SITES if site in sites or not sites][:6]
    attempts: list[list[str] | None] = []
    if sites:
        attempts.append(sites)
    if fallback_sites and fallback_sites != sites:
        attempts.append(fallback_sites)
    attempts.append(None)  # let go-novel-dl choose its default sources

    mapping = _sources_map()
    ack: dict = {}
    all_warnings: list[str] = []
    last_error: Exception | None = None
    for index, site_subset in enumerate(attempts):
        payload: dict[str, Any] = {
            "keyword": query, "limit": limit, "page": 1, "page_size": limit,
            "site_limit": max(12, limit),
        }
        if site_subset:
            payload["sites"] = site_subset
        else:
            payload["scope"] = "default"
        try:
            response = _post_json("/api/search", payload, timeout=45)
        except CrawlerError as exc:
            last_error = exc
            if index == len(attempts) - 1:
                break
            continue
        _record_unhealthy_from_warnings(response.get("warnings"))
        warnings = _normalize_warnings(response.get("warnings"))
        for warning in warnings:
            if warning not in all_warnings:
                all_warnings.append(warning)
        if response.get("results"):
            ack = response
            break
        ack = ack or response
        if index == len(attempts) - 1:
            break
    if not ack.get("results"):
        stale = None
        with _cache_lock:
            for (cached_query, cached_limit), (at, data) in _search_cache.items():
                if cached_query == cache_key[0] and cached_limit == cache_key[1]:
                    stale = data
                    break
        if stale and not last_error:
            return {**stale, "cache_used": True,
                    "warnings": [*all_warnings, "在线搜索无结果，已返回最近一次缓存结果"]}
        if last_error and stale:
            return {**stale, "cache_used": True,
                    "warnings": [*all_warnings, f"在线搜索暂时不可用，已返回最近一次缓存结果：{str(last_error)[:120]}"]}
        if last_error:
            raise CrawlerError(
                f"小说搜索暂时不可用（已自动重试并切换书源）：{str(last_error)[:220]}。"
                "可直接重试，启动后的反爬巡检会自动修复失效书源。",
                status_code=503,
            )
    rows: list[dict[str, Any]] = []
    for item in ack.get("results") or []:
        if not isinstance(item, dict):
            continue
        primary = item.get("primary") or {}
        if not primary.get("site") or not primary.get("book_id"):
            continue
        variants: list[dict] = []
        for alt in [primary, *(item.get("variants") or [])]:
            if not isinstance(alt, dict):
                continue
            site = str(alt.get("site") or "")
            book_id = str(alt.get("book_id") or "")
            if not site or not book_id:
                continue
            row = {"site": site, "book_id": book_id, "source_label": _source_label(site, mapping),
                   "url": str(alt.get("url") or "")}
            if row not in variants:
                variants.append(row)
        variants.sort(key=_variant_rank)
        for variant in variants:
            _variant_cache[(variant["site"], variant["book_id"])] = variants[:12]
        if not variants:
            continue
        chosen = variants[0]
        rows.append({
            "key": item.get("key") or f"{item.get('title')}|{item.get('author')}",
            "title": clean_text(item.get("title"), 200),
            "author": clean_text(item.get("author"), 120),
            "description": clean_text(item.get("description"), 400),
            "cover": str(item.get("cover_url") or ""),
            "latest_chapter": clean_text(item.get("latest_chapter"), 120),
            "site": chosen["site"],
            "book_id": chosen["book_id"],
            "source_label": chosen["source_label"],
            "url": chosen["url"],
            "recommended_variant": 0,
            "variants": variants[:12],
            "source_count": len(variants),
        })
        if len(rows) >= limit:
            break
    # 已成功从健康书源拿到可用作品时，不再把个别失效备用源的 404/403 噪音抛给用户；留作 skipped_sources 供巡检记录。
    user_warnings = [] if rows else all_warnings[:4]
    result = {
        "query": query, "results": rows,
        "sources": [str(s) for s in (ack.get("sites") or [])],
        "warnings": user_warnings,
        "skipped_sources": all_warnings[:6],
        "cache_used": False,
        "attempts": len(attempts),
    }
    if rows:
        with _cache_lock:
            _search_cache[cache_key] = (time.time(), result)
    return result


def _fetch_detail_pages(site: str, book_id: str) -> dict:
    """Fetch every directory page for one source without silent truncation."""
    chapters: list[dict] = []
    book: dict = {}
    page = 1
    total = 0
    first = True
    while page <= 80:
        response = local_get("novel", "/api/books/detail", timeout=35, params={
            "site": site, "book_id": book_id, "chapter_page": page, "chapter_page_size": 200,
        })
        try:
            payload = response.json()
        except ValueError as exc:
            raise CrawlerError("小说详情响应不是 JSON", status_code=502) from exc
        if not isinstance(payload, dict):
            raise CrawlerError("小说详情响应格式异常", status_code=502)
        if first:
            book = payload.get("book") or {}
            first = False
        page_rows = (payload.get("book") or {}).get("chapters") or []
        page_meta = payload.get("chapter_page") or {}
        chapters.extend([c for c in page_rows if isinstance(c, dict)])
        total = int(page_meta.get("total") or len(chapters))
        if not page_meta.get("has_next") or not page_rows:
            break
        if len(chapters) >= total > 0 and not page_meta.get("has_next"):
            break
        page += 1
    if not book:
        raise CrawlerError("未获取到小说详情", status_code=502)
    seen: set[str] = set()
    unique = []
    for chapter in chapters:
        cid = str(chapter.get("id") or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        unique.append(chapter)
    return {
        "book": book, "chapters": unique,
        "chapter_page": {"total": total, "loaded": len(unique), "truncated": bool(total and len(unique) < total)},
    }


def _variants_for(site: str, book_id: str) -> list[dict]:
    with _cache_lock:
        row = _variant_cache.get((site, book_id))
        if row:
            return [dict(v) for v in row]
    return [{"site": site, "book_id": book_id, "source_label": _source_label(site), "url": ""}]


def _alternative_details(site: str, book_id: str, limit: int = 3) -> list[dict]:
    """Try other same-title sources (used when detail/content retrieval fails)."""
    alts = [v for v in _variants_for(site, book_id) if (v.get("site"), v.get("book_id")) != (site, book_id)]
    alts.sort(key=_variant_rank)
    out: list[dict] = []
    for alt in alts[:limit]:
        try:
            raw = _fetch_detail_pages(alt["site"], alt["book_id"])
        except Exception:
            continue
        if raw.get("chapters"):
            out.append({"variant": alt, **raw})
    return out


def _detail_raw(site: str, book_id: str) -> dict:
    key = (site, book_id)
    now = time.time()
    with _cache_lock:
        hit = _detail_cache.get(key)
        if hit and now - hit[0] < 120:
            data = dict(hit[1])
            data["variants"] = _variants_for(site, book_id)
            return data
    errors: list[str] = []
    effective_site, effective_book_id = site, book_id
    switched_from: dict | None = None
    try:
        data = _fetch_detail_pages(site, book_id)
        if not data["chapters"]:
            raise CrawlerError("该来源没有返回章节目录")
    except Exception as exc:  # noqa: BLE001 - fall back to another book source
        errors.append(f"{site}：{str(exc)[:140]}")
        data = {}
        for alt in _alternative_details(site, book_id, limit=3):
            data = alt
            effective_site = alt["variant"]["site"]
            effective_book_id = alt["variant"]["book_id"]
            switched_from = {"site": site, "book_id": book_id}
            break
        if not data:
            tail = "；".join(errors[:2])
            raise CrawlerError(
                f"无法获取小说目录（已自动尝试其他同名书源）：{tail}。请换一个书源或稍后重试。",
                status_code=502,
            )
    data["effective_site"] = effective_site
    data["effective_book_id"] = effective_book_id
    data["switched_from"] = switched_from
    data["variants"] = _variants_for(effective_site, effective_book_id)
    with _cache_lock:
        _detail_cache[key] = (now, data)
    return data


def novel_detail(site: str, book_id: str) -> dict[str, Any]:
    site, book_id = _validate_ref(site, book_id)
    raw = _detail_raw(site, book_id)
    effective_site = raw.get("effective_site") or site
    effective_book_id = raw.get("effective_book_id") or book_id
    mapping = _sources_map()
    book = raw["book"]
    chapters = []
    for idx, chapter in enumerate(raw["chapters"], 1):
        chapters.append({
            "id": str(chapter.get("id") or ""),
            "title": clean_text(chapter.get("title"), 240) or f"第 {idx} 章",
            "url": str(chapter.get("url") or ""),
            "locked": bool(chapter.get("locked")),
            "volume": clean_text(chapter.get("volume"), 120),
            "order": int(chapter.get("order") or idx),
        })
    return {
        "site": effective_site,
        "source_label": _source_label(effective_site, mapping),
        "book_id": effective_book_id,
        "title": clean_text(book.get("title"), 200) or book_id,
        "author": clean_text(book.get("author"), 120),
        "description": clean_text(book.get("description"), 800),
        "cover": str(book.get("cover_url") or ""),
        "source_url": str(book.get("source_url") or ""),
        "chapters": chapters,
        "total": len(chapters),
        "page": raw["chapter_page"],
        "switched_from": raw.get("switched_from"),
        "variants": raw.get("variants") or _variants_for(effective_site, effective_book_id),
        "warnings": (
            [f"当前书源目录不完整（{raw['chapter_page'].get('loaded')}/{raw['chapter_page'].get('total')} 章），建议切换其他书源"]
            if raw["chapter_page"].get("truncated") else []
        ),
    }


_thread_local = threading.local()


def _thread_session() -> requests.Session:
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = local_session()
        _thread_local.session = session
    return session


def _fetch_chapter(site: str, book_id: str, chapter: dict) -> tuple[str, dict]:
    cid = str(chapter.get("id") or "")
    if not _CHAPTER_ID.fullmatch(cid):
        raise CrawlerError("章节 ID 无效", status_code=422)
    base = tool_base("novel")
    params = {
        "site": site, "book_id": book_id, "chapter_id": cid,
        "title": chapter.get("title") or "", "url": chapter.get("url") or "",
    }
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            response = _thread_session().get(base + "/api/chapter-content", params=params, timeout=45)
            if response.status_code == 200:
                payload = response.json()
                body = payload.get("chapter") or {}
                content = body.get("content") or ""
                if not str(content).strip():
                    raise CrawlerError("章节正文为空")
                return cid, {"id": cid, "title": chapter.get("title") or cid,
                             "content": str(content), "url": body.get("url") or chapter.get("url") or ""}
            detail = response.text[:200]
            try:
                detail = response.json().get("error") or detail
            except Exception:
                pass
            last_error = CrawlerError(f"HTTP {response.status_code}: {detail}")
        except (requests.RequestException, ValueError, CrawlerError) as exc:
            last_error = exc
        time.sleep(0.6 * (attempt + 1))
    raise CrawlerError(str(last_error or "章节获取失败"))


def _content_incomplete(content: str) -> bool:
    """Heuristic for source-side preview cuts.

    Public qidian/qqreader pages often stop mid-sentence (e.g. "...沾满了血污")
    instead of failing with an HTTP error.  A chapter that ends without terminal
    punctuation, or with a bare short line such as "丁前溪", is treated as a
    truncated preview so the downloader can substitute a complete source.
    """
    text = (content or "").strip()
    if len(text) < 120:
        return True
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return True
    last = lines[-1]
    terminal = _TERMINAL_CHARS + "\"'”’」』）)】》"
    if last[-1] not in terminal:
        return True
    if len(last) <= 18 and not re.search(r"[。！？!?…”」』）)】》.]", last):
        return True
    return False


def _norm_chapter_title(title: str) -> str:
    value = (title or "").strip()
    value = re.sub(r"第\s*[0-9零一二三四五六七八九十百千万两〇]+\s*[章节卷回部集篇]", "", value)
    value = re.sub(r"[（(]\s*\d+\s*[)）]", "", value)
    value = re.sub(r"[^\w\u3400-\u9fff]+", "", value).lower()
    return value


def _matching_chapter(detail: dict, title: str) -> dict | None:
    target = _norm_chapter_title(title)
    if not target:
        return None
    best = None
    for chapter in detail.get("chapters") or []:
        if chapter.get("locked"):
            continue
        key = _norm_chapter_title(chapter.get("title") or "")
        if not key:
            continue
        if key == target:
            return chapter
        if len(target) >= 2 and len(key) >= 2 and (target in key or key in target):
            if best is None or abs(len(key) - len(target)) < abs(len(_norm_chapter_title(best.get("title") or "")) - len(target)):
                best = chapter
    return best


def _download_set(ctx, site: str, book_id: str, selected: list[dict], *,
                  progress_base: int = 4, progress_span: int = 88,
                  label: str = "") -> tuple[list[dict | None], list[dict]]:
    total = len(selected)
    results: list[dict | None] = [None] * total
    errors: list[dict] = []
    done = 0
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="novel-ch") as pool:
        future_map = {pool.submit(_fetch_chapter, site, book_id, chapter): i for i, chapter in enumerate(selected)}
        for future in as_completed(future_map):
            index = future_map[future]
            chapter = selected[index]
            try:
                _, body = future.result()
                body["source_site"] = site
                results[index] = body
            except Exception as exc:  # noqa: BLE001
                errors.append({"id": chapter.get("id"), "title": chapter.get("title"), "error": str(exc)[:200]})
            done += 1
            prefix = f"{label}：" if label else ""
            ctx.progress(progress_base + int(done / max(1, total) * progress_span), f"{prefix}正在下载章节 {done}/{total}")
    return results, errors


def _selected_chapters(detail: dict, *, all_chapters: bool, chapter_ids: list[str]) -> tuple[list[dict], int]:
    chapters_by_id = {c["id"]: c for c in detail["chapters"]}
    if all_chapters:
        selected = [c for c in detail["chapters"] if not c.get("locked")]
        return selected, len(detail["chapters"]) - len(selected)
    ids = [str(cid).strip() for cid in chapter_ids if str(cid).strip()]
    if not ids:
        raise CrawlerError("请选择至少一个章节", status_code=422)
    missing = [cid for cid in ids if cid not in chapters_by_id]
    if missing:
        raise CrawlerError(f"有 {len(missing)} 个章节不在目录中，请刷新目录后重试", status_code=422)
    locked = [cid for cid in ids if chapters_by_id[cid].get("locked")]
    if locked:
        raise CrawlerError(f"所选章节中有 {len(locked)} 章为付费/受限章节，无法抓取正文", status_code=422)
    return [chapters_by_id[cid] for cid in ids], 0


def _run_novel_download(ctx, *, site: str, book_id: str, all_chapters: bool, chapter_ids: list[str]) -> dict:
    requested_site, requested_book_id = _validate_ref(site, book_id)
    detail = novel_detail(requested_site, requested_book_id)
    eff_site = str(detail.get("site") or requested_site)
    eff_book = str(detail.get("book_id") or requested_book_id)
    selected, skipped_locked = _selected_chapters(
        detail, all_chapters=all_chapters, chapter_ids=chapter_ids
    )
    if not selected:
        raise CrawlerError("没有可下载的章节（可能全部为受限章节）", status_code=422)
    warnings: list[str] = []
    if detail.get("switched_from"):
        warnings.append(f"原书源目录获取失败，已自动切换到 {detail['source_label']} 完整目录")

    # All-chapters downloads: sample the first chapter before spending time on
    # the whole book.  Official preview endpoints fail mid-sentence; switch to a
    # complete-text source instead of downloading hundreds of truncated chapters.
    prefetched: dict | None = None
    if all_chapters and len(detail.get("variants") or []) > 1:
        probe = selected[0]
        try:
            _, body = _fetch_chapter(eff_site, eff_book, probe)
            if _content_incomplete(str(body.get("content") or "")):
                alt_details = _alternative_details(eff_site, eff_book, limit=2)
                if alt_details:
                    alt_detail = novel_detail(alt_details[0]["variant"]["site"], alt_details[0]["variant"]["book_id"])
                    alt_selected, alt_locked = _selected_chapters(alt_detail, all_chapters=True, chapter_ids=[])
                    if alt_selected:
                        warnings.append(
                            f"{detail['source_label']} 正文疑似仅返回试读片段，已自动切换到 "
                            f"{alt_detail['source_label']}（{len(alt_selected)} 章）下载完整正文"
                        )
                        detail = alt_detail
                        eff_site = str(detail["site"])
                        eff_book = str(detail["book_id"])
                        selected, skipped_locked = alt_selected, alt_locked
            else:
                prefetched = body
        except Exception:
            pass

    total = len(selected)
    ctx.progress(4, f"准备下载 {total} 章")
    results, errors = _download_set(ctx, eff_site, eff_book, selected, progress_base=4, progress_span=88)
    # Reuse the prefetched first chapter when we stayed on the same source.
    if prefetched is not None and results and results[0] is None:
        results[0] = prefetched
    ok_rows = [row for row in results if row]
    if not ok_rows:
        raise CrawlerError("章节下载全部失败：" + "；".join(e["error"] for e in errors[:3]), status_code=502)

    # Repair source-side truncation per chapter by matching the same chapter on
    # other same-title sources.  This also covers manually selected chapters.
    incomplete = [row for row in ok_rows if _content_incomplete(str(row.get("content") or ""))]
    repaired = 0
    still_incomplete: list[str] = []
    if incomplete:
        ctx.progress(93, f"检测到 {len(incomplete)} 章疑似截断，正在从其他同名书源补全…")
        alt_details = _alternative_details(eff_site, eff_book, limit=2)
        for row in incomplete:
            replacement: dict | None = None
            for alt in alt_details:
                match = _matching_chapter(alt, row.get("title") or "")
                if not match:
                    continue
                try:
                    _, body = _fetch_chapter(alt["variant"]["site"], alt["variant"]["book_id"], match)
                except Exception:
                    continue
                old_content = str(row.get("content") or "").strip()
                new_content = str(body.get("content") or "").strip()
                if len(new_content) > len(old_content) and (
                    not _content_incomplete(new_content) or len(new_content) >= int(len(old_content) * 1.25)
                ):
                    replacement = body
                    replacement["source_site"] = alt["variant"]["site"]
                    break
            if replacement is not None:
                row.update(replacement)
                repaired += 1
            else:
                still_incomplete.append(str(row.get("title") or row.get("id") or ""))
    if incomplete:
        if repaired:
            warnings.append(f"已自动从其他同名书源补全 {repaired}/{len(incomplete)} 章被截断的正文")
        if still_incomplete:
            warnings.append(
                "以下章节仍疑似不完整（来源自身截断，建议更换书源后重试）：" + "、".join(still_incomplete[:6])
                + (" …" if len(still_incomplete) > 6 else "")
            )

    header = [
        f"《{detail['title']}》",
        f"作者：{detail['author'] or '未知'}",
        f"来源：{detail['source_label']}  {detail['source_url'] or ''}".rstrip(),
        f"下载章节：{len(ok_rows)}/{total}" + (f"（跳过受限 {skipped_locked} 章）" if skipped_locked else ""),
    ]
    if warnings:
        header.append("提示：" + "；".join(warnings))
    header.append("")
    blocks = ["\n".join(header)]
    for row in ok_rows:
        blocks.append(f"{row['title']}\n{'=' * 36}\n{row['content'].strip()}\n")
    text = "\n\n".join(blocks)
    job_dir = asset_dir("novels") / ctx.job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    txt_path = job_dir / "book.txt"
    txt_path.write_text(text, "utf-8")
    filename = f"{detail['title']}-{len(ok_rows)}章.txt"
    meta = {
        "job_id": ctx.job_id, "title": detail["title"], "author": detail["author"],
        "site": eff_site, "site_label": detail["source_label"], "book_id": eff_book,
        "requested_site": requested_site, "requested_book_id": requested_book_id,
        "source_url": detail["source_url"], "chapters_ok": len(ok_rows), "chapters_total": total,
        "chapters_failed": len(errors), "skipped_locked": skipped_locked,
        "incomplete_chapters": len(still_incomplete), "repaired_chapters": repaired,
        "chars": len(text), "filename": filename, "errors": errors[:30], "warnings": warnings,
        "downloaded_at": time.time(), "chapter_titles": [r["title"] for r in ok_rows],
        "download_url": f"/api/crawler/novels/file/{ctx.job_id}",
    }
    atomic_write_json(job_dir / "meta.json", meta)
    return {
        **meta,
        "fill_text": text[:_STORY_FILL_LIMIT],
        "text": text if len(text) <= _STORY_FILL_LIMIT else "",
        "story_limit": _STORY_FILL_LIMIT,
        "truncated": len(text) > _STORY_FILL_LIMIT,
    }


def start_novel_download(*, site: str, book_id: str, chapter_ids: list[str] | None = None,
                         all_chapters: bool = False) -> str:
    site, book_id = _validate_ref(site, book_id)
    ids = chapter_ids or []
    if not all_chapters and not ids:
        raise CrawlerError("请选择要下载的章节，或选择下载全部", status_code=422)
    if len(ids) > 5000:
        raise CrawlerError("一次最多选择 5000 章", status_code=422)
    return jobs.submit("novel_download", lambda ctx: _run_novel_download(
        ctx, site=site, book_id=book_id, all_chapters=bool(all_chapters), chapter_ids=ids),
        meta={"site": site, "book_id": book_id, "all": bool(all_chapters), "count": len(ids)})


def novel_file(job_id: str) -> tuple[Path, str]:
    if not re.fullmatch(r"c[a-f0-9]{14}", job_id or ""):
        raise CrawlerError("下载任务 ID 无效", status_code=404)
    job_dir = asset_dir("novels") / job_id
    meta = read_json(job_dir / "meta.json")
    path = job_dir / "book.txt"
    if not meta or not path.is_file():
        raise CrawlerError("小说文件不存在", status_code=404)
    return path, meta.get("filename") or "novel.txt"
