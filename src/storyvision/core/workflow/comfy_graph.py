"""ComfyUI 兼容结构化工作流图谱（Workflow JSON）导出与模板导入。

把 StoryVision 的完整生产管线（输入、视觉参考 VLM、工作流预设与视觉补丁、
导演分镜、角色/场景资产、关键帧、Tela + pi-H3 1.5 视频、音频字幕与 OTIO 交付）
序列化为节点 + 连线的可复现 JSON 快照，便于归档、分享与一键导入复用到新项目。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from storyvision.core.workflow.visual_patches import normalize_patches, normalize_preset


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text("utf-8"))
    except Exception:
        return {}


def export_workflow_graph(wd: Path) -> dict[str, Any]:
    """将指定制作目录导出为 ComfyUI 风格节点图 JSON。"""
    wd = wd.resolve()
    cfg = _read_json(wd / "input/studio.json")
    plan = _read_json(wd / "input/plan.json")
    bible = _read_json(wd / "input/approved.json") or (plan.get("bible") or {})
    clips = _read_json(wd / "logs/clip_sources.json")
    report = _read_json(wd / "logs/production_report.json")
    story_file = wd / "input/story.txt"
    story_text = story_file.read_text("utf-8", errors="ignore") if story_file.is_file() else ""

    preset = normalize_preset(cfg.get("workflow_preset"))
    patches = normalize_patches(cfg.get("visual_patches"))
    shots = bible.get("shots") or []

    nodes = [
        {
            "id": 1,
            "type": "StoryVisionInput",
            "title": "创作输入",
            "pos": [40, 80],
            "widgets_values": {
                "mode": cfg.get("mode", "novel"),
                "title": cfg.get("title") or bible.get("title") or wd.name,
                "style_route": cfg.get("style_route", "auto"),
                "brief": cfg.get("brief", ""),
                "notes": cfg.get("notes", ""),
                "story_chars": len(story_text),
            },
        },
        {
            "id": 2,
            "type": "VisualReferenceVLM",
            "title": "视觉参考 VLM 理解",
            "pos": [40, 320],
            "widgets_values": {
                "references": cfg.get("references") or [],
                "measured": (plan.get("reference") or {}).get("measured") or {},
            },
        },
        {
            "id": 3,
            "type": "ComfyVisualPatchLoader",
            "title": "视觉补丁与工作流预设",
            "pos": [360, 320],
            "widgets_values": {
                "workflow_preset": preset,
                "visual_patches": patches,
            },
        },
        {
            "id": 4,
            "type": "DirectorStoryboardPlanner",
            "title": "导演分镜与提示词",
            "pos": [360, 80],
            "widgets_values": {
                "requested_model": plan.get("requested_model", ""),
                "shot_count": len(shots),
                "characters": [c.get("id") for c in (bible.get("characters") or [])],
                "scenes": [s.get("id") for s in (bible.get("scenes") or [])],
            },
        },
        {
            "id": 5,
            "type": "TelaPiH3Renderer",
            "title": "Tela + pi-H3 1.5 本地渲染",
            "pos": [680, 80],
            "widgets_values": {
                "quality": cfg.get("quality", "standard"),
                "profile": cfg.get("profile", "480p"),
                "shot_seeds": cfg.get("shot_seeds") or {},
                "clip_sources": {
                    sid: {k: v for k, v in info.items() if k in ("mode", "checkpoint", "dwd_adapter", "steps", "sampler", "seed", "input_fingerprint")}
                    for sid, info in clips.items()
                    if isinstance(info, dict)
                },
            },
        },
        {
            "id": 6,
            "type": "EditorialDeliveryAndOTIO",
            "title": "后处理补丁 · 字幕混音 · OTIO 交付",
            "pos": [1000, 80],
            "widgets_values": {
                "audio_mode": cfg.get("audio_mode", "auto"),
                "qc": report.get("qc"),
                "edit_bundle": bool(report.get("edit_bundle")),
                "resolution": report.get("resolution"),
            },
        },
    ]
    links = [
        [1, 1, 0, 4, 0, "STORY_INPUT"],
        [2, 2, 0, 4, 1, "VISUAL_STYLE"],
        [3, 3, 0, 4, 2, "VISUAL_PATCH"],
        [4, 4, 0, 5, 0, "STORYBOARD"],
        [5, 3, 0, 5, 1, "VISUAL_PATCH"],
        [6, 5, 0, 6, 0, "VIDEO_CLIPS"],
        [7, 3, 0, 6, 1, "POSTPROCESS_FILTER"],
    ]
    return {
        "schema": "storyvision.comfy_workflow.v1",
        "task_id": wd.name,
        "last_node_id": 6,
        "last_link_id": 7,
        "nodes": nodes,
        "links": links,
        "extra": {
            "reusable_settings": {
                "mode": cfg.get("mode", "novel"),
                "style_route": cfg.get("style_route", "auto"),
                "quality": cfg.get("quality", "standard"),
                "profile": cfg.get("profile", "480p"),
                "workflow_preset": preset,
                "visual_patches": patches,
                "brief": cfg.get("brief", ""),
                "notes": cfg.get("notes", ""),
                "audio_mode": cfg.get("audio_mode", "auto"),
            }
        },
    }


def parse_imported_workflow(payload: dict[str, Any]) -> dict[str, Any]:
    """安全解析导入的 StoryVision/ComfyUI 工作流 JSON，提取可直接应用到表单的参数。"""
    if not isinstance(payload, dict):
        raise ValueError("工作流文件格式无效，应为 JSON 对象")
    reusable = ((payload.get("extra") or {}).get("reusable_settings")) or {}
    if not reusable and isinstance(payload.get("nodes"), list):
        # 兼容从节点 widgets_values 中提取参数
        for node in payload["nodes"]:
            if not isinstance(node, dict):
                continue
            wv = node.get("widgets_values")
            if isinstance(wv, dict):
                for key in ("mode", "style_route", "quality", "profile", "workflow_preset", "visual_patches", "brief", "notes", "audio_mode"):
                    if key in wv and key not in reusable:
                        reusable[key] = wv[key]
    if not reusable:
        raise ValueError("未在 JSON 中找到可复用的工作流配置（请使用工作台导出的工作流 JSON）")
    mode = reusable.get("mode") if reusable.get("mode") in {"novel", "prompt"} else "novel"
    quality = reusable.get("quality") if reusable.get("quality") in {"standard", "detail"} else "standard"
    profile = reusable.get("profile") if reusable.get("profile") in {"480p", "720p", "1080p"} else "480p"
    audio_mode = reusable.get("audio_mode") if reusable.get("audio_mode") in {"auto", "track", "original", "mix"} else "auto"
    return {
        "mode": mode,
        "style_route": str(reusable.get("style_route") or "auto"),
        "quality": quality,
        "profile": profile,
        "workflow_preset": normalize_preset(reusable.get("workflow_preset")),
        "visual_patches": normalize_patches(reusable.get("visual_patches")),
        "brief": str(reusable.get("brief") or "")[:3500],
        "notes": str(reusable.get("notes") or "")[:3500],
        "audio_mode": audio_mode,
    }
