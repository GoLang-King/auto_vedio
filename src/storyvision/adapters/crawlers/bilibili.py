"""Hardened Bilibili search/view client.

Uses **curl_cffi** browser TLS/HTTP2 impersonation plus the WBI-signed web
search endpoint documented by ``SocialSisterYi/bilibili-API-collect``.  A
legacy unsigned endpoint remains as an automatic fallback, and every call is
protected by:

* browser-cookie warm-up (``buvid3``/``buvid4`` from the public finger SPI);
* WBI signing (``w_rid``/``wts``) with cached mixin key;
* serialized pacing with jitter to stay below anonymous rate limits;
* classified retries and session refresh on 412/429/403, empty or non-JSON
  responses, and risk-control API codes (-352/-412/-799/-509);
* optional cookie/Cookie header injection from env or cookies.txt.

This replaces the brittle bare-``requests`` search call that intermittently
returned HTTP 412 "无结果" in the workbench.
"""
from __future__ import annotations

import hashlib
import random
import re
import threading
import time
import urllib.parse
from typing import Any

from .base import CrawlerError
from .net import (
    cookies_to_header, crawler_session, load_cookie_header, request_retry,
)

_MIXIN_TAB = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61,
    26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36,
    20, 34, 44, 52,
)
_RISK_CODES = {-352, -412, -799, -509, -799}
_RATE_LOCK = threading.RLock()
_SESSION_LOCK = threading.RLock()
_session = None
_session_born = 0.0
_mixin_key = ""
_mixin_key_born = 0.0
_last_call = 0.0
_view_cache: dict[str, tuple[float, dict]] = {}
_search_cache: dict[tuple, tuple[float, list[dict]]] = {}


def reset_client() -> None:
    """Drop cached session/keys (used by tests and after 412 remediation)."""
    global _session, _session_born, _mixin_key, _mixin_key_born, _last_call
    with _SESSION_LOCK:
        _session = None
        _session_born = 0.0
        _mixin_key = ""
        _mixin_key_born = 0.0
        _last_call = 0.0
    _view_cache.clear()
    _search_cache.clear()


def _new_session():
    cookie = load_cookie_header("bilibili")
    session = crawler_session(
        mobile=False, referer="https://www.bilibili.com/", origin="https://www.bilibili.com",
        cookie=cookie, accept_json=True,
    )
    # Warm the anonymous visitor cookies with a normal desktop page visit.
    try:
        session.get("https://www.bilibili.com/", timeout=12)
    except Exception:
        pass
    # Public finger SPI issues the modern buvid pair used by the web app.
    try:
        response = request_retry(
            session, "GET", "https://api.bilibili.com/x/frontend/finger/spi",
            retries=1, timeout=10, backoff=0.6,
            headers={"Referer": "https://www.bilibili.com/", "Origin": "https://www.bilibili.com"},
        )
        payload = response.json()
        data = payload.get("data") or {}
        b3, b4 = str(data.get("b_3") or ""), str(data.get("b_4") or "")
        if b3:
            try:
                session.cookies.set("buvid3", b3, domain=".bilibili.com")
            except Exception:
                session.headers["Cookie"] = "; ".join(
                    x for x in (session.headers.get("Cookie", ""), f"buvid3={b3}") if x
                )
        if b4:
            try:
                session.cookies.set("buvid4", b4, domain=".bilibili.com")
            except Exception:
                pass
    except Exception:
        pass
    return session


def _get_session(*, refresh: bool = False):
    global _session, _session_born
    with _SESSION_LOCK:
        if refresh or _session is None or time.time() - _session_born > 1800:
            _session = _new_session()
            _session_born = time.time()
        return _session


def _pace(min_gap: float = 0.55) -> None:
    global _last_call
    with _RATE_LOCK:
        wait = min_gap - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait + random.uniform(0.02, 0.18))
        _last_call = time.time()


def _mixin(raw_key: str) -> str:
    return "".join(raw_key[i] for i in _MIXIN_TAB if i < len(raw_key))[:32]


def _ensure_mixin(force: bool = False) -> str:
    global _mixin_key, _mixin_key_born
    with _SESSION_LOCK:
        if not force and _mixin_key and time.time() - _mixin_key_born < 6 * 3600:
            return _mixin_key
    last_error: Exception | None = None
    for attempt in range(2):
        session = _get_session(refresh=attempt > 0)
        _pace(0.3)
        try:
            response = request_retry(
                session, "GET", "https://api.bilibili.com/x/web-interface/nav",
                retries=1, timeout=12, backoff=0.8,
                headers={"Referer": "https://www.bilibili.com/"},
            )
            payload = response.json()
            wbi = (payload.get("data") or {}).get("wbi_img") or {}
            raw = (
                str(wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".", 1)[0]
                + str(wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".", 1)[0]
            )
            if len(raw) >= 32:
                key = _mixin(raw)
                with _SESSION_LOCK:
                    _mixin_key, _mixin_key_born = key, time.time()
                return key
            last_error = CrawlerError(f"WBI 密钥缺失（code={payload.get('code')}）")
        except Exception as exc:  # noqa: BLE001
            last_error = exc
        time.sleep(0.7 + attempt)
    raise CrawlerError(f"无法获取 B 站 WBI 签名密钥：{str(last_error)[:160]}", status_code=502)


