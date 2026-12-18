"""Startup anti-crawl guard for the novel crawler.

The guard runs as a lightweight daemon thread when StoryVision starts.  It:

1. probes a small set of representative novel sources through go-novel-dl and
   records a policy signature per source (ok / empty / 403 / timeout / TLS ...);
2. checks whether go-novel-dl has a newer upstream release;
3. when a signature changes or the crawler starts failing, automatically
   upgrades the helper binary if possible, restarts it with fresh sessions,
   clears adapter caches, retries the probes and quarantines sources that are
   still blocked so searches keep working through healthy sources.

State is persisted at ``artifacts/web/_crawler/policy/guard_state.json`` and is
exposed to the workbench through ``/api/crawler/guard/status``.
"""
from __future__ import annotations

import os
import re
import shutil
import tarfile
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

from .base import UA, atomic_write_json, clean_text, crawler_root, local_session, read_json
from .runtime import jobs
from .tools import (
    TOOLS, ensure_tool, restart_tool, tool_base, tool_binary, tool_port, tool_status,
)

PROBE_SITES: tuple[tuple[str, str], ...] = (
    ("qidian", "诡秘之主"),
    ("fanqienovel", "诡秘之主"),
    ("qqreader", "诡秘之主"),
    ("shuhaige", "诡秘之主"),
    ("ixdzs8", "现代版聊斋志异"),
)
_CHALLENGE_RE = re.compile(
    r"(?:403|412|429|forbidden|too many requests|captcha|验证码|cloudflare|just a moment|"
    r"access denied|人机验证|安全验证|访问频繁|tls handshake timeout|context deadline exceeded|"
    r"\beof\b|challenge|请先登录|login required)",
    re.I,
)
_lock = threading.RLock()
_run_lock = threading.Lock()
_state: dict[str, Any] = {}
_thread: threading.Thread | None = None
_check_thread: threading.Thread | None = None
_loaded = False


def _state_path() -> Path:
    folder = crawler_root() / "policy"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "guard_state.json"


def _load() -> dict[str, Any]:
    global _loaded, _state
    with _lock:
        if _loaded and _state:
            return _state
        disk = read_json(_state_path()) or {}
        _state = disk if isinstance(disk, dict) else {}
        _state.setdefault("checks", 0)
        _state.setdefault("policy_version", 1)
        _state.setdefault("sources", {})
        _state.setdefault("quarantined", [])
        _state.setdefault("events", [])
        _state.setdefault("status", "starting")
        _loaded = True
        return _state


def _persist() -> None:
    with _lock:
        payload = dict(_state)
        payload["events"] = (payload.get("events") or [])[-40:]
    try:
        atomic_write_json(_state_path(), payload)
    except OSError:
        pass


def _event(kind: str, message: str, **extra: Any) -> None:
    with _lock:
        _state.setdefault("events", []).append({
            "at": time.time(), "kind": kind, "message": message[:500], **extra,
        })
        _state["events"] = _state["events"][-40:]


def _public(status: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in status.items() if not k.startswith("_")}
    out["checking"] = bool(_run_lock.locked())
    return out


def status() -> dict[str, Any]:
    state = _load()
    with _lock:
        out = _public(dict(state))
    try:
        out["tool"] = tool_status().get("novel")
        out["interval_s"] = _interval()
        out["thread_alive"] = bool(_thread and _thread.is_alive())
    except Exception:
        pass
    return out


def quarantined_sites() -> list[str]:
    state = _load()
    with _lock:
        return [str(s) for s in (state.get("quarantined") or []) if s]


def _interval() -> float:
    try:
        return max(60.0, float(os.environ.get("STORYVISION_CRAWLER_MONITOR_INTERVAL", "1800")))
    except (TypeError, ValueError):
        return 1800.0


def _initial_delay() -> float:
    try:
        return max(0.0, float(os.environ.get("STORYVISION_CRAWLER_MONITOR_DELAY", "3")))
    except (TypeError, ValueError):
        return 3.0


def _error_kind(message: str) -> str:
    low = (message or "").lower()
    for key in ("403", "412", "429"):
        if key in low:
            return key
    if "timeout" in low or "deadline exceeded" in low:
        return "timeout"
    if "tls" in low or "ssl" in low:
        return "tls"
    if "eof" in low:
        return "eof"
    if "captcha" in low or "验证码" in low or "challenge" in low or "安全验证" in low:
        return "challenge"
    if "login" in low or "登录" in low:
        return "login"
    if "404" in low:
        return "404"
    if "500" in low or "502" in low or "503" in low or "504" in low:
        return "server"
    return "error"


