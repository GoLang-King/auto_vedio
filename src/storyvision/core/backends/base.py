"""视频生成后端抽象：同一镜头卡可走任意后端（Tela / Wan / 未来新后端）。

新增后端 = 在 storyvision/plugins/ 下加一个文件并 @registry.register("video_backend")，
核心代码零改动。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from storyvision.core.shot_manager.shot import ShotCard
from storyvision.plugins import registry


@dataclass
class RenderRequest:
    shot: ShotCard
    first_frame: Path | None = None
    last_frame: Path | None = None
    size: str = "480p"
    aspect: str = "9:16"
    duration_s: float = 3.0
    extra: dict[str, Any] = field(default_factory=dict)  # 后端私有参数，核心不感知


@dataclass
class RenderResult:
    shot_id: str
    backend: str
    output: Path | None = None
    elapsed_s: float = 0.0
    cold_start_s: float | None = None
    peak_vram_mb: float | None = None
    peak_ram_mb: float | None = None
    error: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


class VideoBackend(ABC):
    """后端基类。

    约定：
    - 切后端时若新后端不支持首尾帧，render() 必须显式抛错，不得静默丢尾帧
    - 后端只负责"提交→产物路径"，时间线/重试/预算由 StoryVision 核心持有
    """

    name: str = "base"
    supports_first_last_frame: bool = False

    @abstractmethod
    def render(self, req: RenderRequest) -> RenderResult: ...

    @abstractmethod
    def health(self) -> bool: ...


@registry.register("video_backend", "base")
class _Base(VideoBackend):  # 占位，防止空注册表
    def render(self, req: RenderRequest) -> RenderResult:
        raise NotImplementedError

    def health(self) -> bool:
        return False