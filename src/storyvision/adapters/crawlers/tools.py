"""Manage the pinned third-party crawler binaries used by StoryVision.

The project intentionally reuses two mature Go tools rather than re-implementing
site-specific scraping:

* ``go-music-dl``  https://github.com/guohuiyuan/go-music-dl  (NetEase/QQ/Soda/Bilibili/...)
* ``go-novel-dl``  https://github.com/guohuiyuan/go-novel-dl  (Qidian/QQ阅读/番茄/笔趣阁/...)

Both expose a local Web API.  We start them lazily on loopback ports and talk
JSON/HTML to them; no browser, cookie jar or account is required for the
default public endpoints.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import requests

from .base import CrawlerError, crawler_root, local_session, repo_root

TOOLS: dict[str, dict[str, Any]] = {
    "music": {
        "title": "go-music-dl",
        "binary": "music-dl",
        "env_bin": "STORYVISION_MUSIC_DL_BIN",
        "env_port": "STORYVISION_MUSIC_DL_PORT",
        "port": 18765,
        "base": "/music",
        "health": "/music/healthz",
        "version": "v1.1.10",
        "url": "https://github.com/guohuiyuan/go-music-dl/releases/download/v1.1.10/go-music-dl_linux_amd64.tar.gz",
        "sha256": "2b00e5b962401ca453096b40da15d9fec62d7ad284a298add559882bdd8d4bf1",
        "data_dir": "musicdl",
        "args": lambda port: ["web", "--no-browser", "-p", str(port)],
    },
    "novel": {
        "title": "go-novel-dl",
        "binary": "novel-dl",
        "env_bin": "STORYVISION_NOVEL_DL_BIN",
        "env_port": "STORYVISION_NOVEL_DL_PORT",
        "port": 18766,
        "base": "/novel",
        "health": "/novel/healthz",
        "version": "v1.0.24",
        "url": "https://github.com/guohuiyuan/go-novel-dl/releases/download/v1.0.24/go-novel-dl_linux_amd64.tar.gz",
        "sha256": "c7f4d5f73c248d5e0414510fb42f7a4a4dd8bc1dc153142092207ac02eb6f95f",
        "data_dir": "noveldl",
        "args": lambda port: ["web", "--no-browser", "-p", str(port)],
    },
}

_lock = threading.RLock()
_procs: dict[str, subprocess.Popen] = {}
_log_handles: list[Any] = []


def tool_port(name: str) -> int:
    spec = TOOLS[name]
    try:
        return int(os.environ.get(spec["env_port"], spec["port"]))
    except (TypeError, ValueError):
        return int(spec["port"])


def tool_base(name: str) -> str:
    spec = TOOLS[name]
    return f"http://127.0.0.1:{tool_port(name)}{spec['base']}"


def tool_binary(name: str) -> Path:
    spec = TOOLS[name]
    override = os.environ.get(spec["env_bin"])
    if override:
        return Path(override).expanduser()
    candidates = [Path("/home/user/projects/pyproject/auto_vedio/var/tools") / spec["binary"],
                  repo_root() / "var" / "tools" / spec["binary"]]
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    found = shutil.which(spec["binary"])
    return Path(found) if found else candidates[-1]


def _install_binary(name: str) -> Path:
    """Download the pinned Linux binary if missing.  Keeps first-run friendly."""
    spec = TOOLS[name]
    target = repo_root() / "var" / "tools" / spec["binary"]
    if target.is_file() and os.access(target, os.X_OK):
        return target
    if os.environ.get("STORYVISION_CRAWLER_NO_AUTOINSTALL"):
        raise CrawlerError(
            f"缺少爬虫工具 {spec['title']}，请先运行 python scripts/install_crawler_tools.py",
            status_code=503,
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix=f"sv-{name}-"))
    archive = tmpdir / "tool.tar.gz"
    try:
        digest = hashlib.sha256()
        with requests.get(spec["url"], stream=True, timeout=(10, 180)) as response:
            response.raise_for_status()
            with archive.open("wb") as handle:
                for chunk in response.iter_content(1 << 20):
                    if chunk:
                        digest.update(chunk)
                        handle.write(chunk)
        if digest.hexdigest() != spec["sha256"]:
            raise CrawlerError(f"{spec['title']} 下载校验失败，拒绝执行", status_code=502)
        with tarfile.open(archive, "r:gz") as tar:
            member = next((m for m in tar.getmembers()
                           if m.isfile() and Path(m.name).name == spec["binary"]), None)
            if member is None:
                raise CrawlerError(f"{spec['title']} 发行包中缺少可执行文件", status_code=502)
            member.name = spec["binary"]
            tar.extract(member, path=target.parent)
        target.chmod(0o755)
        return target
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _healthy(base: str, timeout: float = 1.5) -> bool:
    try:
        response = local_session().get(base + "/healthz", timeout=timeout)
        return response.status_code == 200
    except requests.RequestException:
        return False


def ensure_tool(name: str) -> str:
    """Start the tool's local web helper if needed and return its base URL."""
    spec = TOOLS[name]
    base = tool_base(name)
    with _lock:
        if _healthy(base):
            return base
        binary = tool_binary(name)
        if not (binary.is_file() and os.access(binary, os.X_OK)):
            binary = _install_binary(name)
        data_dir = crawler_root() / "tools" / spec["data_dir"]
        data_dir.mkdir(parents=True, exist_ok=True)
        log_path = data_dir / "server.log"
        log_handle = log_path.open("ab")
        _log_handles.append(log_handle)
        env = os.environ.copy()
        env.setdefault("HOME", "/home/user")
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        try:
            proc = subprocess.Popen(
                [str(binary), *spec["args"](tool_port(name))],
                cwd=str(data_dir), env=env, stdin=subprocess.DEVNULL,
                stdout=log_handle, stderr=subprocess.STDOUT, close_fds=True,
            )
        except OSError as exc:
            raise CrawlerError(f"{spec['title']} 启动失败：{exc}", status_code=503) from exc
        _procs[name] = proc
        deadline = time.time() + 18
        while time.time() < deadline:
            if proc.poll() is not None:
                tail = ""
                try:
                    tail = log_path.read_text("utf-8", errors="replace")[-600:]
                except OSError:
                    pass
                raise CrawlerError(
                    f"{spec['title']} 启动后退出（code={proc.returncode}）：{tail.strip()[-300:]}",
                    status_code=503,
                )
            if _healthy(base, timeout=1.0):
                return base
            time.sleep(0.25)
        if proc.poll() is None:
            proc.terminate()
        raise CrawlerError(f"{spec['title']} 启动超时，请查看 {log_path}", status_code=503)


