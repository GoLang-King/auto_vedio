"""Tela 后端插件：本地关键镜头渲染器（外部渲染器，不打包运行时/权重）。

- CLI: `tela render` / `tela serve`（异步任务接口）/ `tela doctor`
- FL2VA 首尾帧：--first-frame / --last-frame
- pi-H3 1.5 加速适配器：pi_h3_1_5_2step_dwd_adapter 等
- 模型根目录：$TELA_MODELS（默认 ~/.tela/models），$COMFYUI_MODELS 回退
- 许可：BUSL-1.1；GPU 仅 RTX 30/40/50（sm_86/89/120/121）
- 原生音频仅作环境音候选，对白走 CosyVoice
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

from storyvision.core.backends.base import RenderRequest, RenderResult, VideoBackend
from storyvision.plugins import registry


@registry.register("video_backend", "tela")
class TelaBackend(VideoBackend):
    name = "tela"
    supports_first_last_frame = True

    def __init__(self, tela_bin: str = "tela", models_dir: str | None = None):
        self.tela_bin = tela_bin
        self.models_dir = models_dir

    def health(self) -> bool:
        return shutil.which(self.tela_bin) is not None

    def render(self, req: RenderRequest) -> RenderResult:
        """Sprint 2 实现：先 CLI 单镜头（tela render），再接 tela serve 异步任务接口。

        命令骨架（以官方 cli.md 为准）::

            tela render --checkpoint <FL2VA_CKPT> \
                --first-frame <png> --last-frame <png> \
                --size 480x854 --duration 3 --out <mp4>
        """
        if req.first_frame is None and req.last_frame is None:
            raise ValueError("tela FL2VA 需要至少一个关键帧")
        if not self.supports_first_last_frame and (req.first_frame or req.last_frame):
            raise ValueError("后端不支持首尾帧，拒绝静默丢帧")

        t0 = time.monotonic()
        # TODO(Sprint 2): subprocess 调 tela render / 或 POST tela serve
        return RenderResult(
            shot_id=req.shot.shot_id,
            backend=self.name,
            elapsed_s=time.monotonic() - t0,
            error="not implemented yet (Sprint 2)",
        )