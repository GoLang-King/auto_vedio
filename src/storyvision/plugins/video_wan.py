"""Optional Wan2.2 via a user-configured, exported ComfyUI API workflow."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from storyvision.core.backends.base import RenderRequest, RenderResult, VideoBackend
from storyvision.core.editors.assemble import probe_streams
from storyvision.plugins import registry


def _replace(obj, values: dict, seen: set):
    if isinstance(obj, str) and obj in values:
        seen.add(obj)
        return values[obj]
    if isinstance(obj, list):
        return [_replace(v, values, seen) for v in obj]
    if isinstance(obj, dict):
        return {k: _replace(v, values, seen) for k, v in obj.items()}
    return obj


@registry.register("video_backend", "wan")
class WanBackend(VideoBackend):
    name = "wan"
    supports_first_last_frame = True

    def __init__(self, base_url=None, workflow=None):
        self.base_url = (base_url or os.getenv("STORYVISION_WAN_URL", "http://127.0.0.1:8188")).rstrip("/")
        self.workflow = workflow or os.getenv("STORYVISION_WAN_WORKFLOW", "")

    def _call(self, path, payload=None, headers=None):
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode("utf-8")
            headers = {"Content-Type": "application/json"}
        with urlopen(Request(self.base_url + path, data=payload, headers=headers or {}), timeout=15) as r:
            return json.loads(r.read(4 * 1024**2))

    def health(self) -> bool:
        try:
            if not self.workflow or not Path(self.workflow).is_file():
                return False
            return isinstance(self._call("/system_stats"), dict)
        except (ValueError, OSError):
            return False

    def _upload(self, path: Path) -> str:
        if not path.is_file() or path.stat().st_size > 20 * 1024**2:
            raise ValueError("Wan 输入图缺失或超过 20 MiB")
        boundary = uuid4().hex
        file = uuid4().hex + path.suffix.lower()
        data = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{file}"'
                '\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        data += path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        result = self._call("/upload/image", data, {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        return "/".join(x for x in (result.get("subfolder"), result["name"]) if x)

    def render(self, req: RenderRequest) -> RenderResult:
        t0 = time.monotonic()
        out = None
        try:
            if not self.workflow:
                raise ValueError("请配置 Wan 专用 ComfyUI API workflow")
            graph = json.loads(Path(self.workflow).read_text("utf-8"))
            if not isinstance(graph, dict) or not graph:
                raise ValueError("ComfyUI API workflow 必须是节点字典")
            raw = Path(self.workflow).read_text("utf-8")
            for path, marker in ((req.first_frame, "$FIRST_FRAME"), (req.last_frame, "$LAST_FRAME")):
                if bool(path) != (json.dumps(marker) in raw):
                    raise ValueError(f"工作流与镜头的 {marker} 绑定不符")
            w, h = req.extra.get("custom_wh", (480, 864))
            values = {"$PROMPT": req.shot.action, "$WIDTH": w, "$HEIGHT": h,
                      "$FRAMES": 4 * max(1, round(req.duration_s * 24 / 4)) + 1,
                      "$SEED": req.extra.get("seed", 42)}
            for path, marker in ((req.first_frame, "$FIRST_FRAME"), (req.last_frame, "$LAST_FRAME")):
                if path:
                    values[marker] = self._upload(path)
            seen: set = set()
            workflow = _replace(graph, values, seen)
            if "$PROMPT" not in seen:
                raise ValueError("工作流没有 $PROMPT 绑定")
            pid = self._call("/prompt", {"prompt": workflow, "client_id": uuid4().hex})["prompt_id"]
            deadline = t0 + req.extra.get("timeout_s", 900)
            while time.monotonic() < deadline:
                item = self._call("/history/" + pid).get(pid)
                if not item:
                    time.sleep(2)
                    continue
                status = item.get("status", {}).get("status_str", "")
                if status == "error":
                    raise RuntimeError("ComfyUI 报告工作流执行失败")
                for node in item.get("outputs", {}).values():
                    for group in node.values():
                        if not isinstance(group, list):
                            continue
                        for file in group:
                            if not isinstance(file, dict) or not file.get("filename", "").lower().endswith(".mp4"):
                                continue
                            folder = Path(req.extra.get("out_dir", "./out/wan"))
                            folder.mkdir(parents=True, exist_ok=True)
                            out = folder / f"{req.shot.shot_id}_{uuid4().hex[:10]}.mp4"
                            loc = urlencode({k: file.get(k, "") for k in ("filename", "type", "subfolder")})
                            with urlopen(self.base_url + "/view?" + loc, timeout=30) as response, out.open("wb") as dest:
                                total = 0
                                for chunk in iter(lambda: response.read(1 << 20), b""):
                                    total += len(chunk)
                                    if total > 200 * 1024**2 or time.monotonic() >= deadline:
                                        raise ValueError("ComfyUI 视频下载超限")
                                    dest.write(chunk)
                            if not any(s.get("codec_type") == "video" for s in probe_streams(out)):
                                raise ValueError("ComfyUI 输出不是可解码的视频")
                            return RenderResult(req.shot.shot_id, self.name, output=out,
                                                elapsed_s=time.monotonic()-t0,
                                                meta={"workflow": Path(self.workflow).name})
                raise RuntimeError("已结束，但工作流未返回 MP4 文件")
            raise TimeoutError("ComfyUI 渲染等待超时")
        except (RuntimeError, ValueError, OSError, KeyError) as e:
            if out:
                out.unlink(missing_ok=True)
            return RenderResult(req.shot.shot_id, self.name, elapsed_s=time.monotonic()-t0,
                                error=str(e)[:500])
