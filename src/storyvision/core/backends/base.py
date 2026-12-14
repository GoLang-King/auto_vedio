"""视频生成后端抽象：同一镜头卡可走 Tela（本地）或 Wan（云端）。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from storyvision.core.shot_manager.shot import ShotCard


@dataclass
class RenderRequest:
    shot: ShotCard
    first_frame: Path | None
    last_frame: Path | None
    size: str = "480p"
    aspect: str = "9:16"
    duration_s: float = 3.0


@dataclass
class RenderResult:
    shot_id: str
    backend: str
    output: Path | None
    elapsed_s: float
    cold_start_s: float | None = None
    peak_vram_mb: float | None = None
    peak_ram_mb: float | None = None
    error: str | None = None


class VideoBackend(ABC):
    """后端基类。切后端时若新后端无首尾帧能力，必须显式报错而非静默丢尾帧。"""

    name: str = "base"
    supports_first_last_frame: bool = False

    @abstractmethod
    def render(self, req: RenderRequest) -> RenderResult: ...

    @abstractmethod
    def health(self) -> bool: ...


class TelaBackend(VideoBackend):
    """TelaVideoBackend：本地关键镜头渲染器（外部渲染器，不打包运行时/权重）。

    - CLI: `tela render` / `tela serve`（异步任务接口）/ `tela doctor`
    - FL2VA 首尾帧：--first-frame / --last-frame
    - pi-H3 1.5 加速适配器：pi_h3_1_5_2step_dwd_adapter 等
    - 模型根目录：$TELA_MODELS（默认 ~/.tela/models），$COMFYUI_MODELS 回退
    - 许可：BUSL-1.1；GPU 仅 RTX 30/40/50（sm_86/89/120/121）
    - 原生音频仅作环境音候选，对白走 CosyVoice
    """

    name = "tela"
    supports_first_last_frame = True

    def __init__(self, tela_bin: str = "tela", models_dir: str | None = None):
        self.tela_bin = tela_bin
        self.models_dir = models_dir

    def health(self) -> bool:  # pragma: no cover - 需本地 tela 二进制
        import shutil

        return shutil.which(self.tela_bin) is not None

    def render(self, req: RenderRequest) -> RenderResult:  # pragma: no cover
        raise NotImplementedError("Sprint 2 实现：先 CLI 单镜头，再接 tela serve 异步任务接口")


class WanBackend(VideoBackend):
    """WanVideoBackend：云端/ComfyUI 关键镜头渲染（对照后端）。"""

    name = "wan"
    supports_first_last_frame = True

    def health(self) -> bool:  # pragma: no cover
        return False

    def render(self, req: RenderRequest) -> RenderResult:  # pragma: no cover
        raise NotImplementedError("Sprint 2 实现：ComfyUI 队列 API 提交")