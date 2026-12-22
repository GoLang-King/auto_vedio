"""图像生成后端基类：定妆图 / 场景图 / 关键帧。

与视频后端同样走插件注册，核心不感知具体模型。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from storyvision.plugins import registry


@dataclass
class ImageRequest:
    """一次图像生成请求。"""

    prompt: str
    negative: str = ""
    # kind: character / scene / keyframe
    kind: str = "keyframe"
    # label: 产出文件名标识，如 C1_dingzhuang
    label: str = ""
    # refs: 参考图，用于角色外观一致性
    refs: list[Path] = field(default_factory=list)
    # ref_mode: prompt=只入提示词编码器（省显存）/ latent=入 VAE 潜空间
    ref_mode: str = "prompt"
    width: int = 480
    height: int = 864
    seed: int = -1
    steps: int = 6
    cfg: float = 1.0
    sampler: str = "piflow"
    shift: str = "12/3"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImageResult:
    kind: str
    label: str
    path: Path | None = None
    elapsed_s: float = 0.0
    peak_vram_mb: float | None = None
    seed: int | None = None
    error: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


class ImageBackend(ABC):
    name: str = "base"
    supports_reference: bool = False

    @abstractmethod
    def generate(self, req: ImageRequest, out_dir: Path) -> ImageResult: ...

    @abstractmethod
    def health(self) -> bool: ...


@registry.register("image_backend", "base")
class _BaseImage(ImageBackend):
    def generate(self, req: ImageRequest, out_dir: Path) -> ImageResult:
        raise NotImplementedError

    def health(self) -> bool:
        return False
