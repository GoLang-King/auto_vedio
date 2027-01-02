"""Probe a real, temporary loopback server. Does not start crawlers or models."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import time
from urllib.request import ProxyHandler, Request, build_opener


def run(dist: Path) -> dict:
    if not (dist / "index.html").is_file():
        raise RuntimeError("先运行 frontend/npm run build")
    with tempfile.TemporaryDirectory(prefix="storyvision-smoke-") as temp:
        os.environ["STORYVISION_WEB_DIR"] = temp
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
                for path in ("/", "/studio/create", "/novel", "/materials", "/production", "/app"):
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
                return {
                    "platform": sys.platform,
                    "version": json.loads(read("/openapi.json")[1])["info"]["version"],
                    "routes": pages,
                    "asset_types": len(catalog),
                    "ram_total_mib": round(host["ram_total_mib"], 1),
                    "server": "real loopback, no external jobs or model warmup",
                }
            finally:
                server.should_exit = True
                worker.join(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=Path("src/storyvision/api/static/dist"))
    print(json.dumps(run(parser.parse_args().dist.resolve()), indent=2, ensure_ascii=False))
