"""镜头数据模型：镜头是独立任务，可单独重做。"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class ShotStatus(str, Enum):
    PENDING = "pending"          # 未开始
    KEYFRAME_READY = "keyframe_ready"  # 定妆/关键帧已确认
    RENDERING = "rendering"      # 视频生成中
    CANDIDATES = "candidates"    # 有候选片段待选
    ACCEPTED = "accepted"        # 已选定
    FAILED = "failed"


class ShotCard(BaseModel):
    """可校验的镜头单条目（Instructor 结构化输出目标）。"""

    shot_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    plot_basis: str = Field(description="剧情依据：对应原文片段")
    character_ids: list[str] = Field(default_factory=list)
    costume_props: dict[str, str] = Field(default_factory=dict, description="服装道具状态")
    framing: str = Field(description="景别：远/全/中/近/特写")
    action: str = Field(description="动作过程：首帧状态→动作→尾帧状态")
    duration_s: float = Field(default=3.0, ge=0.2, le=20)
    narration: str = Field(default="", description="旁白文本，用于定时间线")
    is_key_shot: bool = Field(default=False, description="是否高风险关键镜头（连续动作/道具交接）")
    first_frame_ref: str | None = None
    last_frame_ref: str | None = None


class ShotRecord(BaseModel):
    """镜头执行记录：支持镜头级返工与预算控制。"""

    shot_id: str
    status: ShotStatus = ShotStatus.PENDING
    input_asset_version: str = ""
    model_version: str = ""
    workflow_version: str = ""
    backend: str = ""  # tela | wan | ...
    candidates: list[Path] = Field(default_factory=list)
    selected: Path | None = None
    retries: int = 0
    cost_estimate: float = 0.0
    meta: dict[str, Any] = Field(default_factory=dict)