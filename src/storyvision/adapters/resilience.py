"""StoryVision V11.4 爬虫、开放素材/配乐搜索、代理池与全链路自动降级引擎。

实现任务书第十节全部核心组件：
- ProviderRegistry：注册图像、视频、音乐、音效及大模型 Provider（主链路 + 独立备用链路）
- ProxyManager：支持直连、HTTP、SOCKS5 及本机 Clash 代理（默认探测 127.0.0.1:7897/7890），
  健康检查、自动故障摘除与节点恢复；严禁不可信免费代理。
- ProviderHealthMonitor：延迟统计、成功率与最近错误追踪。
- CircuitBreaker：CLOSED / OPEN / HALF_OPEN 熔断器。
- RateLimiter：每 Provider 令牌桶限速。
- CacheManager：磁盘 JSON TTL 缓存。
- DownloadManager：超时控制、指数退避、有界重试、HTTP Range 断点续传。
- ProviderRouter：结合上述全部组件执行路由、故障转移，并返回显式降级记录（严禁静默降级）。
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class ProxyNode:
    name: str
    url: str | None  # None 表示直连
    scheme: str = "direct"  # direct | http | socks5 | clash
    healthy: bool = True
    consecutive_failures: int = 0
    last_checked: float = 0.0
    last_latency_ms: float = 0.0
    cooldown_until: float = 0.0
    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": self.url or "direct",
            "scheme": self.scheme,
            "healthy": self.healthy,
            "consecutive_failures": self.consecutive_failures,
            "last_latency_ms": round(self.last_latency_ms, 2),
            "last_error": self.last_error,
        }


class ProxyManager:
    """可信代理池管理器（直连 + 本机 Clash + 显式配置 HTTP/SOCKS5）。"""

    def __init__(self, nodes: list[ProxyNode] | None = None, *, failure_threshold: int = 2, cooldown_s: float = 45.0) -> None:
        self._lock = threading.RLock()
        self.failure_threshold = failure_threshold
        self.cooldown_s = cooldown_s
        self.nodes: list[ProxyNode] = nodes if nodes is not None else self._discover_trusted_nodes()

    @staticmethod
    def _discover_trusted_nodes() -> list[ProxyNode]:
        nodes: list[ProxyNode] = []
        seen: set[str] = set()

        def _add(name: str, url: str | None, scheme: str) -> None:
            key = url or "direct"
            if key in seen:
                return
            seen.add(key)
            nodes.append(ProxyNode(name=name, url=url, scheme=scheme))

        # 1. 环境变量显式配置的本地代理
        for env_key in ("STORYVISION_PROXY", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY"):
            val = (os.environ.get(env_key) or "").strip()
            if val and ("127.0.0.1" in val or "localhost" in val):
                scheme = "socks5" if val.startswith("socks") else "http"
                _add(f"env:{env_key}", val, scheme)

        # 2. 本机授权 Clash 端口探测（7897 / 7890）
        for port in (7897, 7890):
            if _tcp_reachable("127.0.0.1", port, timeout=0.25):
                _add(f"clash-local-{port}", f"http://127.0.0.1:{port}", "clash")

        # 3. 直连兜底
        _add("direct", None, "direct")
        return nodes

    def probe_all(self, *, timeout: float = 1.5) -> list[dict[str, Any]]:
        with self._lock:
            now = time.time()
            for node in self.nodes:
                t0 = time.monotonic()
                if node.url is None:
                    node.healthy = True
                    node.last_latency_ms = 0.1
                    node.last_error = ""
                    node.last_checked = now
                    continue
                parsed = urllib.parse.urlparse(node.url)
                host = parsed.hostname or "127.0.0.1"
                port = parsed.port or (1080 if node.scheme == "socks5" else 7897)
                ok = _tcp_reachable(host, port, timeout=timeout)
                node.last_latency_ms = (time.monotonic() - t0) * 1000.0
                node.last_checked = now
                if ok:
                    node.healthy = True
                    node.consecutive_failures = 0
                    node.cooldown_until = 0.0
                    node.last_error = ""
                else:
                    node.healthy = False
                    node.consecutive_failures += 1
                    node.cooldown_until = now + self.cooldown_s
                    node.last_error = f"TCP {host}:{port} unreachable"
            return [n.to_dict() for n in self.nodes]

    def pick(self) -> ProxyNode:
        with self._lock:
            now = time.time()
            for node in self.nodes:
                if not node.healthy and node.cooldown_until and now >= node.cooldown_until:
                    # 冷却期满，允许半开探测恢复
                    node.healthy = True
                    node.consecutive_failures = 0
            for node in self.nodes:
                if node.healthy:
                    return node
            # 全部失败时强制返回直连节点
            return ProxyNode(name="direct-fallback", url=None, scheme="direct")

    def report_success(self, node_name: str, latency_ms: float = 0.0) -> None:
        with self._lock:
            for node in self.nodes:
                if node.name == node_name:
                    node.healthy = True
                    node.consecutive_failures = 0
                    node.cooldown_until = 0.0
                    node.last_latency_ms = latency_ms
                    node.last_error = ""
                    node.last_checked = time.time()
                    return

    def report_failure(self, node_name: str, error: str) -> None:
        with self._lock:
            now = time.time()
            for node in self.nodes:
                if node.name == node_name:
                    node.consecutive_failures += 1
                    node.last_error = error[:240]
                    node.last_checked = now
                    if node.consecutive_failures >= self.failure_threshold:
                        node.healthy = False
                        node.cooldown_until = now + self.cooldown_s
                    return

    def status(self) -> list[dict[str, Any]]:
        with self._lock:
            return [n.to_dict() for n in self.nodes]


def _tcp_reachable(host: str, port: int, *, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class CircuitBreaker:
    """三态熔断器（CLOSED / OPEN / HALF_OPEN）。"""

    def __init__(self, *, failure_threshold: int = 3, recovery_timeout_s: float = 60.0) -> None:
        self.failure_threshold = failure_threshold
        self.recovery_timeout_s = recovery_timeout_s
        self.state: str = "CLOSED"
        self.failures: int = 0
        self.opened_at: float = 0.0
        self._lock = threading.Lock()

    def allow_request(self) -> bool:
        with self._lock:
            if self.state == "CLOSED":
                return True
            if self.state == "OPEN":
                if time.monotonic() - self.opened_at >= self.recovery_timeout_s:
                    self.state = "HALF_OPEN"
                    return True
                return False
            return True  # HALF_OPEN

    def record_success(self) -> None:
        with self._lock:
            self.failures = 0
            self.state = "CLOSED"
            self.opened_at = 0.0

    def record_failure(self) -> None:
        with self._lock:
            self.failures += 1
            if self.state == "HALF_OPEN" or self.failures >= self.failure_threshold:
                self.state = "OPEN"
                self.opened_at = time.monotonic()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self.state,
                "failures": self.failures,
                "failure_threshold": self.failure_threshold,
            }


class RateLimiter:
    """令牌桶限速器。"""

    def __init__(self, *, rate_per_sec: float = 4.0, burst: int = 8) -> None:
        self.rate = max(0.1, rate_per_sec)
        self.burst = max(1, burst)
        self.tokens = float(self.burst)
        self.updated = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, *, blocking: bool = False) -> bool:
        with self._lock:
            now = time.monotonic()
            self.tokens = min(self.burst, self.tokens + (now - self.updated) * self.rate)
            self.updated = now
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True
            if not blocking:
                return False
            wait = (1.0 - self.tokens) / self.rate
        time.sleep(min(wait, 2.0))
        return self.acquire(blocking=False)


@dataclass
class ProviderHealthStats:
    name: str
    success_count: int = 0
    failure_count: int = 0
    total_latency_ms: float = 0.0
    last_error: str = ""
    last_success_at: float = 0.0
    last_failure_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        total = self.success_count + self.failure_count
        return {
            "name": self.name,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "success_rate": round(self.success_count / total, 4) if total else 1.0,
            "avg_latency_ms": round(self.total_latency_ms / self.success_count, 2) if self.success_count else 0.0,
            "last_error": self.last_error,
        }


class ProviderHealthMonitor:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stats: dict[str, ProviderHealthStats] = {}

    def record_success(self, name: str, latency_ms: float) -> None:
        with self._lock:
            s = self._stats.setdefault(name, ProviderHealthStats(name=name))
            s.success_count += 1
            s.total_latency_ms += latency_ms
            s.last_success_at = time.time()
            s.last_error = ""

    def record_failure(self, name: str, error: str) -> None:
        with self._lock:
            s = self._stats.setdefault(name, ProviderHealthStats(name=name))
            s.failure_count += 1
            s.last_failure_at = time.time()
            s.last_error = error[:300]

    def summary(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: v.to_dict() for k, v in self._stats.items()}


class CacheManager:
    """磁盘 TTL JSON 缓存。"""

    def __init__(self, cache_dir: str | Path | None = None, *, default_ttl_s: float = 1800.0) -> None:
        base = Path(os.environ.get("STORYVISION_WEB_DIR", "./artifacts/web")) / "resilience_cache"
        self.cache_dir = Path(cache_dir) if cache_dir else base
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.default_ttl_s = default_ttl_s

    def _path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
        return self.cache_dir / f"{digest}.json"

    def get(self, key: str) -> Any | None:
        p = self._path(key)
        if not p.is_file():
            return None
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            if float(obj.get("expires_at", 0)) < time.time():
                p.unlink(missing_ok=True)
                return None
            return obj.get("value")
        except Exception:
            return None

    def set(self, key: str, value: Any, *, ttl_s: float | None = None) -> None:
        p = self._path(key)
        ttl = self.default_ttl_s if ttl_s is None else ttl_s
        payload = {"expires_at": time.time() + ttl, "value": value}
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)


class DownloadManager:
    """带超时、指数退避、有界重试与 HTTP Range 断点续传的下载器。"""

    def __init__(self, proxy_manager: ProxyManager | None = None, *, max_retries: int = 3, timeout_s: float = 20.0) -> None:
        self.proxy_manager = proxy_manager or ProxyManager()
        self.max_retries = max_retries
        self.timeout_s = timeout_s

    def _build_opener(self, proxy_url: str | None) -> urllib.request.OpenerDirector:
        if proxy_url:
            return urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
            )
        return urllib.request.build_opener()

    def download(self, url: str, dest: str | Path, *, resume: bool = True) -> dict[str, Any]:
        target = Path(dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(target.suffix + ".part")
        last_err = ""
        for attempt in range(1, self.max_retries + 1):
            node = self.proxy_manager.pick()
            opener = self._build_opener(node.url)
            existing = part.stat().st_size if (resume and part.exists()) else 0
            headers = {"User-Agent": "StoryVision/11.4"}
            if existing > 0:
                headers["Range"] = f"bytes={existing}-"
            req = urllib.request.Request(url, headers=headers)
            t0 = time.monotonic()
            try:
                with opener.open(req, timeout=self.timeout_s) as resp:
                    status = getattr(resp, "status", 200)
                    mode = "ab" if (existing > 0 and status == 206) else "wb"
                    with part.open(mode) as fh:
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            fh.write(chunk)
                part.replace(target)
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.proxy_manager.report_success(node.name, elapsed_ms)
                return {
                    "ok": True,
                    "path": str(target),
                    "bytes": target.stat().st_size,
                    "attempts": attempt,
                    "proxy": node.name,
                    "resumed_from": existing,
                }
            except urllib.error.HTTPError as exc:
                if exc.code in {401, 403, 429}:
                    raise RuntimeError(f"素材来源限制访问 (HTTP {exc.code})，不会通过切换代理重试") from exc
                last_err = str(exc)
                self.proxy_manager.report_failure(node.name, last_err)
            except Exception as exc:
                last_err = str(exc)
                self.proxy_manager.report_failure(node.name, last_err)
                if attempt < self.max_retries:
                    time.sleep(min(0.5 * (2 ** (attempt - 1)), 4.0))
        raise RuntimeError(f"下载失败（重试 {self.max_retries} 次）: {last_err}")


@dataclass
class RegisteredProvider:
    name: str
    kind: str  # image | video | music | sfx | llm | upscale
    handler: Callable[[str, int, str | None], list[dict[str, Any]]]
    priority: int = 100
    is_backup: bool = False
    license_hint: str = "open"
    breaker: CircuitBreaker = field(default_factory=CircuitBreaker)
    limiter: RateLimiter = field(default_factory=RateLimiter)


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, list[RegisteredProvider]] = {}

    def register(self, provider: RegisteredProvider) -> None:
        bucket = self._providers.setdefault(provider.kind, [])
        bucket[:] = [p for p in bucket if p.name != provider.name]
        bucket.append(provider)
        bucket.sort(key=lambda p: (p.is_backup, p.priority, p.name))

    def get_chain(self, kind: str) -> list[RegisteredProvider]:
        return list(self._providers.get(kind, []))

    def list_all(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for kind, items in self._providers.items():
            out[kind] = [
                {
                    "name": p.name,
                    "priority": p.priority,
                    "is_backup": p.is_backup,
                    "license_hint": p.license_hint,
                    "circuit_breaker": p.breaker.snapshot(),
                }
                for p in items
            ]
        return out


class ProviderRouter:
    """统一路由、故障转移与显式降级追踪器。"""

    def __init__(
        self,
        registry: ProviderRegistry,
        proxy_manager: ProxyManager | None = None,
        health: ProviderHealthMonitor | None = None,
        cache: CacheManager | None = None,
    ) -> None:
        self.registry = registry
        self.proxy_manager = proxy_manager or ProxyManager()
        self.health = health or ProviderHealthMonitor()
        self.cache = cache or CacheManager()

    def search(self, kind: str, query: str, *, limit: int = 8, use_cache: bool = True, allowed_providers: list[str] | None = None) -> dict[str, Any]:
        chain = self.registry.get_chain(kind)
        if allowed_providers is not None:
            unknown = set(allowed_providers) - {p.name for p in chain}
            if unknown:
                raise ValueError(f"无效的 {kind} 来源: {sorted(unknown)}")
            chain = [p for p in chain if p.name in allowed_providers]
        cache_key = f"search-v3:{kind}:{query.strip().lower()}:{limit}:{sorted(p.name for p in chain)}"
        if use_cache:
            cached = self.cache.get(cache_key)
            if cached is not None:
                return {**cached, "cache_hit": True}

        if not chain:
            return {
                "ok": False,
                "kind": kind,
                "query": query,
                "items": [],
                "provider_used": None,
                "degraded": True,
                "degradation_reason": f"未注册 {kind} 类型的搜索 Provider",
                "attempts": [],
                "cache_hit": False,
            }

        attempts: list[dict[str, Any]] = []
        primary_name = chain[0].name
        translated = None

        for idx, prov in enumerate(chain):
            if not prov.breaker.allow_request():
                attempts.append({"provider": prov.name, "skipped": True, "reason": "circuit_open"})
                continue
            if not prov.limiter.acquire(blocking=False):
                attempts.append({"provider": prov.name, "skipped": True, "reason": "rate_limited"})
                continue

            node = self.proxy_manager.pick()
            t0 = time.monotonic()
            try:
                items = prov.handler(query, limit, node.url)
                attempts.append({"provider": prov.name, "query": query, "network": "connected", "request": "success", "status": "candidates" if items else "empty", "count": len(items)})
                # Open catalogues often index English metadata only. Keep the user's
                # source restriction and expose the translated query in the evidence.
                if not items and prov.name.startswith(("openverse_", "wikimedia_")) and any("\u4e00" <= c <= "\u9fff" for c in query):
                    if translated is None:
                        try:
                            translated = translate_media_query(query)
                        except Exception as exc:
                            translated = ""
                            attempts.append({"stage": "query_translation", "status": "failed", "error": str(exc)[:200]})
                    if translated:
                        items = prov.handler(translated, limit, node.url)
                        attempts.append({"provider": prov.name, "query": translated, "query_origin": "translated", "status": "candidates" if items else "empty", "count": len(items)})
                latency_ms = (time.monotonic() - t0) * 1000.0
                prov.breaker.record_success()
                self.health.record_success(prov.name, latency_ms)
                self.proxy_manager.report_success(node.name, latency_ms)
                usable = []
                rejected = []
                for item in items:
                    if not isinstance(item, dict) or not str(item.get("url") or "").strip():
                        rejected.append("missing_url")
                        continue
                    reason = next((k for k in ("relevant", "preview_available", "download_available", "license_applicable") if item.get(k) is False), None)
                    if reason:
                        rejected.append(reason)
                        continue
                    item["verification"] = {"relevance": "provider_ranked", "preview": "unverified", "download": "unverified", "rights": "user_review_required"}
                    usable.append(item)
                items = usable
                if rejected:
                    attempts.append({"provider": prov.name, "status": "rejected_candidates", "reasons": rejected})
                if not items:
                    attempts.append({"provider": prov.name, "ok": True, "status": "empty", "count": 0})
                    continue
                degraded = idx > 0 or prov.is_backup
                result = {
                    "ok": True,
                    "kind": kind,
                    "query": query,
                    "items": items[:limit],
                    "provider_used": prov.name,
                    "primary_provider": primary_name,
                    "proxy_used": node.name,
                    "latency_ms": round(latency_ms, 2),
                    "degraded": degraded,
                    "degradation_reason": (
                        f"主链路 {primary_name} 无有效结果，已使用允许的备用源 {prov.name}" if degraded else ""
                    ),
                    "attempts": attempts + [{"provider": prov.name, "ok": True, "count": len(items)}],
                    "cache_hit": False,
                }
                if use_cache and items:
                    self.cache.set(cache_key, result)
                return result
            except Exception as exc:
                err = str(exc)[:300]
                prov.breaker.record_failure()
                self.health.record_failure(prov.name, err)
                self.proxy_manager.report_failure(node.name, err)
                attempts.append({"provider": prov.name, "ok": False, "error": err, "proxy": node.name})

        return {
            "ok": False,
            "kind": kind,
            "query": query,
            "items": [],
            "provider_used": None,
            "primary_provider": primary_name,
            "degraded": True,
            "degradation_reason": "全部允许来源均无有效结果，请查看各来源的空结果或错误记录",
            "attempts": attempts,
            "cache_hit": False,
        }


def translate_media_query(query: str) -> str:
    """Translate search terms through the configured director endpoint, with provenance."""
    from storyvision.core.models import llm
    result = llm._chat([
        {"role": "system", "content": 'Translate the supplied media search terms into concise English keywords. Preserve names and intent. Return JSON {"query":"..."} only.'},
        {"role": "user", "content": query},
    ], **llm.llm_settings(), max_tokens=150, timeout_s=15, temperature=0)
    translated = str(llm._extract_json(result).get("query") or "").strip()
    if not translated or len(translated) > 250:
        raise ValueError("搜索词翻译无效")
    return translated


def _http_get_json(url: str, proxy_url: str | None, timeout: float = 10.0) -> Any:
    handlers: list[Any] = [urllib.request.ProxyHandler({})]
    if proxy_url:
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers={"User-Agent": "StoryVision/11.4 (open-media-search)"})
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _search_wikimedia(query: str, limit: int, proxy_url: str | None, *, media_type: str = "image") -> list[dict[str, Any]]:
    filetype = {"image": "bitmap", "video": "video", "music": "audio"}[media_type]
    q = urllib.parse.quote(f"{query} filetype:{filetype}")
    url = (
        "https://commons.wikimedia.org/w/api.php?action=query&format=json"
        f"&generator=search&gsrnamespace=6&gsrsearch={q}&gsrlimit={max(1, min(limit * 4, 50))}"
        "&prop=imageinfo&iiprop=url|mime|size|extmetadata&iiurlwidth=400"
    )
    data = _http_get_json(url, proxy_url)
    pages = (data.get("query") or {}).get("pages") or {}
    out: list[dict[str, Any]] = []
    for p in pages.values():
        infos = p.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        mime = str(info.get("mime") or "")
        if media_type == "image" and not mime.startswith("image/"):
            continue
        if media_type == "video" and not mime.startswith("video/"):
            continue
        if media_type == "music" and not mime.startswith("audio/"):
            continue
        meta = info.get("extmetadata") or {}
        lic = (meta.get("LicenseShortName") or {}).get("value") or "Wikimedia Commons"
        out.append({
            "title": p.get("title", "").replace("File:", ""),
            "url": info.get("url", ""),
            "page_url": info.get("descriptionurl", ""),
            "mime": mime,
            "thumbnail": info.get("thumburl", ""),
            "creator": (meta.get("Artist") or {}).get("value", ""),
            "duration": info.get("duration"),
            "width": info.get("width", 0),
            "height": info.get("height", 0),
            "license": lic,
            "license_url": (meta.get("LicenseUrl") or {}).get("value", ""),
            "provider": "wikimedia_commons",
        })
    return out[:limit]


def _search_openverse(query: str, limit: int, proxy_url: str | None, *, endpoint: str = "images") -> list[dict[str, Any]]:
    q = urllib.parse.quote(query)
    url = f"https://api.openverse.org/v1/{endpoint}/?q={q}&page_size={max(1, min(limit, 20))}"
    data = _http_get_json(url, proxy_url)
    out: list[dict[str, Any]] = []
    for item in data.get("results") or []:
        out.append({
            "title": item.get("title") or query,
            "url": item.get("url") or "",
            "thumbnail": item.get("thumbnail") or "",
            "page_url": item.get("foreign_landing_url") or "",
            "license": item.get("license") or "CC",
            "license_url": item.get("license_url") or "",
            "creator": item.get("creator") or "",
            "duration": item.get("duration"),
            "width": item.get("width"),
            "height": item.get("height"),
            "provider": f"openverse_{endpoint}",
        })
    return out[:limit]


def _search_local_library(query: str, limit: int, _proxy_url: str | None, *, exts: tuple[str, ...]) -> list[dict[str, Any]]:
    """本地已授权素材/配乐兜底扫描（不依赖外网，明确标注 is_backup=True）。"""
    roots = [Path(os.environ.get("STORYVISION_WEB_DIR", "./artifacts/web")) / "_authorized_library"]
    tokens = [t.lower() for t in query.split() if t.strip()]
    hits: list[dict[str, Any]] = []
    for root in roots:
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            if len(hits) >= limit:
                break
            if not p.is_file() or p.suffix.lower() not in exts:
                continue
            name_low = p.name.lower()
            if not tokens or any(tok in name_low for tok in tokens):
                hits.append({
                    "title": p.name,
                    "url": str(p),
                    "license": "local-library",
                    "provider": "local_library_backup",
                })
    return hits[:limit]


def build_default_router() -> ProviderRouter:
    reg = ProviderRegistry()
    # 图像主备链路：Openverse -> Wikimedia Commons -> 本地素材库
    reg.register(RegisteredProvider(
        name="openverse_images", kind="image", priority=10, license_hint="CC/Open",
        handler=lambda q, lim, px: _search_openverse(q, lim, px, endpoint="images"),
    ))
    reg.register(RegisteredProvider(
        name="wikimedia_images", kind="image", priority=20, is_backup=True, license_hint="Wikimedia CC",
        handler=lambda q, lim, px: _search_wikimedia(q, lim, px, media_type="image"),
    ))
    reg.register(RegisteredProvider(
        name="local_images_backup", kind="image", priority=90, is_backup=True, license_hint="local",
        handler=lambda q, lim, px: _search_local_library(q, lim, px, exts=(".png", ".jpg", ".jpeg", ".webp")),
    ))
    # 视频主备链路：Wikimedia Commons -> 本地视频素材库
    reg.register(RegisteredProvider(
        name="wikimedia_videos", kind="video", priority=10, license_hint="Wikimedia CC",
        handler=lambda q, lim, px: _search_wikimedia(q, lim, px, media_type="video"),
    ))
    reg.register(RegisteredProvider(
        name="local_videos_backup", kind="video", priority=90, is_backup=True, license_hint="local",
        handler=lambda q, lim, px: _search_local_library(q, lim, px, exts=(".mp4", ".mov", ".webm")),
    ))
    # 配乐/音效主备链路：Openverse Audio -> Wikimedia Audio -> 本地配乐库
    reg.register(RegisteredProvider(
        name="openverse_audio", kind="music", priority=10, license_hint="CC/Open",
        handler=lambda q, lim, px: _search_openverse(q, lim, px, endpoint="audio"),
    ))
    reg.register(RegisteredProvider(
        name="wikimedia_audio", kind="music", priority=20, is_backup=True, license_hint="Wikimedia CC",
        handler=lambda q, lim, px: _search_wikimedia(q, lim, px, media_type="music"),
    ))
    reg.register(RegisteredProvider(
        name="local_audio_backup", kind="music", priority=90, is_backup=True, license_hint="local",
        handler=lambda q, lim, px: _search_local_library(q, lim, px, exts=(".mp3", ".wav", ".ogg", ".flac")),
    ))
    return ProviderRouter(registry=reg)


DEGRADATION_POLICIES: dict[str, dict[str, str]] = {
    "director_llm": {"primary": "LLM Relay (8899)", "fallback": "结构化规则/模板导演规划", "visibility": "响应体显式标注 degraded=true"},
    "image_generation": {"primary": "ComfyUI SDXL 1.0 + ControlNet", "fallback": "Tela 关键帧生成", "visibility": "记录降级原因与实际模型名"},
    "video_generation": {"primary": "Tela 0.5.4 MiniMax H3 Ref2VA INT4 + Pika H3 Flex", "fallback": "绝不静默切回旧模型，须显式声明当前引擎", "visibility": "manifest 记录 engine_id 与 checkpoint"},
    "asset_search": {"primary": "Openverse / Wikimedia Commons (via ProxyManager)", "fallback": "独立备用源 -> 本地已授权素材库", "visibility": "degraded + attempts 全量返回"},
    "music_search": {"primary": "Openverse Audio / Wikimedia Audio", "fallback": "本地配乐库", "visibility": "degraded + attempts 全量返回"},
    "upscale": {"primary": "Spandrel 分风格 AI 超分（分块推理）", "fallback": "CPU 分块或显式报错，绝不将 Lanczos 冒充 AI 超分", "visibility": "resolution_trace.json 记录真实方法"},
    "encoding": {"primary": "FFmpeg libx264/libx265 BT.709 CRF 16-18", "fallback": "软件编码标准档", "visibility": "ffprobe 复核流信息"},
    "quality_evaluation": {"primary": "FFprobe + OpenCV + OpticalFlow + CLIP/DINOv2(CPU)", "fallback": "纯客观技术指标并标注缺失代理指标", "visibility": "明确区分客观/代理/人工评价"},
    "task_queue": {"primary": "SQLite WAL 持久化 TaskStore + 后台 Worker", "fallback": "断点续跑恢复未完成阶段", "visibility": "tasks.db 状态持久化"},
    "realtime_comm": {"primary": "SSE (/api/sessions/{id}/events)", "fallback": "前端有限频轮询并显示连接状态", "visibility": "工作台顶部实时状态徽章"},
}

_DEFAULT_ROUTER: ProviderRouter | None = None
_ROUTER_LOCK = threading.Lock()


def get_resilience_router() -> ProviderRouter:
    global _DEFAULT_ROUTER
    with _ROUTER_LOCK:
        if _DEFAULT_ROUTER is None:
            _DEFAULT_ROUTER = build_default_router()
        return _DEFAULT_ROUTER
