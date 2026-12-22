"""StoryVision 视觉质量增强独立 FastAPI 路由插件（可挂载到 /api/visual-quality）。

设计原则：
- 独立路由文件，避免修改 Codex 正在迭代的业务路由。
- 提供：GPU 状态查询、风格策略列表、模型清单、视频画质增强执行、画质指标评估。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from storyvision.visual_quality import (
    DEFAULT_GPU_LOCK_PATH,
    MODEL_REGISTRY,
    STYLE_STRATEGIES,
    VisualQualityConfig,
    enhance_video,
    evaluate_video_quality,
    inspect_gpu,
)

router = APIRouter(prefix="/api/visual-quality", tags=["visual-quality"])


class EnhanceVideoRequest(BaseModel):
    input_path: str = Field(..., description="源视频绝对路径")
    output_path: str = Field(..., description="输出视频绝对路径（禁止与源路径相同）")
    style: str = Field("auto", description="auto / urban_live / anime_2d / art_film / off")
    resolution: str = Field("720p", description="original / 720p / 1080p / custom")
    custom_width: int | None = None
    custom_height: int | None = None
    model_override: str | None = None
    codec: str = Field("h264", description="h264 / h265")
    preserve_audio: bool = True
    preserve_mouth_region: bool = False
    style_hint: str = ""
    resume: bool = True


class EvaluateVideoRequest(BaseModel):
    video_path: str
    baseline_path: str | None = None
    compute_lpips: bool = False


@router.get("/status")
def vq_status() -> dict[str, Any]:
    return {
        "ok": True,
        "gpu": inspect_gpu().to_dict(),
        "gpu_lock_path": str(DEFAULT_GPU_LOCK_PATH),
        "styles": {k: v.to_dict() for k, v in STYLE_STRATEGIES.items()},
        "models": {k: v.to_dict() for k, v in MODEL_REGISTRY.items()},
    }


@router.post("/enhance")
def vq_enhance(req: EnhanceVideoRequest) -> dict[str, Any]:
    try:
        cfg = VisualQualityConfig(
            style=req.style,  # type: ignore[arg-type]
            resolution=req.resolution,  # type: ignore[arg-type]
            custom_width=req.custom_width,
            custom_height=req.custom_height,
            model_override=req.model_override,
            codec=req.codec,  # type: ignore[arg-type]
            preserve_audio=req.preserve_audio,
            preserve_mouth_region=req.preserve_mouth_region,
            style_hint=req.style_hint,
            resume=req.resume,
        )
        res = enhance_video(Path(req.input_path), Path(req.output_path), cfg)
        return res.to_dict()
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except TimeoutError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/evaluate")
def vq_evaluate(req: EvaluateVideoRequest) -> dict[str, Any]:
    p = Path(req.video_path)
    if not p.exists():
        raise HTTPException(status_code=404, detail=f"视频不存在: {p}")
    base = Path(req.baseline_path) if req.baseline_path else None
    try:
        m = evaluate_video_quality(p, baseline_video=base, compute_lpips=req.compute_lpips)
        return m.to_dict()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/evaluate-full")
def vq_evaluate_full(req: EvaluateVideoRequest) -> dict[str, Any]:
    from storyvision.visual_quality.evaluator import evaluate_full_video

    p = Path(req.video_path)
    if not p.exists():
        raise HTTPException(status_code=404, detail=f"视频不存在: {p}")
    try:
        return evaluate_full_video(p).to_dict()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


class RegisterAssetRequest(BaseModel):
    asset_id: str
    category: str
    name: str
    description: str = ""
    prompt_anchor: str = ""
    negative_anchor: str = ""
    reference_files: list[str] = Field(default_factory=list)
    control_weight: float = 0.65
    scope: str = "project"
    tags: list[str] = Field(default_factory=list)


@router.get("/assets/{task_id}")
def vq_list_assets(task_id: str) -> dict[str, Any]:
    from storyvision.api.app import _workdir
    from storyvision.core.director.asset_registry import VisualAssetRegistry

    wd = _workdir(task_id)
    reg = VisualAssetRegistry(wd, project_id=task_id)
    return {
        "task_id": task_id,
        "count": len(reg.assets),
        "project_defaults": reg.project_defaults,
        "shot_bindings": reg.shot_bindings,
        "assets": [a.to_dict() for a in reg.assets.values()],
    }


@router.post("/assets/{task_id}")
def vq_register_asset(task_id: str, req: RegisterAssetRequest) -> dict[str, Any]:
    from storyvision.api.app import _workdir
    from storyvision.core.director.asset_registry import VisualAssetRegistry

    wd = _workdir(task_id)
    reg = VisualAssetRegistry(wd, project_id=task_id)
    try:
        asset = reg.register(
            asset_id=req.asset_id,
            category=req.category,  # type: ignore[arg-type]
            name=req.name,
            description=req.description,
            reference_files=req.reference_files,
            prompt_anchor=req.prompt_anchor,
            negative_anchor=req.negative_anchor,
            control_weight=req.control_weight,
            scope=req.scope,  # type: ignore[arg-type]
            tags=req.tags,
        )
        return {"ok": True, "asset": asset.to_dict()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/resolution-trace/{task_id}")
def vq_resolution_trace(task_id: str) -> dict[str, Any]:
    import json
    from storyvision.api.app import _workdir

    wd = _workdir(task_id)
    trace_file = wd / "logs" / "resolution_trace.json"
    if not trace_file.is_file():
        return {"task_id": task_id, "available": False, "stages": []}
    return {"task_id": task_id, "available": True, **json.loads(trace_file.read_text(encoding="utf-8"))}
