"""Probe a real, temporary loopback server. Does not start crawlers or models."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener


def end_to_end_edit(http, base: str, temp: Path, output: Path | None) -> dict:
    """Import an original silent test clip, bind it, cut it and retrieve the export."""
    pid = "smoke_media"
    prefix = f"/api/workbench/{pid}"

    def request(path, *, method="GET", json_body=None, data=None):
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
        headers = {"Content-Type": "application/json" if json_body is not None else "application/octet-stream"}
        with http.open(Request(base + path, data=data, method=method, headers=headers), timeout=30) as response:
            return response.read()

    clip = temp / "自制 测试素材.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
         "-t", "2.25", "-c:v", "libx264", "-threads", "2", "-an", str(clip)],
        timeout=25, check=True,
    )
    request(prefix + "/project", method="PUT", json_body={"title": "隔离剪辑验收", "workbench": "materials"})
    asset = json.loads(request(prefix + "/upload?" + urlencode({"name": clip.name, "kind": "video"}),
                               method="POST", data=clip.read_bytes()))
    if asset["name"] != clip.name:
        raise RuntimeError("上传的项目素材名没有正确保留")
    request(prefix + f"/assets/{asset['id']}/bind", method="POST", json_body={"purpose": "source"})
    timeline = json.loads(request(prefix + "/edit-sources", method="POST", json_body={
        "topic": "烟测：裁剪自制测试片", "asset_ids": [asset["id"]], "explicit_selection": True,
        "segments": [{"asset_id": asset["id"], "start_s": .25, "end_s": 1.75}],
    }))
    assert len(timeline["state"]["shots"]) == 1
    subtitle = "1\n00:00:00,250 --> 00:00:01,250\nStoryVision smoke\n"
    job = json.loads(request(prefix + "/export", method="POST", json_body={
        "profile": "preview", "subtitles": subtitle, "original_gain": 0,
    }))
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        job = json.loads(request(prefix + "/jobs/" + job["job_id"]))
        if job["status"] in {"failed", "interrupted", "rejected", "cancelled"}:
            raise RuntimeError(f"导出未完成：{job['status']} {job.get('error')}")
        if job["status"] == "completed":
            break
        time.sleep(.2)
    if job["status"] != "completed":
        raise TimeoutError("导出任务超时")
    exported = request(job["result"]["download_url"])
    quality = job["result"]["quality"]["quality"]
    checksum = sha256(exported).hexdigest()
    if checksum != quality["sha256"] or quality["decode"] != "PASS" or abs(quality["duration_s"] - 1.5) > .15:
        raise RuntimeError("导出字节、解码或裁剪时长与证据不匹配")
    ref = temp / "export-check.mp4"
    ref.write_bytes(exported)
    streams = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", str(ref)],
        timeout=10,
    ))["streams"]
    if not any(s["codec_type"] == "video" and s["width"] == 864 and s["height"] == 480 for s in streams):
        raise RuntimeError("输出分辨率与预览档位不匹配")
    if output:
        output.mkdir(parents=True, exist_ok=True)
        (output / "silent-cut.mp4").write_bytes(exported)
    return {"fixture": "silent FFmpeg test pattern, no model or third-party media", "asset_name": clip.name,
            "duration_s": quality["duration_s"], "bytes": len(exported), "sha256": checksum,
            "decode": quality["decode"], "settings": "preview/864x480, 0.25–1.75s, with burned-in test subtitles"}


def run(dist: Path, media: bool = False, output: Path | None = None) -> dict:
    if not (dist / "index.html").is_file():
        raise RuntimeError("先运行 frontend/npm run build")
    with tempfile.TemporaryDirectory(prefix="storyvision-smoke-") as temp:
        sandbox = Path(temp) / "中文 剪辑 测试"
        sandbox.mkdir()
        os.environ["STORYVISION_WEB_DIR"] = str(sandbox)
        os.environ["STORYVISION_V16_STATE"] = str(Path(temp) / "state")
        os.environ["STORYVISION_FRONTEND_DIST"] = str(dist)

        import uvicorn

        server = uvicorn.Server(
            uvicorn.Config("storyvision.api.app:app", lifespan="off", log_level="error")
        )
        http = build_opener(ProxyHandler({}))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(8)
            base = f"http://127.0.0.1:{listener.getsockname()[1]}"
            worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            worker.start()
            try:
                deadline = time.monotonic() + 15
                while not server.started and worker.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.05)
                if not server.started:
                    raise RuntimeError("临时后端启动失败")

                def read(path):
                    with http.open(Request(base + path), timeout=5) as response:
                        return response.headers.get_content_type(), response.read(), response.url

                pages = {}
                for path in ("/", "/studio/create", "/studio/workbench/materials", "/novel", "/materials", "/production", "/app"):
                    mime, body, url = read(path)
                    if mime != "text/html" or b'id="root"' not in body:
                        raise RuntimeError(f"工作台路由异常：{path}")
                    pages[path] = url.removeprefix(base)
                if pages.get("/app") != "/studio":
                    raise RuntimeError("旧入口没有转到工作室")
                _, page, _ = read("/")
                assets = re.findall(rb'src="(/assets/[^"]+\.js)"', page)
                if not assets or read(assets[0].decode())[0] not in {"text/javascript", "application/javascript"}:
                    raise RuntimeError("前端入口 JS 未正确服务")
                host = json.loads(read("/api/resources")[1])["host"]
                catalog = json.loads(read("/api/v16/assets/catalog")[1])["asset_types"]
                if host["ram_total_mib"] <= 0 or not 0 <= host["ram_available_mib"] <= host["ram_total_mib"] or len(catalog) != 7:
                    raise RuntimeError("资源状态或素材目录契约异常")
                result = {
                    "platform": sys.platform,
                    "version": json.loads(read("/openapi.json")[1])["info"]["version"],
                    "routes": pages,
                    "asset_types": len(catalog),
                    "ram_total_mib": round(host["ram_total_mib"], 1),
                    "server": "real loopback, no external jobs or model warmup",
                }
                if media:
                    result["media"] = end_to_end_edit(http, base, sandbox, output)
                return result
            finally:
                server.should_exit = True
                worker.join(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=Path("src/storyvision/api/static/dist"))
    parser.add_argument("--media", action="store_true", help="run original silent clip import/cut/export with local FFmpeg")
    parser.add_argument("--media-output", type=Path, help="keep the smoke-test export in this directory")
    opts = parser.parse_args()
    print(json.dumps(run(opts.dist.resolve(), opts.media, opts.media_output), indent=2))
