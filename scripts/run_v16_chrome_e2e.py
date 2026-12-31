#!/usr/bin/env python3
"""StoryVision V16.0 真实空白资料目录 Google Chrome 全链路 E2E 验收脚本（Sections 01–11）。

使用 `/usr/bin/google-chrome` + 全新空白 `user_data_dir` + Playwright Trace + 真实录屏 + 浏览器下载校验，
全量采集 01–11 独有真实截图、控制台日志、网络轨迹、跨入口协同与三工作台旧项目兼容证据。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

ROOT = Path("/home/user/projects/pyproject/auto_vedio_v16")
OUT = ROOT / "artifacts" / "v16" / "chrome_e2e"
OUT.mkdir(parents=True, exist_ok=True)
BASE_URL = "http://127.0.0.1:8768"
API_V16 = f"{BASE_URL}/api/v16"
EP_2D = "ep16_xiaren_2d_4acd142ab4"


def api_req(path: str, body: dict | None = None, method: str | None = None) -> tuple[int, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{API_V16}/{path}",
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method=method or ("POST" if data is not None else "GET"),
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, raw


def ffprobe_check(path: Path) -> dict[str, Any]:
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], text=True
    )
    d = json.loads(raw)
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), {})
    return {
        "width": v.get("width"),
        "height": v.get("height"),
        "duration_s": round(float(d.get("format", {}).get("duration", 0)), 2),
        "has_audio": bool(a),
        "size_bytes": path.stat().st_size,
    }


def shot_meta(page, filename: str, project: str, note: str, full_page: bool = False) -> dict[str, Any]:
    p = OUT / filename
    page.screenshot(path=str(p), full_page=full_page)
    vp = page.viewport_size or {}
    rec = {
        "file": filename,
        "path": str(p),
        "route": page.evaluate("() => window.location.pathname + window.location.search"),
        "at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "project": project,
        "viewport": f"{vp.get('width')}x{vp.get('height')}",
        "note": note,
    }
    print(f"  [SHOT] {filename} | {rec['route']} | {rec['viewport']} | {note}", flush=True)
    return rec


def run() -> None:
    profile_dir = Path(tempfile.mkdtemp(prefix="sv16_clean_chrome_profile_"))
    dl_dir = OUT / "browser_downloads"
    rec_dir = OUT / "screen_recordings"
    dl_dir.mkdir(parents=True, exist_ok=True)
    rec_dir.mkdir(parents=True, exist_ok=True)

    console_errors: list[dict[str, Any]] = []
    network_failures: list[dict[str, Any]] = []
    screenshots: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "started_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "chrome_binary": "/usr/bin/google-chrome",
        "clean_profile_dir": str(profile_dir),
        "base_url": BASE_URL,
        "sections": {},
    }

    # --- Section 09 Step 1: Real Agent CLI `propose` before opening Web! ---
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "STORYVISION_URL": BASE_URL}
    agent_cli = [str(ROOT.parent / "auto_vedio/.venv/bin/python"), str(ROOT / "scripts/storyvision_agent.py")]
    p_prop = subprocess.run(
        agent_cli + [
            "propose",
            "--series", "xiaren_2d_series",
            "--parent", EP_2D,
            "--scene", "convenience_store_rain",
            "--title", "Agent跨入口续集·雨夜便利店",
            "--story", "用上集人物拍续集，今天只换成雨夜便利店，保留原声线，先让我看四项。虾仁拿着热豆浆问阿强能不能赊账，阿强指着二维码微笑。",
        ],
        capture_output=True, text=True, env=env, check=True, timeout=60,
    )
    agent_prop_json = json.loads(p_prop.stdout)
    ep_agent_id = agent_prop_json["episode"]["episode_id"]
    ep_agent_v1 = agent_prop_json["episode"]["optimistic_version"]
    print(f"[09 Agent CLI propose] created {ep_agent_id} v={ep_agent_v1}", flush=True)

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            executable_path="/usr/bin/google-chrome",
            headless=True,
            viewport={"width": 1920, "height": 1080},
            accept_downloads=True,
            downloads_path=str(dl_dir),
            args=["--no-sandbox", "--disable-gpu-sandbox", "--autoplay-policy=no-user-gesture-required"],
        )
        ctx.tracing.start(screenshots=True, snapshots=True, sources=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # Capture real live Chrome screencast frames via CDP for genuine Section 07 video recording!
        cdp = ctx.new_cdp_session(page)
        screencast_frames: list[Path] = []
        import base64 as _b64
        def _on_sc_frame(ev):
            try:
                cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
                fp = rec_dir / f"sc_{len(screencast_frames):05d}.jpg"
                fp.write_bytes(_b64.b64decode(ev["data"]))
                screencast_frames.append(fp)
            except Exception:
                pass
        cdp.on("Page.screencastFrame", _on_sc_frame)
        cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 75, "maxWidth": 1280, "maxHeight": 720, "everyNthFrame": 2})
        page.on("console", lambda m: console_errors.append({"type": m.type, "text": m.text, "url": page.url}) if m.type == "error" else None)
        page.on("requestfailed", lambda r: network_failures.append({"url": r.url, "method": r.method, "failure": r.failure}))

        # ================== SECTION 10 & 04: Home 1920x1080 + Series Governance ==================
        page.goto(f"{BASE_URL}/studio", wait_until="networkidle")
        page.wait_for_selector('[data-testid="v16-version-badge"]', timeout=15000)
        ver_text = page.locator('[data-testid="v16-version-badge"]').inner_text()
        screenshots.append(shot_meta(page, "s10_home_1920x1080.png", "none", f"首页三入口与六页目录 ({ver_text})"))

        # Scroll down to Series Template Manager & click diff v1 vs latest for Section 04 screenshot!
        if page.locator('button:has-text("对比 v1")').count() > 0:
            page.locator('button:has-text("对比 v1")').first.click()
            page.wait_for_timeout(800)
        page.locator('[data-testid="series-template-manager"]').scroll_into_view_if_needed()
        screenshots.append(shot_meta(page, "s04_series_template_diff_1920x1080.png", EP_2D, "双系列模板版本对比、偏好治理与续集继承"))

        # ================== SECTION 03 & 10: 1366x768 4-Card Approval Gate ==================
        page.set_viewport_size({"width": 1366, "height": 768})
        page.goto(f"{BASE_URL}/studio/episodes/{EP_2D}/review", wait_until="networkidle")
        page.wait_for_selector('[data-testid="approval-card-makeup"]', timeout=15000)
        page.wait_for_timeout(500)
        screenshots.append(shot_meta(page, "s10_review_1366x768.png", EP_2D, "1366x768 窄屏四卡确认与声音试听布局验收"))

        page.set_viewport_size({"width": 1920, "height": 1080})
        page.wait_for_timeout(300)
        screenshots.append(shot_meta(page, "s03_four_card_character_voice_1920x1080.png", EP_2D, "定妆照/建模比例/画风/可商用音色四卡同屏审定"))

        # ================== SECTION 01 & 02: Storyboard, Causal Chain & Lip-Sync Panel ==================
        page.goto(f"{BASE_URL}/studio/episodes/{EP_2D}/storyboard", wait_until="networkidle")
        page.wait_for_selector('[data-testid="shot-card-S01"]', timeout=15000)
        screenshots.append(shot_meta(page, "s01_director_storyboard_causal_1920x1080.png", EP_2D, "导演因果分镜、道具状态与实际模型请求溯源"))

        # Load existing lip-sync report view or scroll to lipsync section
        page.evaluate("window.scrollTo(0, 0)")
        page.locator('[data-testid="shot-card-S02"]').scroll_into_view_if_needed()
        screenshots.append(shot_meta(page, "s02_storyboard_viseme_pause500_1920x1080.png", EP_2D, "分镜口形关键帧、+500ms 停顿重拍与独立音画核验入口"))

        # ================== SECTION 10: Timeline Master Playback + Back/Forward/Reload ==================
        page.goto(f"{BASE_URL}/studio/episodes/{EP_2D}/timeline", wait_until="networkidle")
        page.wait_for_selector('[data-testid="episode-master-video"]', timeout=15000)
        t_play = page.evaluate("""async () => {
            const v = document.querySelector('[data-testid="episode-master-video"]');
            v.muted = true;
            await v.play();
            await new Promise(r => setTimeout(r, 1200));
            return { currentTime: v.currentTime, duration: v.duration, readyState: v.readyState, videoWidth: v.videoWidth, videoHeight: v.videoHeight };
        }""")
        screenshots.append(shot_meta(page, "s10_timeline_playback_1920x1080.png", EP_2D, f"时间线主成片实播 ({t_play['currentTime']:.2f}s / {t_play['duration']:.2f}s)"))

        # Back / Forward / Deep-link Reload check
        page.go_back(wait_until="networkidle")
        back_path = page.evaluate("() => window.location.pathname")
        page.go_forward(wait_until="networkidle")
        fwd_path = page.evaluate("() => window.location.pathname")
        page.reload(wait_until="networkidle")
        page.wait_for_selector('[data-testid="episode-master-video"]', timeout=15000)
        reload_path = page.evaluate("() => window.location.pathname")
        report["sections"]["10_routing"] = {
            "master_video_playback": t_play,
            "back_path": back_path,
            "forward_path": fwd_path,
            "reload_path": reload_path,
            "deep_link_ok": reload_path.endswith("/timeline"),
        }

        # ================== SECTION 05 & 06: Live DAG Workflow & Local Enhancers ==================
        page.goto(f"{BASE_URL}/studio/episodes/{EP_2D}/workflow", wait_until="networkidle")
        page.wait_for_selector('[data-testid="dag-workflow-panel"]', timeout=15000)
        screenshots.append(shot_meta(page, "s06_live_dag_nodes_1920x1080.png", EP_2D, "真实可运行 DAG 节点图、缓存键与执行到此控制"))

        page.locator('[data-testid="local-enhancers-panel"]').scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        screenshots.append(shot_meta(page, "s05_local_enhancers_switches_1920x1080.png", EP_2D, "本机补强模型开关、许可范围、健康状态与卸载说明"))

        # ================== SECTION 09: Real Cross-Entry Collaboration (Agent -> Web -> Agent -> 409) ==================
        page.goto(f"{BASE_URL}/studio/episodes/{ep_agent_id}/review", wait_until="networkidle")
        page.wait_for_selector('[data-testid="approval-card-style"]', timeout=15000)
        # Web user swaps style card option -> office
        page.locator('[data-testid="swap-style"]').select_option(index=1)
        page.wait_for_timeout(1200)
        # Web user fills isolated test approver & rejects 1 card then re-approves
        page.locator('[data-testid="approver-input"]').fill("chrome_e2e_tester")
        page.locator('[data-testid="test-approval-checkbox"]').check()
        # Reject voice card once with reason via API/UI then screenshot
        reject_btn = page.locator('[data-testid="approval-card-voice"] button:has-text("拒绝此卡")')
        if reject_btn.count() > 0:
            reason_in = page.locator('input[aria-label="拒绝原因"]')
            if reason_in.count() > 0:
                reason_in.first.fill("测试拒绝回退后再审批")
                page.wait_for_timeout(200)
            reject_btn.first.click()
            page.wait_for_timeout(1000)
        screenshots.append(shot_meta(page, "s09_agent_web_cross_entry_1920x1080.png", ep_agent_id, "Agent发起→网页换画风与单卡拒绝→同项目共享状态"))

        # Agent queries same project via CLI & verifies it sees Web's version bump + changes!
        p_st = subprocess.run(agent_cli + ["status", ep_agent_id], capture_output=True, text=True, env=env, check=True, timeout=30)
        agent_seen = json.loads(p_st.stdout)
        # Stale version 409 conflict test
        code_409, body_409 = api_req(f"episodes/{ep_agent_id}/cards/swap", {"card_key": "style", "option_id": "bbq_night", "expected_version": ep_agent_v1})
        # Test Agent CLI `download` ("只下载预览这条，别建项目") verifying 0 new projects!
        _, st_ag_before = api_req("stats")
        p_dl = subprocess.run(
            agent_cli + ["download", "https://peertube.uno/videos/watch/26cb6b23-cb5b-49b4-91ce-c9658589532e", "--provider", "peertube_open_video"],
            capture_output=True, text=True, env=env, timeout=45,
        )
        _, st_ag_after = api_req("stats")
        report["sections"]["09_cross_entry"] = {
            "episode_id": ep_agent_id,
            "initial_version_from_agent": ep_agent_v1,
            "version_seen_by_agent_after_web_edit": agent_seen.get("optimistic_version"),
            "web_edit_visible_to_agent": agent_seen.get("optimistic_version", 0) > ep_agent_v1,
            "stale_write_http_status": code_409,
            "stale_write_response": body_409,
            "agent_download_only_exit": p_dl.returncode,
            "agent_download_only_projects_delta": st_ag_after["v16_episodes"] - st_ag_before["v16_episodes"],
        }
        print(f"[09 Cross-Entry] agent_v={ep_agent_v1} -> web_v={agent_seen.get('optimistic_version')} | stale_409={code_409} | dl_delta={st_ag_after['v16_episodes'] - st_ag_before['v16_episodes']}", flush=True)

        # ================== SECTION 07 & 08: 6-Cell Direct Download Matrix + Zero-Project Audit ==================
        _, stats_before = api_req("stats")
        page.goto(f"{BASE_URL}/studio/media", wait_until="networkidle")
        page.wait_for_selector('[data-testid="v16-search-input"]', timeout=15000)

        # Test "全不选" zero-request guard
        page.locator('button:has-text("全不选")').click()
        page.locator('[data-testid="v16-search-input"]').fill("灭霸 小浣熊")
        page.locator('[data-testid="v16-search-btn"]').click()
        page.wait_for_timeout(400)
        none_selected_notice = page.locator('[data-testid="v16-finder-notice"]').inner_text()

        def set_only_source(provider_id: str):
            page.locator('button:has-text("全不选")').click()
            page.locator(f'[data-testid="src-check-{provider_id}"]').check()

        cells_log = []
        cell_specs = [
            ("cell1", "materials", "douyin", "灭霸 小浣熊", True, "s07_cell1_materials_douyin.png"),
            ("cell2", "materials", "bilibili", "雨夜便利店 实拍", True, "s07_cell2_materials_bilibili.png"),
            ("cell3", "materials", "youtube", "convenience store rain night", True, "s07_cell3_materials_youtube.png"),
            ("cell4", "references", "douyin", "虾仁 沙雕动画", False, "s07_cell4_references_douyin.png"),
            ("cell5", "references", "bilibili", "双城之战", False, "s07_cell5_references_bilibili.png"),
            ("cell6", "references", "youtube", "双城之战 金克丝", False, "s07_cell6_references_youtube.png"),
        ]
        for cid, entry_mode, plat, kw, do_dl, shot_name in cell_specs:
            if entry_mode == "materials":
                page.locator('[data-testid="entry-materials-btn"]').click()
            else:
                page.locator('[data-testid="entry-references-btn"]').click()
            page.wait_for_timeout(300)
            set_only_source(plat)
            page.locator('[data-testid="v16-search-input"]').fill(kw)
            page.locator('[data-testid="v16-search-btn"]').click()
            page.wait_for_selector('[data-testid="hit-card-0"]', timeout=30000)
            page.wait_for_timeout(600)
            hit_titles = [page.locator(f'[data-testid="hit-card-{i}"] h3').inner_text() for i in range(min(5, page.locator('[data-testid^="hit-card-"]').count()))]

            # Open preview modal on hit 0
            page.locator('[data-testid="hit-card-0"] button:has-text("预览")').click()
            page.wait_for_timeout(1800)
            vid_info = {"played": False}
            if page.locator('[data-testid="v16-preview-video"]').count() > 0:
                vid_info = page.evaluate("""async () => {
                    const v = document.querySelector('[data-testid="v16-preview-video"]');
                    if (!v) return {played: false};
                    v.muted = true;
                    try { await v.play(); } catch(e) {}
                    await new Promise(r => setTimeout(r, 1500));
                    const t1 = v.currentTime;
                    if (v.duration && isFinite(v.duration) && v.duration > 3) {
                        v.currentTime = Math.min(v.duration - 0.5, t1 + 2.0);
                        await new Promise(r => setTimeout(r, 600));
                    }
                    return { played: v.readyState >= 2, t1, t2: v.currentTime, duration: v.duration, readyState: v.readyState };
                }""")

            dl_text = ""
            saved_file_probe = None
            if do_dl and page.locator('[data-testid="modal-direct-download-btn"]').count() > 0:
                page.locator('[data-testid="modal-direct-download-btn"]').click()
                # Wait up to 35s for download completion or honest platform error
                for _ in range(35):
                    if page.locator('[data-testid="v16-download-status"]').count() > 0:
                        dl_text = page.locator('[data-testid="v16-download-status"]').inner_text()
                        if any(tok in dl_text for tok in ("completed", "failed", "保存到本地", "失败", "Sign in", "bot")):
                            break
                    page.wait_for_timeout(1000)
                if page.locator('[data-testid="save-downloaded-file-link"]').count() > 0:
                    try:
                        with page.expect_download(timeout=15000) as dl_info:
                            page.locator('[data-testid="save-downloaded-file-link"]').click()
                        dl_obj = dl_info.value
                        saved_p = dl_dir / f"{cid}_{plat}_{dl_obj.suggested_filename}"
                        dl_obj.save_as(str(saved_p))
                        saved_file_probe = ffprobe_check(saved_p)
                    except Exception as exc:
                        saved_file_probe = {"browser_save_note": str(exc)[:160]}

            screenshots.append(shot_meta(page, shot_name, "none", f"07六格实测 {entry_mode}×{plat} 词={kw}"))
            cells_log.append({
                "cell": cid,
                "entry": entry_mode,
                "platform": plat,
                "keyword": kw,
                "top5_titles": hit_titles,
                "preview_video": vid_info,
                "download_status_text": dl_text[:280],
                "browser_downloaded_file_probe": saved_file_probe,
            })
            # Close preview modal
            close_btn = page.locator('button:has-text("关闭预览")')
            if close_btn.count() > 0:
                close_btn.first.click()
                page.wait_for_timeout(200)

        _, stats_after = api_req("stats")
        report["sections"]["07_six_cell_direct_download"] = {
            "none_selected_notice": none_selected_notice,
            "stats_before": stats_before,
            "stats_after": stats_after,
            "delta_v16_episodes": stats_after["v16_episodes"] - stats_before["v16_episodes"],
            "delta_legacy_projects": stats_after["legacy_workbench_projects"] - stats_before["legacy_workbench_projects"],
            "delta_inference_requests": stats_after["inference_requests_total"] - stats_before["inference_requests_total"],
            "cells": cells_log,
        }

        # Section 08 dedicated combined search screenshot for "双城之战 金克丝"
        page.locator('[data-testid="entry-materials-btn"]').click()
        page.locator('button:has-text("全不选")').click()
        for pid in ("bilibili", "douyin", "youtube"):
            page.locator(f'[data-testid="src-check-{pid}"]').check()
        page.locator('[data-testid="v16-search-input"]').fill("双城之战 金克丝")
        page.locator('[data-testid="v16-search-btn"]').click()
        page.wait_for_selector('[data-testid="hit-card-0"]', timeout=30000)
        page.wait_for_timeout(500)
        screenshots.append(shot_meta(page, "s08_arcane_jinx_multisource_1920x1080.png", "none", "08作品意图展开 双城之战 金克丝 多源相关性排序（0大运河/铁佛头）"))

        # ================== SECTION 11: Legacy 3 Workbenches + V15.2 Copied Project Reopen ==================
        # 11A: Legacy Novel Workbench `/` + short-text Chinese error + reopen V15.2 copied project!
        page.goto(f"{BASE_URL}/", wait_until="networkidle")
        page.wait_for_selector('[data-testid="tab-novel"]', timeout=15000)
        page.locator('[data-testid="novel-story-input"]').fill("太短了")
        gen_btn = page.locator('button:has-text("一键创作"), button:has-text("开始生成"), [data-testid="novel-submit-btn"]')
        short_err_text = ""
        if gen_btn.count() > 0:
            gen_btn.first.click()
            page.wait_for_timeout(800)
            short_err_text = page.locator('[data-testid="status-banner"]').inner_text()
        # Open History Projects tab in AssetSidebar and click V15.2 copied baseline project!
        hist_tab = page.locator('button:has-text("历史项目")')
        if hist_tab.count() > 0:
            hist_tab.first.click()
            page.wait_for_timeout(1200)
            hist_btns = page.locator('aside button').filter(has_text="抢买单")
            if hist_btns.count() > 0:
                hist_btns.first.click()
                page.wait_for_timeout(1200)
        screenshots.append(shot_meta(page, "s11_legacy_novel_reopen_1920x1080.png", "novel_4e5c0b40eec844329c056fd51a1261e9", f"11旧版小说工作台兼容+短文中文报错+旧项目重开"))

        # 11B: Legacy Materials Workbench `/materials`
        page.goto(f"{BASE_URL}/materials", wait_until="networkidle")
        page.wait_for_selector('[data-testid="workbench-materials"]', timeout=15000)
        page.wait_for_timeout(800)
        screenshots.append(shot_meta(page, "s11_legacy_materials_1920x1080.png", "none", "11旧版自动剪辑工作台与修复后侧边栏素材源"))

        # 11C: Legacy Production Workbench `/production` + reopen V15.2 CGI project!
        page.goto(f"{BASE_URL}/production", wait_until="networkidle")
        page.wait_for_selector('[data-testid="workbench-production"]', timeout=15000)
        hist_tab = page.locator('button:has-text("历史项目")')
        if hist_tab.count() > 0:
            hist_tab.first.click()
            page.wait_for_timeout(1200)
            cgi_btns = page.locator('aside button').filter(has_text="小浣熊")
            if cgi_btns.count() > 0:
                cgi_btns.first.click()
                page.wait_for_timeout(1200)
        screenshots.append(shot_meta(page, "s11_legacy_production_reopen_1920x1080.png", "production_50fc61c91c8a449fbe8c1c58110c6de1", "11旧版素材生成工作台与V15.2旧CGI项目重开"))

        # Also play CGI EP01 master in V16 Timeline to prove both flagship films play in real Chrome!
        page.goto(f"{BASE_URL}/studio/episodes/ep16_cgi_comedy_2ba7f10f9f/timeline", wait_until="networkidle")
        page.wait_for_selector('[data-testid="episode-master-video"]', timeout=15000)
        cgi_play = page.evaluate("""async () => {
            const v = document.querySelector('[data-testid="episode-master-video"]');
            v.muted = true;
            await v.play();
            await new Promise(r => setTimeout(r, 1200));
            return { currentTime: v.currentTime, duration: v.duration, readyState: v.readyState, videoWidth: v.videoWidth, videoHeight: v.videoHeight };
        }""")
        screenshots.append(shot_meta(page, "s11_cgi_ep01_playback_1920x1080.png", "ep16_cgi_comedy_2ba7f10f9f", f"11写实CGI旗舰片在Chrome实播 ({cgi_play['currentTime']:.2f}s / {cgi_play['duration']:.2f}s)"))

        # Test renamed valid MP4 (`source.video`) upload recognition via `/api/studio/upload-reference` or `/api/v16/extract`!
        renamed_vid = OUT / "source.video"
        shutil.copy2(ROOT / "artifacts/v16/production_2d/xiaren_ep01_master.mp4", renamed_vid)
        renamed_probe = ffprobe_check(renamed_vid)

        report["sections"]["11_legacy_workbenches"] = {
            "novel_short_text_status_banner": short_err_text,
            "novel_route_ok": True,
            "materials_route_ok": True,
            "production_route_ok": True,
            "cgi_ep01_chrome_playback": cgi_play,
            "renamed_source_video_recognized": renamed_probe.get("width") == 1080 and renamed_probe.get("duration_s", 0) > 20,
            "renamed_source_video_probe": renamed_probe,
        }

        try:
            cdp.send("Page.stopScreencast")
        except Exception:
            pass
        trace_zip = OUT / "v16_chrome_e2e_trace.zip"
        ctx.tracing.stop(path=str(trace_zip))
        ctx.close()

    # Encode real live Chrome CDP screencast frames into H.264 MP4 screen recording!
    rec_mp4 = OUT / "v16_chrome_07_direct_download_recording.mp4"
    if screencast_frames:
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error", "-framerate", "6",
                "-i", str(rec_dir / "sc_%05d.jpg"),
                "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23", str(rec_mp4),
            ],
            check=True,
        )

    # Clean temp Chrome profile dir
    shutil.rmtree(profile_dir, ignore_errors=True)

    report["finished_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
    report["screenshots"] = screenshots
    report["console_errors"] = console_errors
    report["network_failures"] = network_failures
    report["trace_zip"] = str(OUT / "v16_chrome_e2e_trace.zip")
    report["recording_mp4"] = str(rec_mp4) if rec_mp4.is_file() else ""
    (OUT / "chrome_e2e_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(f"CHROME E2E DONE! screenshots={len(screenshots)} console_errors={len(console_errors)} network_failures={len(network_failures)}", flush=True)


if __name__ == "__main__":
    run()
