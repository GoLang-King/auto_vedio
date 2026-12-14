"""TelaBackend 实装：subprocess 调 `tela render`（CLI 单镜头路线）。

命令骨架以官方 cli.md 为准；本实现把参数拼装隔离在 _build_cmd()，
上游升级改这一个函数即可（插件化约定）。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from storyvision.core.backends.base import RenderRequest, RenderResult, VideoBackend
from storyvision.plugins import registry

# FL2VA 检查点（首尾帧模式）；用户可用 STORYVISION_TELA_CHECKPOINT 覆盖
DEFAULT_FL2VA_CKPT = os.environ.get("STORYVISION_TELA_CHECKPOINT", "minimax-h3-fl2va-int8")


@registry.register("video_backend", "tela")
class TelaBackend(VideoBackend):
    name = "tela"
    supports_first_last_frame = True

    def __init__(
        self,
        tela_bin: str | None = None,
        models_dir: str | None = None,
        checkpoint: str | None = None,
    ):
        self.tela_bin = tela_bin or os.environ.get("STORYVISION_TELA_BIN", "tela")
        self.models_dir = models_dir or os.environ.get("TELA_MODELS")
        self.checkpoint = checkpoint or os.environ.get("STORYVISION_TELA_CHECKPOINT", DEFAULT_FL2VA_CKPT)

    def health(self) -> bool:
        return shutil.which(self.tela_bin) is not None

    def _size_wh(self, size: str, aspect: str) -> str:
        """480p + 9:16 → WxH 字符串。"""
        presets = {
            ("480p", "9:16"): "480x854",
            ("480p", "16:9"): "854x480",
            ("720p", "9:16"): "720x1280",
            ("720p", "16:9"): "1280x720",
        }
        return presets.get((size, aspect), "480x854")

    def _build_cmd(self, req: RenderRequest, out: Path) -> list[str]:
        cmd = [self.tela_bin, "render", "--checkpoint", self.checkpoint,
               "--size", self._size_wh(req.size, req.aspect),
               "--duration", str(req.duration_s),
               "--out", str(out)]
        if req.first_frame:
            cmd += ["--first-frame", str(req.first_frame)]
        if req.last_frame:
            cmd += ["--last-frame", str(req.last_frame)]
        if req.shot.action:
            cmd += ["--prompt", req.shot.action]
        if self.models_dir:
            cmd += ["--models-dir", self.models_dir]
        return cmd

    def render(self, req: RenderRequest) -> RenderResult:
        if not self.supports_first_last_frame and (req.first_frame or req.last_frame):
            raise ValueError("后端不支持首尾帧，拒绝静默丢帧")
        if req.first_frame is None and req.last_frame is None:
            raise ValueError("tela FL2VA 需要至少一个关键帧（first/last frame）")
        if not self.health():
            return RenderResult(
                shot_id=req.shot.shot_id, backend=self.name,
                error=f"tela 二进制不存在: {self.tela_bin}（安装见 README）",
            )

        out_dir = Path(req.extra.get("out_dir", "./out/tela"))
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{req.shot.shot_id}_{int(time.time())}.mp4"
        cmd = self._build_cmd(req, out)

        t0 = time.monotonic()
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=req.extra.get("timeout_s", 3600))
        elapsed = time.monotonic() - t0
        if proc.returncode != 0 or not out.exists():
            return RenderResult(
                shot_id=req.shot.shot_id, backend=self.name, elapsed_s=elapsed,
                error=(proc.stderr or proc.stdout or "unknown")[-2000:],
            )
        return RenderResult(
            shot_id=req.shot.shot_id, backend=self.name, output=out, elapsed_s=elapsed,
        )