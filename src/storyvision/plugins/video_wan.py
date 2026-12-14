"""Wan 后端插件：云端/ComfyUI 关键镜头渲染（对照后端）。"""

from __future__ import annotations

from storyvision.core.backends.base import RenderRequest, RenderResult, VideoBackend
from storyvision.plugins import registry


@registry.register("video_backend", "wan")
class WanBackend(VideoBackend):
    name = "wan"
    supports_first_last_frame = True

    def health(self) -> bool:
        # TODO: 探测 ComfyUI server 可达性
        return False

    def render(self, req: RenderRequest) -> RenderResult:
        # TODO(Sprint 2): ComfyUI 队列 API 提交
        raise NotImplementedError("Sprint 2 实现：ComfyUI 队列 API 提交")