def _probe_site(site: str, keyword: str) -> dict[str, Any]:
    started = time.time()
    base = tool_base("novel")
    try:
        ensure_tool("novel")
        response = local_session().post(
            base + "/api/search",
            json={"keyword": keyword, "sites": [site], "limit": 1, "page": 1, "page_size": 1},
            timeout=20,
        )
    except Exception as exc:  # noqa: BLE001
        kind = _error_kind(str(exc))
        return {"site": site, "ok": False, "signature": kind, "error": clean_text(str(exc), 180),
                "count": 0, "latency_s": round(time.time() - started, 2), "at": time.time()}
    latency = round(time.time() - started, 2)
    if response.status_code != 200:
        msg = f"HTTP {response.status_code}: {response.text[:160]}"
        return {"site": site, "ok": False, "signature": _error_kind(msg), "error": clean_text(msg, 180),
                "count": 0, "latency_s": latency, "at": time.time()}
    try:
        payload = response.json()
    except ValueError:
        return {"site": site, "ok": False, "signature": "parse", "error": "返回非 JSON 响应",
                "count": 0, "latency_s": latency, "at": time.time()}
    rows = payload.get("results") or []
    warnings = payload.get("warnings") or []
    if warnings:
        raw = warnings[0]
        msg = (f"{raw.get('site', site)}: {raw.get('error') or raw.get('message') or raw}"
               if isinstance(raw, dict) else str(raw))
        msg = clean_text(re.sub(r"<[^>]+>", " ", msg), 180)
        return {"site": site, "ok": False, "signature": _error_kind(msg), "error": msg,
                "count": len(rows), "latency_s": latency, "at": time.time()}
    if not rows:
        return {"site": site, "ok": False, "signature": "empty", "error": "搜索返回空结果",
                "count": 0, "latency_s": latency, "at": time.time()}
    return {"site": site, "ok": True, "signature": "ok", "error": "",
            "count": len(rows), "latency_s": latency, "at": time.time()}


def _version_info() -> dict[str, Any]:
    try:
        response = local_session().get(tool_base("novel") + "/api/version", timeout=8)
        if response.status_code == 200:
            return response.json()
    except Exception:
        pass
    return {}


def _check_upstream() -> dict[str, Any]:
    current = ""
    latest = ""
    comparison = 0
    mirrors: list[dict] = []
    error = ""
    try:
        info = _version_info()
        current = str(info.get("current") or "")
        mirrors = info.get("mirrors") or []
    except Exception:
        pass
    try:
        ensure_tool("novel")
        response = local_session().post(tool_base("novel") + "/api/version/check", json={}, timeout=25)
        if response.status_code == 200:
            payload = response.json()
            current = str(payload.get("current") or current)
            latest = str(payload.get("latest") or "")
            comparison = int(payload.get("comparison") or 0)
            published_at = str(payload.get("published_at") or "")
        else:
            published_at = ""
            error = f"版本检查 HTTP {response.status_code}"
    except Exception as exc:  # noqa: BLE001
        published_at = ""
        error = clean_text(str(exc), 160)
    return {
        "current": current, "latest": latest, "comparison": comparison,
        "newer": comparison > 0, "mirrors": mirrors, "published_at": published_at,
        "error": error, "checked_at": time.time(),
    }


def _mirror_urls(url: str, mirrors: list[dict]) -> list[str]:
    out = [url]
    for row in mirrors or []:
        if not isinstance(row, dict):
            continue
        prefix = str(row.get("prefix") or "").strip()
        if prefix and prefix not in out:
            out.append(prefix.rstrip("/") + "/" + url)
    # Public GitHub proxies commonly available in mainland networks.
    for prefix in ("https://gh-proxy.com/", "https://ghfast.top/", "https://ghproxy.net/"):
        candidate = prefix + url
        if candidate not in out:
            out.append(candidate)
    return out


