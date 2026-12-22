"""Shared anti-block HTTP layer for the crawler adapters.

The old crawler code used stock ``requests`` (fixed TLS fingerprint, fixed UA,
no proxy rotation, no retry classification), which is exactly what Bilibili
(412) and Douyin (captcha/login wall) reject.  This module centralises the
hardened transport used by the Bilibili, Douyin and reference-search clients:

* **curl_cffi** browser TLS/HTTP2 impersonation (Chrome/Edge/Safari) instead of
  Python's default OpenSSL fingerprint.
* Consistent browser headers (UA, Sec-CH-UA, Accept-Language, Referer, Origin).
* Optional rotating proxy pool via ``STORYVISION_PROXY_POOL`` /
  ``STORYVISION_PROXY_FILE`` / ``storyvision.yaml: crawler.proxy_pool`` (HTTP
  and SOCKS URLs).  A per-proxy failure/cooldown table rotates away from dead
  or blocked exits; one entry per session keeps cookies sticky.
* Retry with exponential backoff + jitter on 403/408/412/425/429/5xx and empty
  or HTML challenge responses.
* Cookie loading from env / Netscape cookies.txt and direct progressive media
  download with stream validation.
"""
from __future__ import annotations

import os
import random
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

from .base import CrawlerError, clean_text

try:  # curl_cffi is declared in the crawl extra; keep a clear runtime error.
    from curl_cffi import requests as cffi_requests
except Exception:  # pragma: no cover - exercised only on broken installs
    cffi_requests = None  # type: ignore[assignment]

UA_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Mobile Safari/537.36"
)
_IMPERSONATIONS = ("chrome", "chrome131", "chrome124", "chrome120", "edge101", "safari17_0")
_RETRY_STATUSES = frozenset({403, 408, 412, 425, 429, 500, 502, 503, 504})
_lock = threading.RLock()
_proxy_cursor = 0
_proxy_health: dict[str, dict[str, Any]] = {}
_DEFAULT_PROXY_COOLDOWN = 45.0


def require_curl_cffi():
    if cffi_requests is None:
        raise CrawlerError(
            "缺少 curl_cffi 浏览器指纹依赖；请运行 pip install -e '.[web,crawl]'",
            status_code=503,
        )
    return cffi_requests


def _crawler_config() -> dict[str, Any]:
    """Read ``crawler:`` from storyvision.yaml lazily (avoids import cycles)."""
    try:
        from storyvision.core.config import load_config

        cfg = load_config()
        crawler = cfg.get("crawler")
        return crawler if isinstance(crawler, dict) else {}
    except Exception:
        return {}


def _normalize_proxy(value: Any) -> str:
    text = str(value or "").strip().strip('"\'')
    if not text or text.startswith("#"):
        return ""
    if "://" not in text:
        # Accept host:port / user:pass@host:port / [ipv6]:port.
        text = "http://" + text
    return text


def _split_proxy_values(raw: Any) -> list[str]:
    if isinstance(raw, (list, tuple, set)):
        parts: list[str] = []
        for item in raw:
            parts.extend(_split_proxy_values(item))
        return parts
    if not raw:
        return []
    return [
        normalized
        for part in re.split(r"[,\s]+", str(raw))
        if (normalized := _normalize_proxy(part.strip()))
    ]


def _read_proxy_file(path_value: Any) -> list[str]:
    if not path_value:
        return []
    try:
        path = Path(str(path_value)).expanduser()
        if not path.is_file():
            return []
        return [
            normalized
            for line in path.read_text("utf-8", errors="ignore").splitlines()
            if (normalized := _normalize_proxy(line.split("#", 1)[0].strip()))
        ]
    except OSError:
        return []


def _proxy_pool() -> list[str]:
    """Return the configured proxy pool in priority order.

    Precedence: ``STORYVISION_PROXY_POOL`` env > legacy env aliases >
    ``crawler.proxy_pool`` / ``crawler.proxies`` in storyvision.yaml >
    proxy file (env ``STORYVISION_PROXY_FILE`` or ``crawler.proxy_file``).
    YAML accepts either a list or a comma/newline separated string.
    """
    env_raw = (
        os.environ.get("STORYVISION_PROXY_POOL", "")
        or os.environ.get("STORYVISION_CRAWLER_PROXIES", "")
        or os.environ.get("STORYVISION_CRAWLER_PROXY", "")
    )
    values: list[str] = []
    values.extend(_split_proxy_values(env_raw))
    cfg = _crawler_config()
    if not values:
        values.extend(_split_proxy_values(cfg.get("proxy_pool")))
        if not values:
            values.extend(_split_proxy_values(cfg.get("proxies")))
    if not values:
        proxy_file = (
            os.environ.get("STORYVISION_PROXY_FILE", "")
            or cfg.get("proxy_file")
            or ""
        )
        values.extend(_read_proxy_file(proxy_file))
    if not values:
        return []
    return list(dict.fromkeys(values))


