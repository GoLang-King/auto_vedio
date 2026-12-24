"""本地常驻 Tela HTTP 推理服务客户端（tela serve，默认 http://127.0.0.1:8765）。

协议依据 Tela v0.5.21 官方 `tela serve`（OpenAI 兼容 /v1/*）：
- GET  /health, /readyz, /metrics
- GET  /v1/models, /v1/videos?limit=N
- POST /v1/videos                  （异步，202；JSON，Content-Length 必须存在）
- GET  /v1/videos/{id}             （queued / in_progress / completed / failed，progress 0..100）
- GET  /v1/videos/{id}/content     （completed 时流式返回 video/mp4）
- DELETE /v1/videos/{id}
- POST /v1/images/generations      （同步 OpenAI 图像生成，b64_json）
- POST /free

只使用 Python 标准库；回环地址绕过环境代理，避免本地请求被 HTTP_PROXY 劫持。
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

DEFAULT_TELA_API_URL = "http://127.0.0.1:8765"


class TelaHttpError(RuntimeError):
    """Tela HTTP 服务不可达、未就绪或请求/任务失败。"""

    def __init__(self, message: str, *, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


def file_to_data_uri(path: str | Path) -> str:
    p = Path(path)
    raw = p.read_bytes()
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


class TelaHttpClient:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout_s: float = 1800.0,
        api_key: str | None = None,
        poll_interval_s: float = 1.0,
    ):
        url = (base_url or os.environ.get("STORYVISION_TELA_API_URL") or DEFAULT_TELA_API_URL).strip()
        self.base_url = url.rstrip("/")
        self.timeout_s = float(timeout_s)
        self.api_key = api_key or os.environ.get("TELA_API_KEY")
        self.poll_interval_s = max(0.2, float(poll_interval_s))

    # ---------- HTTP plumbing ----------
    def _opener(self, url: str) -> urllib.request.OpenerDirector:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host in {"127.0.0.1", "localhost", "::1"}:
            # 本地服务绝不走环境代理
            return urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return urllib.request.build_opener()

    def _request_raw(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout_s: float | None = None,
        stream_to: Path | None = None,
    ) -> tuple[int, bytes]:
        url = self.base_url + path
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(data))  # Tela 拒绝 chunked POST
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        timeout = self.timeout_s if timeout_s is None else float(timeout_s)
        try:
            with self._opener(url).open(req, timeout=timeout) as resp:
                if stream_to is not None:
                    tmp = stream_to.with_suffix(stream_to.suffix + ".download")
                    tmp.parent.mkdir(parents=True, exist_ok=True)
                    total = 0
                    with tmp.open("wb") as fh:
                        while True:
                            chunk = resp.read(1024 * 1024)
                            if not chunk:
                                break
                            fh.write(chunk)
                            total += len(chunk)
                    if total <= 0:
                        tmp.unlink(missing_ok=True)
                        raise TelaHttpError(f"Tela 返回空文件: {path}")
                    tmp.replace(stream_to)
                    return resp.status, b""
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            body = e.read()
            parsed: Any = None
            try:
                parsed = json.loads(body.decode("utf-8", "replace"))
            except Exception:
                parsed = body.decode("utf-8", "replace")[-1000:]
            msg = parsed.get("error", {}).get("message") if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict) else str(parsed)
            raise TelaHttpError(f"Tela HTTP {e.code} {method} {path}: {msg}", status=e.code, body=parsed) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
            raise TelaHttpError(f"Tela HTTP 服务不可达 {self.base_url}（{method} {path}）: {e}") from None

    def _json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> tuple[int, Any]:
        status, raw = self._request_raw(method, path, payload=payload, timeout_s=timeout_s)
        if not raw:
            return status, None
        try:
            return status, json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise TelaHttpError(f"Tela 返回非 JSON（{method} {path}）: {e}") from None

    # ---------- probes ----------
    def health(self, timeout_s: float = 3.0) -> dict[str, Any]:
        _, data = self._json("GET", "/health", timeout_s=timeout_s)
        if not isinstance(data, dict):
            raise TelaHttpError("Tela /health 返回格式异常")
        return data

    def readyz(self, timeout_s: float = 3.0) -> tuple[bool, dict[str, Any]]:
        try:
            status, data = self._json("GET", "/readyz", timeout_s=timeout_s)
            ready = status == 200 and isinstance(data, dict) and bool(data.get("ready"))
            detail = data if isinstance(data, dict) else {"status": "unknown"}
            return ready, detail
        except TelaHttpError as e:
            return False, {"status": "unreachable", "error": str(e), "ready": False}

    def is_ready(self, timeout_s: float = 3.0) -> bool:
        ready, _ = self.readyz(timeout_s=timeout_s)
        return ready

    def models(self, timeout_s: float = 5.0) -> dict[str, Any]:
        _, data = self._json("GET", "/v1/models", timeout_s=timeout_s)
        return data if isinstance(data, dict) else {"data": data}

    def list_videos(self, limit: int = 10, timeout_s: float = 3.0) -> list[dict[str, Any]]:
        _, data = self._json("GET", f"/v1/videos?limit={int(limit)}&order=desc", timeout_s=timeout_s)
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            return data["data"]
        return []

    def service_status(self, *, include_jobs: bool = True) -> dict[str, Any]:
        """汇总真实健康状态；任何字段拿不到就明确返回 None/error，不编造。"""
        base: dict[str, Any] = {
            "url": self.base_url,
            "available": False,
            "ready": False,
            "status": "unreachable",
            "error": "",
        }
        try:
            h = self.health()
        except TelaHttpError as e:
            base["error"] = str(e)
            return base
        base.update({
            "available": True,
            "status": h.get("status", "unknown"),
            "ready": bool(h.get("ready")) if "ready" in h else False,
            "version": h.get("version"),
            "gpu": h.get("gpu"),
            "vram_free_mb": h.get("vram_free_mb"),
            "vram_total_mb": h.get("vram_total_mb"),
            "jobs_queued": h.get("jobs_queued"),
            "jobs_in_progress": h.get("jobs_in_progress"),
            "renders": h.get("renders"),
            "preload_codecs": h.get("preload_codecs"),
            "residency": h.get("residency"),
            "raw_health": h,
        })
        if h.get("ready") is False:
            base["error"] = f"服务仍在加载模型（status={h.get('status')}）"
        if include_jobs and base["ready"]:
            try:
                jobs = self.list_videos(limit=10)
                base["latest_video"] = jobs[0] if jobs else None
                active = [j for j in jobs if j.get("status") in {"queued", "in_progress"}]
                base["active_videos"] = active
            except TelaHttpError as e:
                base["jobs_error"] = str(e)
        return base

    # ---------- video ----------
    def submit_video(self, payload: dict[str, Any], timeout_s: float = 60.0) -> dict[str, Any]:
        status, data = self._json("POST", "/v1/videos", payload=payload, timeout_s=timeout_s)
        if status not in (200, 201, 202) or not isinstance(data, dict) or not data.get("id"):
            raise TelaHttpError(f"Tela /v1/videos 响应异常 (HTTP {status}): {data}", status=status, body=data)
        return data

    def get_video(self, job_id: str, timeout_s: float = 10.0) -> dict[str, Any]:
        _, data = self._json("GET", f"/v1/videos/{urllib.parse.quote(job_id)}", timeout_s=timeout_s)
        if not isinstance(data, dict):
            raise TelaHttpError(f"Tela 视频任务状态异常: {data}")
        return data

    def download_video(self, job_id: str, dest: Path, timeout_s: float | None = None) -> int:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        status, _ = self._request_raw(
            "GET", f"/v1/videos/{urllib.parse.quote(job_id)}/content",
            timeout_s=timeout_s or self.timeout_s, stream_to=dest,
        )
        if status not in (200, 206):
            raise TelaHttpError(f"下载视频失败 HTTP {status}", status=status)
        return dest.stat().st_size

    def delete_video(self, job_id: str, timeout_s: float = 5.0) -> bool:
        try:
            self._json("DELETE", f"/v1/videos/{urllib.parse.quote(job_id)}", timeout_s=timeout_s)
            return True
        except TelaHttpError:
            return False

    def wait_video(
        self,
        job_id: str,
        *,
        timeout_s: float | None = None,
        on_progress: Callable[[int, str], None] | None = None,
    ) -> tuple[dict[str, Any], float]:
        deadline = time.monotonic() + (self.timeout_s if timeout_s is None else float(timeout_s))
        last_progress = -1
        last_status = ""
        t0 = time.monotonic()
        while True:
            job = self.get_video(job_id)
            st = str(job.get("status", ""))
            prog = int(job.get("progress") or 0)
            if prog != last_progress or st != last_status:
                last_progress, last_status = prog, st
                if on_progress:
                    on_progress(prog, st)
            if st == "completed":
                return job, time.monotonic() - t0
            if st == "failed":
                err = job.get("error") or "Tela 视频任务失败（无错误信息）"
                raise TelaHttpError(f"Tela 视频生成失败: {err}", body=job)
            if time.monotonic() >= deadline:
                raise TelaHttpError(
                    f"等待 Tela 视频任务 {job_id} 超时（{timeout_s or self.timeout_s}s，最后状态 {st} progress={prog}）",
                    body=job,
                )
            time.sleep(self.poll_interval_s)

    def render_video(
        self,
        payload: dict[str, Any],
        out_path: str | Path,
        *,
        timeout_s: float | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        on_submitted: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        out = Path(out_path)
        created = self.submit_video(payload)
        job_id = str(created["id"])
        if on_submitted:
            on_submitted(job_id)
        try:
            final_job, waited = self.wait_video(job_id, timeout_s=timeout_s, on_progress=on_progress)
            size = self.download_video(job_id, out, timeout_s=timeout_s)
            return {"job_id": job_id, "job": final_job, "waited_s": waited, "bytes": size, "path": out}
        except TelaHttpError:
            # Keep the failed remote job and its diagnostics for explicit user review.
            raise

    # ---------- images ----------
    def submit_image(self, payload: dict[str, Any], timeout_s: float | None = None) -> dict[str, Any]:
        _, data = self._json(
            "POST", "/v1/images/generations", payload=payload,
            timeout_s=timeout_s or self.timeout_s,
        )
        if not isinstance(data, dict) or not isinstance(data.get("data"), list) or not data["data"]:
            raise TelaHttpError(f"Tela /v1/images/generations 响应异常: {data}", body=data)
        return data

    def render_image(
        self,
        payload: dict[str, Any],
        out_path: str | Path,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        data = self.submit_image(payload, timeout_s=timeout_s)
        item = data["data"][0]
        if isinstance(item, dict) and item.get("b64_json"):
            raw = base64.b64decode(item["b64_json"])
        elif isinstance(item, dict) and item.get("url"):
            url = str(item["url"])
            if url.startswith(self.base_url):
                path = url[len(self.base_url):]
            elif url.startswith("/"):
                path = url
            else:
                raise TelaHttpError(f"Tela 图像 URL 不是本地服务地址: {url}", body=data)
            status, raw = self._request_raw("GET", path, timeout_s=timeout_s or self.timeout_s)
            if status not in (200, 206):
                raise TelaHttpError(f"下载 Tela 图像失败 HTTP {status}", status=status)
        else:
            raise TelaHttpError(f"Tela 图像响应缺少 b64_json/url: {item}", body=data)
        if len(raw) < 10_000:
            raise TelaHttpError(f"Tela 返回图像过小（{len(raw)} bytes）")
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_bytes(raw)
        tmp.replace(out)
        return {"response": data, "bytes": len(raw), "path": out}