def _auto_upgrade_novel(upstream: dict[str, Any]) -> dict[str, Any]:
    """Download and install a newer go-novel-dl release, with a backup."""
    current = str(upstream.get("current") or "")
    latest = str(upstream.get("latest") or "")
    result: dict[str, Any] = {"attempted": False, "upgraded": False, "from": current, "to": latest,
                              "backup": "", "error": ""}
    if not latest or upstream.get("comparison", 0) <= 0:
        return result
    result["attempted"] = True
    asset = "go-novel-dl_linux_amd64.tar.gz"
    url = f"https://github.com/guohuiyuan/go-novel-dl/releases/download/v{latest}/{asset}"
    binary = tool_binary("novel")
    tmpdir = Path(tempfile.mkdtemp(prefix="sv-novel-upgrade-"))
    archive = tmpdir / asset
    errors: list[str] = []
    try:
        downloaded = False
        for candidate in _mirror_urls(url, upstream.get("mirrors") or []):
            try:
                with external_get_stream(candidate) as response:
                    response.raise_for_status()
                    with archive.open("wb") as handle:
                        for chunk in response.iter_content(1 << 20):
                            if chunk:
                                handle.write(chunk)
                if archive.stat().st_size > 1_000_000:
                    downloaded = True
                    result["mirror"] = candidate
                    break
                errors.append(f"安装包过小：{candidate}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{candidate}: {str(exc)[:100]}")
        if not downloaded:
            result["error"] = "；".join(errors[:2]) or "无法下载更新包"
            return result
        extracted = tmpdir / "novel-dl"
        with tarfile.open(archive, "r:gz") as tar:
            member = next(
                (m for m in tar.getmembers()
                 if m.isfile() and Path(m.name).name == "novel-dl" and m.size > 1_000_000),
                None,
            )
            if member is None:
                result["error"] = "更新包中缺少 novel-dl 可执行文件"
                return result
            member.name = "novel-dl"
            tar.extract(member, path=tmpdir, filter="data")
        if not extracted.is_file() or extracted.stat().st_size < 1_000_000:
            result["error"] = "更新包解压失败"
            return result
        extracted.chmod(0o755)
        binary.parent.mkdir(parents=True, exist_ok=True)
        backup_dir = crawler_root() / "policy" / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"{binary.name}.{current or 'old'}.{int(time.time())}.bak"
        if binary.exists():
            shutil.copy2(binary, backup)
            result["backup"] = str(backup)
        staged = binary.with_suffix(binary.suffix + ".new")
        shutil.copy2(extracted, staged)
        os.replace(staged, binary)
        result["upgraded"] = True
        result["size_bytes"] = binary.stat().st_size
        return result
    except Exception as exc:  # noqa: BLE001
        result["error"] = clean_text(str(exc), 200)
        return result
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


class external_get_stream:
    """Streaming GET using the same browser-like headers as the crawler."""

    def __init__(self, url: str):
        self.url = url
        self._response: requests.Response | None = None

    def __enter__(self) -> requests.Response:
        self._response = local_session().get(
            self.url, stream=True, timeout=(10, 180),
            headers={"User-Agent": UA, "Accept": "application/octet-stream,*/*"},
        )
        return self._response

    def __exit__(self, *_exc: Any) -> None:
        if self._response is not None:
            self._response.close()


