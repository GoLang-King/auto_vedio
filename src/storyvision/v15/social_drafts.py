"""StoryVision V15.1 — 自媒体草稿投递模块（AI ToEarn 集成与严格仅草稿状态机）。

核心安全与合规约束：
- 严禁自动公开正式发布（`auto_publish` 强制为 `False`）；
- 严禁绕过平台风控、验证码或伪造已投递状态；
- 支持自动探测本地 AI ToEarn 服务（默认 http://127.0.0.1:8080），未启动或未登录时如实保存本地标准化草稿包并标记「待用户发布 / 需启动 AI ToEarn 登录」。
"""

from __future__ import annotations

import json
import os
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

DRAFT_ROOT = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v15.1/social_drafts")
VALID_STATES = (
    "待制作",
    "制作中",
    "待审片",
    "审片通过",
    "草稿上传中",
    "草稿已保存",
    "待用户发布",
    "失败",
)


def probe_aitoearn_status() -> dict[str, Any]:
    """真实探测本机 AI ToEarn 服务是否在线（绝不伪造已连接）。"""
    base_url = os.environ.get("AITOEARN_URL", "http://127.0.0.1:8080").rstrip("/")
    for path in ("/api/health", "/health", "/"):
        url = base_url + path
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                if resp.status < 500:
                    return {
                        "reachable": True,
                        "endpoint": base_url,
                        "http_status": resp.status,
                        "mode": "local_service",
                        "message": f"本地 AI ToEarn 服务在线（{base_url}）",
                    }
        except Exception:
            continue
    return {
        "reachable": False,
        "endpoint": base_url,
        "http_status": None,
        "mode": "local_bundle_ready",
        "message": (
            "本机未检测到运行中的 AI ToEarn 服务（127.0.0.1:8080）。"
            "已启用本地标准草稿打包模式；启动 AI ToEarn 并登录抖音/小红书后即可一键送入草稿箱。"
        ),
        "install_reference": "https://github.com/yikart/AiToEarn",
    }


def _draft_path(draft_id: str) -> Path:
    safe = "".join(c for c in draft_id if c.isalnum() or c in ("-", "_"))
    if not safe:
        raise ValueError("无效的草稿 ID")
    return DRAFT_ROOT / safe


def list_social_drafts() -> list[dict[str, Any]]:
    DRAFT_ROOT.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for sub in sorted(DRAFT_ROOT.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        meta_p = sub / "draft.json"
        if meta_p.is_file():
            try:
                rows.append(json.loads(meta_p.read_text(encoding="utf-8")))
            except Exception:
                continue
    return rows


def create_social_draft(
    *,
    project_id: str,
    platform: Literal["douyin", "xiaohongshu"],
    video_path: Path,
    cover_path: Path | None,
    title: str,
    caption: str,
    hashtags: list[str],
    ai_generated_declaration: str = "内容由 AI 辅助生成，仅供娱乐",
    review_passed: bool = True,
) -> dict[str, Any]:
    """创建标准化抖音/小红书草稿包（强制仅草稿，绝不自动公开发布）。"""
    vp = Path(video_path)
    if not vp.is_file() or vp.stat().st_size == 0:
        raise FileNotFoundError(f"视频文件不存在或为空: {video_path}")
    DRAFT_ROOT.mkdir(parents=True, exist_ok=True)
    draft_id = f"draft_{platform}_{uuid4().hex[:10]}"
    ddir = _draft_path(draft_id)
    ddir.mkdir(parents=True, exist_ok=True)

    dst_video = ddir / vp.name
    shutil.copyfile(vp, dst_video)
    dst_cover = None
    if cover_path and Path(cover_path).is_file():
        cp = Path(cover_path)
        dst_cover = ddir / cp.name
        shutil.copyfile(cp, dst_cover)

    tags_clean = [t if t.startswith("#") else f"#{t}" for t in hashtags if str(t).strip()]
    record = {
        "draft_id": draft_id,
        "project_id": project_id,
        "platform": platform,
        "platform_zh": "抖音" if platform == "douyin" else "小红书",
        "auto_publish": False,  # 强制仅草稿，绝不自动公开发布
        "status": "审片通过" if review_passed else "待审片",
        "title": title.strip()[:55],
        "caption": caption.strip(),
        "hashtags": tags_clean,
        "ai_generated_declaration": ai_generated_declaration,
        "video_file": str(dst_video),
        "video_size_bytes": dst_video.stat().st_size,
        "cover_file": str(dst_cover) if dst_cover else "",
        "aitoearn_delivery": {
            "submitted": False,
            "remote_draft_id": None,
            "note": "本地标准草稿包已生成，等待用户确认送入 AI ToEarn 草稿箱",
        },
        "created_at": time.time(),
        "updated_at": time.time(),
    }
    (ddir / "draft.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def push_draft_to_aitoearn(draft_id: str) -> dict[str, Any]:
    """尝试通过本地 AI ToEarn 服务投递草稿（仅草稿箱，绝不自动发布；未登录/未运行则如实报告）。"""
    ddir = _draft_path(draft_id)
    meta_p = ddir / "draft.json"
    if not meta_p.is_file():
        raise FileNotFoundError(f"草稿不存在: {draft_id}")
    record = json.loads(meta_p.read_text(encoding="utf-8"))
    if record.get("status") not in {"审片通过", "草稿已保存", "待用户发布", "失败"}:
        raise ValueError(f"当前状态 {record.get('status')} 不允许投递，请先完成审片")

    probe = probe_aitoearn_status()
    record["updated_at"] = time.time()
    if not probe["reachable"]:
        record["status"] = "待用户发布"
        record["aitoearn_delivery"] = {
            "submitted": False,
            "remote_draft_id": None,
            "endpoint": probe["endpoint"],
            "note": probe["message"],
            "manual_action": "请启动本地 AI ToEarn（或 Chrome 插件）并完成抖音/小红书登录后重试，或直接导入本草稿包目录。",
        }
        meta_p.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    # 尝试调用本地 AI ToEarn 草稿 API（强制 draft_only=True）
    payload = json.dumps(
        {
            "platform": record["platform"],
            "mode": "draft_only",
            "auto_publish": False,
            "title": record["title"],
            "desc": record["caption"],
            "topics": record["hashtags"],
            "ai_declaration": record["ai_generated_declaration"],
            "video_path": record["video_file"],
            "cover_path": record["cover_file"],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        probe["endpoint"] + "/api/drafts",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        record["status"] = "草稿已保存"
        record["aitoearn_delivery"] = {
            "submitted": True,
            "remote_draft_id": body.get("draft_id") or body.get("id"),
            "endpoint": probe["endpoint"],
            "note": "已送入 AI ToEarn 草稿箱，请人工审核后自行发布",
        }
    except Exception as exc:  # noqa: BLE001
        record["status"] = "待用户发布"
        record["aitoearn_delivery"] = {
            "submitted": False,
            "remote_draft_id": None,
            "endpoint": probe["endpoint"],
            "note": f"AI ToEarn 投递未完成（可能需要登录或接口鉴权）: {str(exc)[:180]}",
        }
    meta_p.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record