def _proxy_cooldown_s() -> float:
    raw = os.environ.get("STORYVISION_PROXY_COOLDOWN", "")
    if not raw:
        raw = _crawler_config().get("proxy_cooldown_s", "")
    try:
        return max(1.0, float(raw)) if raw not in ("", None) else _DEFAULT_PROXY_COOLDOWN
    except (TypeError, ValueError):
        return _DEFAULT_PROXY_COOLDOWN


def _proxy_entry(proxy: str) -> dict[str, Any]:
    return _proxy_health.setdefault(
        proxy, {"ok": 0, "fail": 0, "cooldown_until": 0.0, "last_error": ""}
    )


def next_proxy(exclude: Iterable[str] | None = None) -> str | None:
    """Return the next healthy proxy URL from the rotating pool."""
    global _proxy_cursor
    pool = _proxy_pool()
    if not pool:
        return None
    excluded = {str(item) for item in (exclude or ()) if item}
    now = time.time()
    with _lock:
        for _ in range(len(pool)):
            value = pool[_proxy_cursor % len(pool)]
            _proxy_cursor += 1
            if value in excluded:
                continue
            entry = _proxy_health.get(value) or {}
            if float(entry.get("cooldown_until") or 0) > now:
                continue
            _proxy_entry(value)["last_used"] = now
            return value
    return None


def mark_proxy_result(proxy: str | None, ok: bool, error: str = "") -> None:
    """Record a proxy outcome; failures enter exponential cooldown."""
    if not proxy:
        return
    with _lock:
        entry = _proxy_entry(proxy)
        if ok:
            entry["ok"] = int(entry.get("ok") or 0) + 1
            entry["fail"] = 0
            entry["cooldown_until"] = 0.0
            entry["last_error"] = ""
        else:
            entry["fail"] = int(entry.get("fail") or 0) + 1
            base = _proxy_cooldown_s()
            entry["cooldown_until"] = time.time() + min(base * 8, base * 2 ** (entry["fail"] - 1))
            entry["last_error"] = str(error or "")[:200]


def _mask_proxy(proxy: str) -> str:
    try:
        parts = urlsplit(proxy)
        if parts.username or parts.password:
            host = parts.hostname or ""
            port = f":{parts.port}" if parts.port else ""
            return f"{parts.scheme}://***@{host}{port}"
    except Exception:
        pass
    return proxy


def proxy_pool_status() -> dict[str, Any]:
    """Return a diagnostic view of the configured proxy pool."""
    pool = _proxy_pool()
    now = time.time()
    entries = []
    for proxy in pool:
        entry = _proxy_health.get(proxy) or {}
        cooldown = max(0.0, float(entry.get("cooldown_until") or 0) - now)
        entries.append({
            "proxy": _mask_proxy(proxy),
            "ok": int(entry.get("ok") or 0),
            "fail": int(entry.get("fail") or 0),
            "cooldown_s": round(cooldown, 1),
            "last_error": str(entry.get("last_error") or ""),
        })
    return {
        "count": len(pool),
        "available": sum(1 for row in entries if row["cooldown_s"] <= 0),
        "entries": entries,
    }


def session_proxy(session: Any) -> str | None:
    return getattr(session, "_storyvision_proxy", None)


def _apply_session_proxy(session: Any, proxy: str | None) -> None:
    size = getattr(session, "_storyvision_proxy_pool_size", 0)
    if size > 1:
        setattr(session, "_storyvision_proxy_pool_size", size - 1)
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
        try:
            session.trust_env = False
        except Exception:
            pass
    else:
        session.proxies = {}
    setattr(session, "_storyvision_proxy", proxy)


def rotate_session_proxy(session: Any, *, failed: bool = True, error: str = "") -> str | None:
    """Move a pooled session to the next proxy after a failure."""
    if not getattr(session, "_storyvision_pooled", False):
        return session_proxy(session)
    current = session_proxy(session)
    if current and failed:
        mark_proxy_result(current, False, error)
    remaining = max(0, int(getattr(session, "_storyvision_proxy_pool_size", 0)))
    candidate = next_proxy(exclude=[current] if current else None) if remaining > 0 else None
    if candidate:
        _apply_session_proxy(session, candidate)
    return candidate


def _proxy_kwargs(proxy: str | None) -> dict[str, Any]:
    if not proxy:
        return {}
    return {"proxies": {"http": proxy, "https": proxy}}


def pick_impersonation(sequence: Iterable[str] | None = None) -> str:
    options = list(sequence or _IMPERSONATIONS)
    return random.choice(options)