def _remediate(reasons: list[str], failed_sites: list[str]) -> dict[str, Any]:
    started = time.time()
    actions: list[str] = []
    errors: list[str] = []
    restart_deferred = jobs.active_count() > 0
    with _lock:
        upstream = dict(_state.get("upstream") or {})
        old_quarantine = set(_state.get("quarantined") or [])
    upgrade: dict[str, Any] = {"attempted": False, "upgraded": False}
    if not restart_deferred:
        if upstream.get("newer"):
            try:
                upgrade = _auto_upgrade_novel(upstream)
                if upgrade.get("upgraded"):
                    actions.append(
                        f"已将 go-novel-dl 从 v{upgrade.get('from')} 自动升级到 v{upgrade.get('to')}（旧版已备份）"
                    )
                elif upgrade.get("error"):
                    errors.append("自动升级失败：" + str(upgrade["error"])[:160])
            except Exception as exc:  # noqa: BLE001
                errors.append("自动升级异常：" + str(exc)[:160])
        try:
            restart_tool("novel")
            actions.append("已重启小说爬虫助手并刷新会话/Cookie/请求头")
        except Exception as exc:  # noqa: BLE001
            errors.append("重启小说爬虫助手失败：" + str(exc)[:160])
        try:
            from . import novels as novel_adapter

            novel_adapter.reset_caches()
            actions.append("已清空小说元数据与详情缓存")
        except Exception:
            pass
    else:
        actions.append("检测到爬虫任务正在运行，重启与升级已延后到任务完成后的下一次巡检")

    # Retry the failed probes after remediation; quarantine sources that are
    # still blocked so new searches immediately route around them.
    retry_results: list[dict[str, Any]] = []
    if not restart_deferred:
        for site, keyword in PROBE_SITES:
            if site in failed_sites:
                retry_results.append(_probe_site(site, keyword))
    recovered = [row["site"] for row in retry_results if row.get("ok")]
    still_failed = [row["site"] for row in retry_results if not row.get("ok")]
    new_quarantine = set(old_quarantine)
    for site in recovered:
        new_quarantine.discard(site)
    for site in still_failed:
        new_quarantine.add(site)
    if recovered:
        actions.append("复测恢复：" + "、".join(recovered))
    if still_failed:
        actions.append("复测仍失败，已临时切换其他书源绕过：" + "、".join(still_failed))
        errors.append("以下书源反爬仍拦截请求，已隔离：" + "、".join(still_failed))
    result = {
        "at": started, "elapsed_s": round(time.time() - started, 2),
        "reasons": reasons, "actions": actions, "errors": errors[:4],
        "upgrade": upgrade, "failed_sites": failed_sites, "recovered": recovered,
        "still_failed": still_failed, "deferred": restart_deferred,
        "retry": retry_results,
    }
    with _lock:
        _state["quarantined"] = sorted(new_quarantine)
    return result


