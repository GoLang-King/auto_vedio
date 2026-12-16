"""Novel search / chapter download backed by go-novel-dl.

``go-novel-dl`` (guohuiyuan/go-novel-dl) aggregates Qidian, QQ阅读, 番茄小说,
笔趣阁 and many other Chinese novel sites.  This adapter only adds a thin,
typed JSON facade around its local Web API and a parallel chapter downloader so
the browser can fetch one chapter or a whole book as a single TXT file.
"""
from __future__ import annotations

import re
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
_cache_lock = threading.RLock()


def _validate_ref(site: str, book_id: str) -> tuple[str, str]:
    site = (site or "").strip()
    book_id = (book_id or "").strip()
    if not _SITE_KEY.fullmatch(site):
        raise CrawlerError("小说来源标识无效", status_code=422)
    if not _BOOK_ID.fullmatch(book_id):
        raise CrawlerError("小说 ID 无效", status_code=422)
    return site, book_id


def _sources_map() -> dict[str, dict]:
    now = time.time()
    with _cache_lock:
        if _meta_cache["data"] and now - _meta_cache["at"] < 300:
            return _meta_cache["data"]
    try:
        response = local_get("novel", "/api/meta", timeout=20)
        payload = response.json()
    except Exception:
        payload = {}
    mapping: dict[str, dict] = {}
    for row in payload.get("all_sources") or []:
        if isinstance(row, dict) and row.get("key"):
            mapping[row["key"]] = row
        elif isinstance(row, str):
            mapping[row] = {"key": row, "display_name": row}
    with _cache_lock:
        _meta_cache.update(at=time.time(), data=mapping)
    return mapping


def _source_label(site: str, mapping: dict[str, dict] | None = None) -> str:
    mapping = mapping if mapping is not None else _sources_map()
    row = mapping.get(site) or {}
    return str(row.get("display_name") or row.get("name") or site)


def _post_json(path: str, payload: dict, *, timeout: float = 70.0) -> dict:
    ensure_tool("novel")
    url = tool_base("novel") + path
    try:
        response = local_session().post(url, json=payload, timeout=timeout)
    except requests.RequestException as exc:
        raise CrawlerError(f"go-novel-dl 请求失败：{exc}", status_code=503) from exc
    if response.status_code >= 400:
        detail = response.text[:300].strip()
        try:
            detail = response.json().get("error") or detail
        except Exception:
            pass
        raise CrawlerError(f"go-novel-dl 返回 {response.status_code}：{detail}", status_code=502)
    return response.json()


def search_novels(query: str, *, limit: int = 10) -> dict[str, Any]:
    query = (query or "").strip()
    if not query:
        raise CrawlerError("请输入小说书名或作者", status_code=422)
    limit = max(1, min(int(limit or 10), 30))
    ack = _post_json("/api/search", {
        "keyword": query, "limit": limit, "page": 1, "page_size": limit,
    }, timeout=75)
    mapping = _sources_map()
    rows: list[dict[str, Any]] = []
    for item in ack.get("results") or []:
        if not isinstance(item, dict):
            continue
        primary = item.get("primary") or {}
        if not primary.get("site") or not primary.get("book_id"):
            continue
        variants = []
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
        rows.append({
            "key": item.get("key") or f"{item.get('title')}|{item.get('author')}",
            "title": clean_text(item.get("title"), 200),
            "author": clean_text(item.get("author"), 120),
            "description": clean_text(item.get("description"), 400),
            "cover": str(item.get("cover_url") or ""),
            "latest_chapter": clean_text(item.get("latest_chapter"), 120),
            "site": str(primary.get("site")),
            "book_id": str(primary.get("book_id")),
            "source_label": _source_label(str(primary.get("site")), mapping),
            "url": str(primary.get("url") or ""),
            "variants": variants[:8],
            "source_count": len(variants),
        })
        if len(rows) >= limit:
            break
    return {"query": query, "results": rows, "sources": [str(s) for s in (ack.get("sites") or [])]}