def tool_status() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, spec in TOOLS.items():
        base = tool_base(name)
        binary = tool_binary(name)
        out[name] = {
            "title": spec["title"],
            "version": spec["version"],
            "base_url": base,
            "binary": str(binary),
            "installed": binary.is_file() and os.access(binary, os.X_OK),
            "running": _healthy(base, timeout=0.8),
        }
    return out


def _listener_pids(port: int) -> list[int]:
    """Find processes listening on a local TCP port without relying on lsof."""
    inodes: set[str] = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(table).read_text("ascii", errors="ignore").splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 10 or parts[3] != "0A":
                continue
            try:
                local_port = int(parts[1].rsplit(":", 1)[1], 16)
            except (ValueError, IndexError):
                continue
            if local_port == port:
                inodes.add(parts[9])
    if not inodes:
        return []
    pids: list[int] = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for fd in (proc / "fd").iterdir():
                try:
                    target = os.readlink(fd)
                except OSError:
                    continue
                if target.startswith("socket:[") and target[8:-1] in inodes:
                    pids.append(int(proc.name))
                    break
        except OSError:
            continue
    return pids


def _terminate_pid(pid: int, timeout: float = 5.0) -> None:
    try:
        os.kill(pid, 15)
    except ProcessLookupError:
        return
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    try:
        os.kill(pid, 9)
    except ProcessLookupError:
        pass


def stop_tool(name: str) -> bool:
    """Stop one helper process (managed or previously started externally)."""
    spec = TOOLS[name]
    stopped = False
    with _lock:
        proc = _procs.pop(name, None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except Exception:
                proc.kill()
            stopped = True
        for pid in _listener_pids(tool_port(name)):
            try:
                cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "ignore")
            except OSError:
                continue
            # Never kill an unrelated service that happens to use the port.
            if spec["binary"] in cmdline or spec["title"] in cmdline or "novel-dl" in cmdline or "music-dl" in cmdline:
                _terminate_pid(pid)
                stopped = True
    return stopped


def restart_tool(name: str) -> str:
    """Restart the local helper with fresh cookies/sessions and return its base URL."""
    stop_tool(name)
    deadline = time.time() + 6
    while time.time() < deadline:
        if not _healthy(tool_base(name), timeout=0.5):
            break
        time.sleep(0.2)
    return ensure_tool(name)


def stop_tools() -> None:
    """Stop helper processes (used by tests)."""
    with _lock:
        for proc in _procs.values():
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
        _procs.clear()


def local_get(name: str, path: str, *, timeout: float = 30.0, params: dict | None = None) -> requests.Response:
    base = ensure_tool(name)
    try:
        response = local_session().get(base + path, params=params, timeout=timeout)
    except requests.RequestException as exc:
        raise CrawlerError(f"{TOOLS[name]['title']} 请求失败：{exc}", status_code=503) from exc
    if response.status_code >= 400:
        detail = response.text[:300].strip()
        try:
            payload = response.json()
            detail = payload.get("error") or payload.get("message") or detail
        except Exception:
            pass
        raise CrawlerError(f"{TOOLS[name]['title']} 返回 {response.status_code}：{detail}", status_code=502)
    return response