def check_once(*, manual: bool = False, remediate: bool = True) -> dict[str, Any]:
    global _state
    if not _run_lock.acquire(blocking=False):
        return {"ok": False, "busy": True, "message": "反爬巡检正在进行中"}
    try:
        state = _load()
        previous = {k: dict(v) for k, v in (state.get("sources") or {}).items() if isinstance(v, dict)}
        now = time.time()
        with _lock:
            _state["status"] = "checking"
            _state["last_check_started"] = now
        # Probe representative sources concurrently; each source yields a
        # small policy signature used to detect anti-crawl changes.
        current: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=5, thread_name_prefix="novel-guard") as pool:
            futures = {pool.submit(_probe_site, site, keyword): site for site, keyword in PROBE_SITES}
            for future in as_completed(futures):
                site = futures[future]
                try:
                    current[site] = future.result()
                except Exception as exc:  # noqa: BLE001
                    current[site] = {"site": site, "ok": False, "signature": "exception",
                                     "error": str(exc)[:180], "count": 0, "at": time.time()}
        upstream = _check_upstream()
        changes: list[dict[str, Any]] = []
        for site, row in current.items():
            prev = previous.get(site) or {}
            prev_sig = prev.get("signature")
            row["fail_count"] = int(prev.get("fail_count") or 0) + 1 if not row.get("ok") else 0
            row["previous_signature"] = prev_sig
            if prev and prev_sig != row.get("signature"):
                row["policy_changed"] = True
                if prev_sig == "ok" or row.get("signature") in {
                    "403", "412", "429", "captcha", "challenge", "timeout", "tls", "eof", "parse", "login",
                }:
                    changes.append({
                        "site": site, "from": prev_sig, "to": row.get("signature"),
                        "error": row.get("error", ""),
                    })
            else:
                row["policy_changed"] = False
        failed = [site for site, row in current.items() if not row.get("ok")]
        first_run = not previous
        with _lock:
            first_run = first_run or not state.get("last_check")
            _state["checks"] = int(state.get("checks") or 0) + 1
            _state["sources"] = current
            _state["upstream"] = upstream
            _state["last_check"] = time.time()
            _state["last_check_manual"] = bool(manual)
            _state["tool_versions"] = {
                key: {"installed": bool(row.get("installed")), "version": row.get("version"),
                      "running": bool(row.get("running"))}
                for key, row in (tool_status() or {}).items()
            }
        reasons: list[str] = []
        severe_change = any(
            change.get("to") in {"403", "412", "429", "captcha", "challenge", "login", "parse"}
            for change in changes
        )
        repeat_fail = any(int((current.get(site) or {}).get("fail_count") or 0) >= 2 for site in failed)
        if changes and (severe_change or repeat_fail or len(failed) >= 2):
            reasons.append("检测到书源反爬策略变化：" + "；".join(
                f"{c['site']} {c['from']}→{c['to']}" for c in changes[:4]
            ))
        if not first_run and failed and (len(failed) >= 2 or repeat_fail):
            reasons.append("小说搜索探针异常：" + "、".join(failed[:5]))
        if upstream.get("newer"):
            reasons.append(
                f"go-novel-dl 上游有新版 v{upstream.get('latest')}（当前 v{upstream.get('current')}）"
            )
        if not first_run and changes:
            with _lock:
                _state["policy_version"] = int(_state.get("policy_version") or 1) + 1
            _event("policy_change", reasons[0], changes=changes)
        remediation = None
        if reasons and remediate:
            with _lock:
                _state["status"] = "remediating"
            remediation = _remediate(reasons, sorted(set(failed + [c["site"] for c in changes])))
            if not remediation.get("deferred"):
                # Reflect successful/failed retries immediately in source state.
                with _lock:
                    for row in remediation.get("retry") or []:
                        site = row.get("site")
                        if site in current:
                            row["previous_signature"] = current[site].get("signature")
                            current[site] = row
                    failed = [site for site, row in current.items() if not row.get("ok")]
            _event("remediation", "；".join(remediation.get("actions") or []) or "已执行自动整改",
                   result={k: remediation.get(k) for k in ("upgrade", "recovered", "still_failed", "errors")})
        elif not first_run and failed and not reasons:
            # One stale source failing is not a policy change; keep search
            # healthy by quarantining it temporarily.
            with _lock:
                _state["quarantined"] = sorted(set(_state.get("quarantined") or []) | set(failed))
        with _lock:
            if remediation and remediation.get("deferred"):
                _state["status"] = "degraded"
            elif failed:
                _state["status"] = "degraded" if not remediation or remediation.get("still_failed") else "ok"
            else:
                _state["status"] = "ok"
            _state["last_remediation"] = remediation
            _state["last_error"] = (
                "；".join(remediation.get("errors") or []) if remediation else
                ("；".join(row.get("error", "") for row in current.values() if row.get("error"))[:400])
            )
            _state["quarantined"] = [s for s in (_state.get("quarantined") or [])
                                     if any((current.get(site) or {}).get("ok") is False for site in [s])]
            _state["last_result"] = {
                "reasons": reasons, "changes": changes, "failed": failed,
                "upstream_newer": bool(upstream.get("newer")),
                "first_run": first_run,
            }
        _persist()
        return _public(dict(_state))
    finally:
        _run_lock.release()


def trigger_check(*, manual: bool = True) -> bool:
    """Start a background check; returns False if one is already running."""
    global _check_thread
    if _run_lock.locked():
        return False

    def run() -> None:
        try:
            check_once(manual=manual, remediate=True)
        except Exception as exc:  # noqa: BLE001
            _event("error", "反爬巡检异常：" + str(exc)[:300])
            with _lock:
                _state["status"] = "degraded"
                _state["last_error"] = str(exc)[:300]
            _persist()

    _check_thread = threading.Thread(target=run, daemon=True, name="novel-guard-check")
    _check_thread.start()
    return True


def _loop() -> None:
    time.sleep(_initial_delay())
    while True:
        if os.environ.get("STORYVISION_CRAWLER_MONITOR_PAUSE") == "1":
            time.sleep(60)
            continue
        try:
            if not _run_lock.locked():
                check_once(manual=False, remediate=True)
        except Exception as exc:  # noqa: BLE001
            _event("error", "后台反爬巡检失败：" + str(exc)[:300])
            with _lock:
                _state["status"] = "degraded"
                _state["last_error"] = str(exc)[:300]
            _persist()
        time.sleep(_interval())


def start_guard() -> bool:
    """Idempotently install the startup daemon thread."""
    global _thread
    if os.environ.get("STORYVISION_DISABLE_CRAWLER_MONITOR", "").strip().lower() in {"1", "true", "yes"}:
        return False
    with _lock:
        if _thread and _thread.is_alive():
            return False
        _load()
        _thread = threading.Thread(target=_loop, daemon=True, name="novel-crawler-guard")
        _thread.start()
    return True