def _detail_raw(site: str, book_id: str) -> dict:
    key = (site, book_id)
    now = time.time()
    with _cache_lock:
        hit = _detail_cache.get(key)
        if hit and now - hit[0] < 120:
            return hit[1]
    chapters: list[dict] = []
    book: dict = {}
    page = 1
    total = 0
    first = True
    while page <= 60:
        response = local_get("novel", "/api/books/detail", timeout=45, params={
            "site": site, "book_id": book_id, "chapter_page": page, "chapter_page_size": 200,
        })
        payload = response.json()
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
        page += 1
    if not book:
        raise CrawlerError("未获取到小说详情", status_code=502)
    # Deduplicate by chapter id while preserving source order.
    seen: set[str] = set()
    unique = []
    for chapter in chapters:
        cid = str(chapter.get("id") or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        unique.append(chapter)
    if total and len(unique) < total:
        # Some sources only expose a paged subset through the Web API; report what we have.
        pass
    data = {"book": book, "chapters": unique,
            "chapter_page": {"total": total, "loaded": len(unique), "truncated": len(unique) < total}}
    with _cache_lock:
        _detail_cache[key] = (now, data)
    return data


def novel_detail(site: str, book_id: str) -> dict[str, Any]:
    site, book_id = _validate_ref(site, book_id)
    raw = _detail_raw(site, book_id)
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
        "site": site,
        "source_label": _source_label(site, mapping),
        "book_id": book_id,
        "title": clean_text(book.get("title"), 200) or book_id,
        "author": clean_text(book.get("author"), 120),
        "description": clean_text(book.get("description"), 800),
        "cover": str(book.get("cover_url") or ""),
        "source_url": str(book.get("source_url") or ""),
        "chapters": chapters,
        "total": len(chapters),
        "page": raw["chapter_page"],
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


def _run_novel_download(ctx, *, site: str, book_id: str, all_chapters: bool, chapter_ids: list[str]) -> dict:
    site, book_id = _validate_ref(site, book_id)
    detail = novel_detail(site, book_id)
    chapters_by_id = {c["id"]: c for c in detail["chapters"]}
    if all_chapters:
        selected = [c for c in detail["chapters"] if not c.get("locked")]
        skipped_locked = len(detail["chapters"]) - len(selected)
    else:
        ids = [str(cid).strip() for cid in chapter_ids if str(cid).strip()]
        if not ids:
            raise CrawlerError("请选择至少一个章节", status_code=422)
        missing = [cid for cid in ids if cid not in chapters_by_id]
        if missing:
            raise CrawlerError(f"有 {len(missing)} 个章节不在目录中，请刷新目录后重试", status_code=422)
        locked = [cid for cid in ids if chapters_by_id[cid].get("locked")]
        if locked:
            raise CrawlerError(f"所选章节中有 {len(locked)} 章为付费/受限章节，无法抓取正文", status_code=422)
        selected = [chapters_by_id[cid] for cid in ids]
        skipped_locked = 0
    if not selected:
        raise CrawlerError("没有可下载的章节（可能全部为受限章节）", status_code=422)
    total = len(selected)
    ctx.progress(4, f"准备下载 {total} 章")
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
                results[index] = body
            except Exception as exc:  # noqa: BLE001
                errors.append({"id": chapter.get("id"), "title": chapter.get("title"), "error": str(exc)[:200]})
            done += 1
            ctx.progress(4 + int(done / total * 90), f"正在下载章节 {done}/{total}")
    ok_rows = [row for row in results if row]
    if not ok_rows:
        raise CrawlerError("章节下载全部失败：" + "；".join(e["error"] for e in errors[:3]), status_code=502)
    header = [
        f"《{detail['title']}》",
        f"作者：{detail['author'] or '未知'}",
        f"来源：{detail['source_label']}  {detail['source_url'] or ''}".rstrip(),
        f"下载章节：{len(ok_rows)}/{total}" + (f"（跳过受限 {skipped_locked} 章）" if skipped_locked else ""),
        "",
    ]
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
        "site": site, "site_label": detail["source_label"], "book_id": book_id,
        "source_url": detail["source_url"], "chapters_ok": len(ok_rows), "chapters_total": total,
        "chapters_failed": len(errors), "skipped_locked": skipped_locked,
        "chars": len(text), "filename": filename, "errors": errors[:30],
        "downloaded_at": time.time(), "chapter_titles": [r["title"] for r in ok_rows],
        "download_url": f"/api/crawler/novels/file/{ctx.job_id}",
    }
    atomic_write_json(job_dir / "meta.json", meta)
    return {
        **meta,
        "fill_text": text[:24000],
        "text": text if len(text) <= 30000 else "",
        "truncated": len(text) > 24000,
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
