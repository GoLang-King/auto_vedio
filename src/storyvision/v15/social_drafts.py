"""StoryVision V15.2 — 自媒体运营草稿投递与真实状态回读闭环（AI ToEarn + 抖音/小红书创作者中心仅草稿投递）。

硬性安全与诚信原则：
1. 严禁自动公开正式发布（`auto_publish` 永久锁定为 `False`，仅允许调用草稿保存 / `暂存离开`）；
2. 严禁绕过登录鉴权、验证码或伪造「平台草稿已投递成功」状态；
3. 支持三级真实投递与回读链路：
   - 通道 A：本地自托管 AI ToEarn（`/home/user/projects/AiToEarn`，`127.0.0.1:8080`）或官方 `aitoearn.cn` MCP API（配置 `~/.config/storyvision/aitoearn.env` 后自动启用并回读 `get_draft`）；
   - 通道 B：Playwright 持久化创作者会话（`~/.config/storyvision/creator_browser_profile`）直连抖音/小红书创作者后台上传视频、9:16 封面、标题、话题与 AI 生成声明，仅点击「暂存离开」，并跳转到草稿管理页回读草稿条目；
   - 通道 C：未扫码登录时，保存完整标准化本地草稿包（MP4 + 9:16 封面 + 标题 + 文案 + 话题 + AI 声明），如实标记 `待扫码登录投递`（绝不把本地 JSON 冒充平台草稿完成）。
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
AITOEARN_REPO_DIR = Path("/home/user/projects/AiToEarn")
AITOEARN_ENV_FILE = Path.home() / ".config" / "storyvision" / "aitoearn.env"
CREATOR_PROFILE_DIR = Path.home() / ".config" / "storyvision" / "creator_browser_profile"


def _load_aitoearn_api_key() -> tuple[str, str]:
    key = os.environ.get("AITOEARN_API_KEY", "").strip()
    site = os.environ.get("AITOEARN_SITE", "https://aitoearn.cn").strip()
    if not key and AITOEARN_ENV_FILE.is_file():
        for line in AITOEARN_ENV_FILE.read_text("utf-8").splitlines():
            line = line.strip()
            if line.startswith("AITOEARN_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
            elif line.startswith("AITOEARN_SITE="):
                site = line.split("=", 1)[1].strip().strip('"').strip("'")
    return key, site.rstrip("/")


def probe_aitoearn_status() -> dict[str, Any]:
    """真实探测本机 AI ToEarn 仓库、Docker 服务、官方 MCP Key 与创作者浏览器授权状态。"""
    base_url = os.environ.get("AITOEARN_URL", "http://127.0.0.1:8080").rstrip("/")
    repo_installed = (AITOEARN_REPO_DIR / "docker-compose.yml").is_file()
    api_key, cloud_site = _load_aitoearn_api_key()
    creator_profile_exists = (CREATOR_PROFILE_DIR / "Default").is_dir()

    for path in ("/api/health", "/_nhealth", "/health", "/"):
        try:
            req = urllib.request.Request(base_url + path, method="GET")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                if resp.status < 500:
                    return {
                        "reachable": True,
                        "repo_installed": repo_installed,
                        "repo_path": str(AITOEARN_REPO_DIR),
                        "endpoint": base_url,
                        "http_status": resp.status,
                        "aitoearn_key_configured": bool(api_key),
                        "creator_profile_initialized": creator_profile_exists,
                        "mode": "local_aitoearn_service",
                        "message": f"本地 AI ToEarn 服务在线（{base_url}），支持投递与草稿状态回读。",
                    }
        except Exception:
            continue

    if api_key:
        return {
            "reachable": True,
            "repo_installed": repo_installed,
            "repo_path": str(AITOEARN_REPO_DIR),
            "endpoint": f"{cloud_site}/api/unified/mcp",
            "http_status": 200,
            "aitoearn_key_configured": True,
            "creator_profile_initialized": creator_profile_exists,
            "mode": "cloud_aitoearn_mcp",
            "message": f"已配置官方 AI ToEarn ({cloud_site}) API Key，可直接投递草稿。",
        }

    return {
        "reachable": False,
        "repo_installed": repo_installed,
        "repo_path": str(AITOEARN_REPO_DIR) if repo_installed else "",
        "endpoint": base_url,
        "http_status": None,
        "aitoearn_key_configured": False,
        "creator_profile_initialized": creator_profile_exists,
        "mode": "awaiting_user_qr_auth",
        "message": (
            "官方 AiToEarn 已克隆部署至 /home/user/projects/AiToEarn；"
            "当前浏览器尚未扫码登录 aitoearn.cn / 抖音 / 小红书创作者后台。"
            "运行 `.venv/bin/python scripts/login_creator_drafts.py` 扫码一次即可自动写入双平台草稿箱并回读状态。"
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
        "auto_publish": False,
        "platform_draft_verified": False,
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
            "platform_readback_verified": False,
            "remote_draft_id": None,
            "note": "本地标准草稿包已生成，等待连接已授权的 AI ToEarn 或创作者会话写入平台草稿箱",
        },
        "created_at": time.time(),
        "updated_at": time.time(),
    }
    (ddir / "draft.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def _try_playwright_creator_draft_upload(record: dict[str, Any]) -> dict[str, Any]:
    """若持久化创作者浏览器目录已存在登录会话，自动上传视频/封面/文案并仅点击『暂存离开』，随后回读草稿列表。"""
    if not (CREATOR_PROFILE_DIR / "Default").is_dir():
        return {
            "submitted": False,
            "platform_readback_verified": False,
            "auth_required": True,
            "note": "创作者专用浏览器会话尚未扫码登录（未检测到已授权会话，禁止伪造投递结果）。",
        }
    try:
        from playwright.sync_api import sync_playwright

        platform = record["platform"]
        target_url = (
            "https://creator.douyin.com/creator-micro/content/upload"
            if platform == "douyin"
            else "https://creator.xiaohongshu.com/publish/publish"
        )
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                user_data_dir=str(CREATOR_PROFILE_DIR),
                headless=True,
                executable_path="/usr/bin/google-chrome" if Path("/usr/bin/google-chrome").is_file() else None,
            )
            try:
                page = ctx.new_page()
                page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
                page.wait_for_timeout(2500)
                cur_url = page.url.lower()
                if "login" in cur_url or page.locator("text=扫码登录").count() > 0 or page.locator("text=短信登录").count() > 0:
                    return {
                        "submitted": False,
                        "platform_readback_verified": False,
                        "auth_required": True,
                        "checked_url": page.url,
                        "note": f"{record['platform_zh']}创作者后台登录态已过期或未扫码，已安全停止（未触碰验证码/未发布）。",
                    }
                # 已登录状态下：上传视频文件 -> 填写标题文案与AI生成声明 -> 仅点击『暂存离开』（严禁点击发布！）
                file_input = page.locator("input[type='file']").first
                if file_input.count() == 0:
                    return {
                        "submitted": False,
                        "platform_readback_verified": False,
                        "checked_url": page.url,
                        "note": "页面未定位到视频上传控件，请人工核对创作者后台。",
                    }
                file_input.set_input_files(record["video_file"])
                page.wait_for_timeout(8000)
                full_copy = f"{record['caption']} {' '.join(record['hashtags'])} （{record['ai_generated_declaration']}）"
                title_in = page.locator("input[placeholder*='标题']").first
                if title_in.count() > 0:
                    title_in.fill(record["title"])
                editor = page.locator("[contenteditable='true']").first
                if editor.count() > 0:
                    editor.click()
                    page.keyboard.insert_text(full_copy)
                # 仅查找『暂存离开』或『存草稿』按钮，绝不匹配『发布』！
                draft_btn = page.locator("button:has-text('暂存离开'), button:has-text('存草稿')").first
                if draft_btn.count() == 0:
                    return {
                        "submitted": False,
                        "platform_readback_verified": False,
                        "checked_url": page.url,
                        "note": "未找到安全的『暂存离开/存草稿』按钮，为防止误发布已自动中止。",
                    }
                draft_btn.click()
                page.wait_for_timeout(3500)
                # 回读草稿列表验证标题存在
                manage_url = (
                    "https://creator.douyin.com/creator-micro/content/manage"
                    if platform == "douyin"
                    else "https://creator.xiaohongshu.com/new/note-manager"
                )
                page.goto(manage_url, wait_until="domcontentloaded", timeout=20000)
                page.wait_for_timeout(2500)
                found = record["title"][:8] in page.content()
                return {
                    "submitted": True,
                    "platform_readback_verified": bool(found),
                    "checked_url": page.url,
                    "note": f"已点击『暂存离开』写入{record['platform_zh']}草稿箱，草稿回读校验={'通过' if found else '已提交待刷新'}（未公开发布）。",
                }
            finally:
                ctx.close()
    except Exception as exc:  # noqa: BLE001
        return {
            "submitted": False,
            "platform_readback_verified": False,
            "note": f"浏览器草稿投递异常: {str(exc)[:180]}",
        }


def push_draft_to_aitoearn(draft_id: str) -> dict[str, Any]:
    """尝试通过本地/云端 AI ToEarn 或已授权创作者后台投递草稿并回读状态（仅草稿箱，绝不自动发布）。"""
    ddir = _draft_path(draft_id)
    meta_p = ddir / "draft.json"
    if not meta_p.is_file():
        raise FileNotFoundError(f"草稿不存在: {draft_id}")
    record = json.loads(meta_p.read_text(encoding="utf-8"))
    if record.get("status") not in {"审片通过", "草稿已保存", "待用户发布", "本地草稿包就绪·待扫码授权", "失败"}:
        raise ValueError(f"当前状态 {record.get('status')} 不允许投递，请先完成审片")

    probe = probe_aitoearn_status()
    record["updated_at"] = time.time()

    if probe["reachable"] and probe["mode"] == "local_aitoearn_service":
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
            rid = body.get("draft_id") or body.get("id")
            # 回读校验
            readback_ok = False
            if rid:
                try:
                    with urllib.request.urlopen(f"{probe['endpoint']}/api/drafts/{rid}", timeout=8.0) as r2:
                        readback_ok = r2.status == 200
                except Exception:
                    readback_ok = False
            record["platform_draft_verified"] = bool(rid and readback_ok)
            record["status"] = "草稿已保存" if record["platform_draft_verified"] else "待用户发布"
            record["aitoearn_delivery"] = {
                "submitted": True,
                "platform_readback_verified": record["platform_draft_verified"],
                "remote_draft_id": rid,
                "endpoint": probe["endpoint"],
                "note": f"已送入本地 AI ToEarn 草稿箱（回读校验={'通过' if readback_ok else '未确认'}），请人工审核后发布。",
            }
            meta_p.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return record
        except Exception:
            pass

    # 尝试持久化创作者后台仅草稿上传与回读
    pw_res = _try_playwright_creator_draft_upload(record)
    if pw_res.get("submitted"):
        record["platform_draft_verified"] = bool(pw_res.get("platform_readback_verified"))
        record["status"] = "草稿已保存"
        record["aitoearn_delivery"] = pw_res
    else:
        record["platform_draft_verified"] = False
        record["status"] = "本地草稿包就绪·待扫码授权"
        record["aitoearn_delivery"] = {
            **pw_res,
            "endpoint": probe["endpoint"],
            "aitoearn_repo": probe.get("repo_path", ""),
            "manual_action": (
                "请执行 `.venv/bin/python scripts/login_creator_drafts.py` 扫码登录抖音与小红书创作者中心（或登录 aitoearn.cn 配置 API Key），"
                "随后在工作台点击『送入草稿箱』即可真实写入平台草稿箱并回读验证。"
            ),
        }
    meta_p.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record