def crawler_session(
    *,
    mobile: bool = False,
    impersonate: str | None = None,
    referer: str = "",
    origin: str = "",
    headers: dict[str, str] | None = None,
    cookie: str = "",
    proxy: str | None = None,
    use_proxy_pool: bool = True,
    exclude_proxies: Iterable[str] | None = None,
    accept_json: bool = True,
):
    """Create a curl_cffi session with a coherent browser fingerprint."""
    impl = require_curl_cffi()
    profile = impersonate or ("chrome" if not mobile else "chrome")
    try:
        session = impl.Session(impersonate=profile)
    except Exception:
        session = impl.Session(impersonate="chrome")
    ua = UA_MOBILE if mobile else UA_DESKTOP
    default_headers = {
        "User-Agent": ua,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
        "Accept": "application/json, text/plain, */*" if accept_json else
                  "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Sec-Ch-Ua": '"Chromium";v="158", "Google Chrome";v="158", "Not-A.Brand";v="99"',
        "Sec-Ch-Ua-Mobile": "?1" if mobile else "?0",
        "Sec-Ch-Ua-Platform": '"Android"' if mobile else '"Windows"',
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    if referer:
        default_headers["Referer"] = referer
    if origin:
        default_headers["Origin"] = origin
    if cookie:
        default_headers["Cookie"] = cookie
    if headers:
        default_headers.update(headers)
    session.headers.update(default_headers)
    chosen_proxy = proxy if proxy is not None else (
        next_proxy(exclude=exclude_proxies) if use_proxy_pool else None
    )
    pooled = proxy is None and use_proxy_pool and bool(_proxy_pool())
    try:
        session._storyvision_pooled = pooled
        session._storyvision_proxy_pool_size = len(_proxy_pool()) if pooled else 0
    except Exception:
        pass
    if pooled:
        try:
            # Pool configured: never silently leak through an unrelated
            # HTTP_PROXY from the shell when the pool is cooling down.
            session.trust_env = False
        except Exception:
            pass
    if chosen_proxy:
        _apply_session_proxy(session, chosen_proxy)
    else:
        try:
            session._storyvision_proxy = None
        except Exception:
            pass
    return session


def is_challenge_response(response: Any) -> bool:
    """Detect common WAF/verification HTML returned with HTTP 200."""
    try:
        ctype = str(response.headers.get("content-type") or "").lower()
        if "text/html" not in ctype and "application/json" not in ctype:
            return False
        text = str(response.text or "")[:6000].lower()
    except Exception:
        return False
    needles = (
        "验证码中间页", "安全验证", "just a moment", "cf-challenge", "attention required",
        "access denied", "captcha", "verifycenter", "人机验证", "请先登录", "登录后即可",
    )
    if "application/json" in ctype:
        return any(needle in text for needle in ("验证码", "captcha")) and len(text) < 4000
    return any(needle in text for needle in needles) and len(text) < 200_000


def request_retry(
    session: Any,
    method: str,
    url: str,
    *,
    retries: int = 3,
    backoff: float = 0.8,
    retry_statuses: Iterable[int] | None = None,
    retry_challenge: bool = True,
    timeout: float | tuple[float, float] = 20.0,
    params: dict | None = None,
    headers: dict | None = None,
    data: Any = None,
    json: Any = None,
    stream: bool = False,
    allow_redirects: bool = True,
) -> Any:
    """Issue a request with jittered exponential retry on anti-bot signals."""
    statuses = set(retry_statuses or _RETRY_STATUSES)
    last_response = None
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        if attempt > 0 and getattr(session, "_storyvision_pooled", False):
            rotate_session_proxy(session, failed=True, error=str(last_error or "request retry")[:160])
        try:
            response = session.request(
                method.upper(), url, params=params, headers=headers, data=data, json=json,
                timeout=timeout, stream=stream, allow_redirects=allow_redirects,
            )
            last_response = response
            status = int(response.status_code)
            try:
                content_len = len(response.content) if not stream else 0
            except Exception:
                content_len = 0
            challenge = retry_challenge and not stream and is_challenge_response(response)
            empty = retry_challenge and not stream and status == 200 and content_len == 0
            if status not in statuses and not challenge and not empty:
                if session_proxy(session):
                    mark_proxy_result(session_proxy(session), True)
                return response
            last_error = CrawlerError(
                f"反爬/限流响应 HTTP {status}"
                + ("（验证页）" if challenge else "")
                + ("（空响应）" if empty else ""),
                status_code=502,
            )
            if stream:
                try:
                    response.close()
                except Exception:
                    pass
        except Exception as exc:  # curl_cffi.RequestsError and requests exceptions
            last_error = exc
        if attempt < retries:
            # Full jitter avoids synchronized retry bursts (Scrapy's AutoThrottle idea).
            sleep_s = min(8.0, backoff * (2 ** attempt)) * (0.65 + random.random() * 0.7)
            time.sleep(sleep_s)
    if last_response is not None and int(last_response.status_code) < 500:
        if session_proxy(session):
            mark_proxy_result(session_proxy(session), True)
        return last_response
    if getattr(session, "_storyvision_pooled", False):
        rotate_session_proxy(session, failed=True, error=str(last_error or "request failed")[:160])
    raise CrawlerError(f"请求失败（已重试 {retries} 次）：{str(last_error)[:180]}", status_code=502)


def load_cookie_header(platform: str) -> str:
    """Return a Cookie header from env or a Netscape cookies.txt for a platform."""
    key = re.sub(r"[^A-Za-z0-9]+", "_", platform).upper()
    direct = os.environ.get(f"STORYVISION_{key}_COOKIE", "").strip()
    if direct:
        return direct
    path = os.environ.get("STORYVISION_YTDLP_COOKIES", "").strip()
    if not path:
        return ""
    cookie_path = Path(path).expanduser()
    if not cookie_path.is_file():
        return ""
    needles = {
        "douyin": ("douyin.com", "iesdouyin.com", "bytedance.com"),
        "bilibili": ("bilibili.com", "biliapi.net", "hdslb.com"),
    }.get(platform.lower(), (platform.lower(),))
    pairs: list[str] = []
    try:
        for line in cookie_path.read_text("utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("#HttpOnly_"):
                line = line[len("#HttpOnly_"):]
            elif line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            domain, name, value = parts[0], parts[5], parts[6]
            if any(needle in domain for needle in needles) and name and value:
                pairs.append(f"{name}={value}")
    except OSError:
        return ""
    return "; ".join(dict.fromkeys(pairs))


def cookies_to_header(session: Any) -> str:
    try:
        return "; ".join(f"{cookie.name}={cookie.value}" for cookie in session.cookies.jar)
    except Exception:
        try:
            return "; ".join(f"{name}={value}" for name, value in session.cookies.items())
        except Exception:
            return ""


def download_media(
    urls: Iterable[str],
    dest_dir: Path,
    *,
    prefix: str = "source",
    headers: dict[str, str] | None = None,
    mobile: bool = True,
    hook: Callable[[int, int, int, float], None] | None = None,
    timeout: float = 30.0,
    min_bytes: int = 1024,
) -> Path:
    """Download the first working direct media URL with retries and validation."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    candidates = [str(u).strip() for u in urls if str(u).strip()]
    if not candidates:
        raise CrawlerError("缺少可下载的媒体直链", status_code=422)
    errors: list[str] = []
    for url in candidates[:6]:
        session = crawler_session(
            mobile=mobile, referer=headers.get("Referer", "") if headers else "",
            origin=headers.get("Origin", "") if headers else "", headers=headers,
        )
        for attempt in range(2):
            part = dest_dir / f"{prefix}.part"
            try:
                response = session.get(
                    url, stream=True, timeout=(10, timeout),
                    headers=headers or {},
                    allow_redirects=True,
                )
                status = int(response.status_code)
                ctype = str(response.headers.get("content-type") or "").lower()
                if status != 200 or ("text/html" in ctype):
                    raise CrawlerError(f"直链返回 HTTP {status} {ctype[:30]}")
                total = int(response.headers.get("content-length") or 0)
                done = 0
                started = time.time()
                last_hook = [0.0]
                with part.open("wb") as handle:
                    for chunk in response.iter_content(65536):
                        if not chunk:
                            continue
                        if done == 0 and chunk[:1] in (b"<", b"{"):
                            raise CrawlerError("直链返回的是网页/JSON 而非媒体")
                        handle.write(chunk)
                        done += len(chunk)
                        now = time.time()
                        if hook and (now - last_hook[0] >= 0.8 or (total and done >= total)):
                            last_hook[0] = now
                            pct = int(done * 100 / total) if total else min(95, int(done / (8 << 20) * 100))
                            hook(max(0, min(100, pct)), done, total, done / max(0.1, now - started))
                response.close()
                if done < min_bytes:
                    raise CrawlerError(f"直链下载内容过小（{done} 字节）")
                target = dest_dir / f"{prefix}.mp4"
                part.replace(target)
                if hook:
                    hook(100, done, total or done, 0)
                if session_proxy(session):
                    mark_proxy_result(session_proxy(session), True)
                return target
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{urlsplit(url).netloc}: {str(exc)[:100]}")
                if session_proxy(session):
                    mark_proxy_result(session_proxy(session), False, str(exc)[:160])
                if getattr(session, "_storyvision_pooled", False):
                    rotate_session_proxy(session, failed=False, error="")
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
                if attempt == 0:
                    time.sleep(0.5)
    raise CrawlerError("直链下载失败：" + "；".join(dict.fromkeys(errors))[:300], status_code=502)


def clean_html_text(value: Any, limit: int = 300) -> str:
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    return clean_text(text, limit)