def wbi_sign(params: dict[str, Any], mixin_key: str) -> str:
    signed = {str(k): str(v) for k, v in params.items() if v is not None}
    signed = {k: re.sub(r"[!'()*]", "", v) for k, v in signed.items()}
    signed["wts"] = str(int(time.time()))
    query = urllib.parse.urlencode(
        sorted(signed.items()), quote_via=urllib.parse.quote,
    )
    signed["w_rid"] = hashlib.md5((query + mixin_key).encode()).hexdigest()
    return urllib.parse.urlencode(sorted(signed.items()), quote_via=urllib.parse.quote)


def _api_request(
    path: str,
    params: dict[str, Any],
    *,
    wbi: bool = False,
    retries: int = 2,
    min_gap: float = 0.65,
    timeout: float = 15.0,
) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        session = _get_session(refresh=attempt > 0)
        request_params = dict(params)
        try:
            if wbi:
                key = _ensure_mixin(force=attempt > 0)
                query = wbi_sign(request_params, key)
                url = f"https://api.bilibili.com{path}?{query}"
            else:
                url = f"https://api.bilibili.com{path}"
            _pace(min_gap)
            response = session.get(
                url, params=None if wbi else request_params, timeout=timeout,
                headers={"Referer": "https://search.bilibili.com/", "Origin": "https://www.bilibili.com"},
            )
        except Exception as exc:  # noqa: BLE001
            last_error = CrawlerError(f"哔哩哔哩网络请求失败：{str(exc)[:140]}", status_code=502)
            time.sleep(0.8 + attempt * 0.9)
            continue
        status = int(response.status_code)
        raw = response.content or b""
        if status in {403, 412, 429} or not raw.strip():
            last_error = CrawlerError(
                f"哔哩哔哩反爬拦截（HTTP {status}，{'空响应' if not raw.strip() else '风控响应'}）",
                status_code=502,
            )
            # Force a wholly new TLS session + anonymous cookie pair before retrying.
            with _SESSION_LOCK:
                global _session_born
                _session_born = 0.0
            time.sleep(1.2 + attempt * 1.2)
            continue
        if status != 200:
            raise CrawlerError(f"哔哩哔哩接口返回 HTTP {status}", status_code=502)
        try:
            payload = response.json()
        except ValueError:
            last_error = CrawlerError("哔哩哔哩接口返回了非 JSON 响应（疑似验证页）", status_code=502)
            with _SESSION_LOCK:
                _session_born = 0.0
            time.sleep(0.9 + attempt)
            continue
        code = payload.get("code")
        if code == 0:
            data = payload.get("data")
            return data if isinstance(data, dict) else {"result": data}
        message = str(payload.get("message") or payload.get("msg") or "").strip()
        if code in _RISK_CODES or code == -101:
            last_error = CrawlerError(
                f"哔哩哔哩风控 code={code} {message[:100]}".strip(), status_code=502)
            with _SESSION_LOCK:
                _session_born = 0.0
            time.sleep(1.0 + attempt * 1.2)
            continue
        raise CrawlerError(f"哔哩哔哩接口错误 code={code} {message[:120]}".strip(), status_code=502)
    raise last_error or CrawlerError("哔哩哔哩请求失败", status_code=502)


def search_videos(
    keyword: str,
    *,
    duration: int | None = None,
    order: str | None = None,
    page: int = 1,
    page_size: int = 30,
) -> list[dict]:
    """Anonymous Bilibili video search via WBI, with legacy endpoint fallback."""
    keyword = (keyword or "").strip()
    if not keyword:
        raise CrawlerError("请输入搜索关键词", status_code=422)
    cache_key = (keyword, duration, order, page, page_size)
    now = time.time()
    cached = _search_cache.get(cache_key)
    if cached and now - cached[0] < 90:
        return cached[1]
    params: dict[str, Any] = {
        "search_type": "video", "keyword": keyword, "page": str(page),
        "page_size": str(page_size), "platform": "pc", "web_location": "1430654",
    }
    if duration:
        params["duration"] = str(duration)
    if order:
        params["order"] = order
    errors: list[str] = []
    rows: list[dict] = []
    try:
        data = _api_request("/x/web-interface/wbi/search/type", params, wbi=True,
                            retries=2, min_gap=0.8)
        rows = data.get("result") or []
    except CrawlerError as exc:
        errors.append(f"WBI: {str(exc)[:130]}")
    if not rows:
        try:
            data = _api_request("/x/web-interface/search/type", params, wbi=False,
                                retries=2, min_gap=1.0)
            rows = data.get("result") or []
        except CrawlerError as exc:
            errors.append(f"legacy: {str(exc)[:130]}")
    result = [row for row in rows if isinstance(row, dict) and row.get("bvid")]
    if not result and errors:
        raise CrawlerError("B站搜索暂时受限：" + "；".join(errors[:2]), status_code=502)
    if result:
        _search_cache[cache_key] = (time.time(), result)
    return result


def video_view(bvid: str) -> dict:
    bvid = (bvid or "").strip()
    now = time.time()
    cached = _view_cache.get(bvid)
    if cached and now - cached[0] < 300:
        return cached[1]
    data = _api_request("/x/web-interface/view", {"bvid": bvid}, wbi=False,
                        retries=2, min_gap=0.55)
    _view_cache[bvid] = (now, data)
    return data


def session_cookie_header() -> str:
    try:
        return cookies_to_header(_get_session())
    except Exception:
        return ""
