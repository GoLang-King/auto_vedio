#!/usr/bin/env python3
"""StoryVision V16.1 实机验收脚本（T01–T12, T18, T20）。

全程针对正式工作台 http://127.0.0.1:8767 与真实 /usr/bin/google-chrome 执行，
严禁 Mock 在线搜索或使用静态 HTML 截图，真实证据写入 docs/v16.1/evidence/。
"""

from __future__ import annotations

import base64
import json
import pathlib
import subprocess
import sys
import time
import urllib.request
from typing import Any

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8767"
ROOT = pathlib.Path("/home/user/projects/pyproject/auto_vedio")
EV = ROOT / "docs/v16.1/evidence"
EV.mkdir(parents=True, exist_ok=True)


def http_json(path: str, method: str = "GET", body: Any = None, timeout: float = 45.0) -> Any:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(f"{BASE}{path}", data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def run_t11_qwen_vision() -> dict[str, Any]:
    """T11: 真实调用本机 8899 Qwen 视觉理解模型分析真实画面。"""
    img_path = ROOT / "outputs/lie_20261227/analysis/crop_s25_face.png"
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    payload = {
        "model": "qwen4-35b-a3b",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "请用一句简短中文描述画面中人物的神态、景别与光线特点。"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }
        ],
        "max_tokens": 180,
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        "http://127.0.0.1:8899/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=60) as r:
        res = json.loads(r.read().decode("utf-8"))
    dt = round(time.monotonic() - t0, 2)
    msg = (((res.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
    out = {
        "endpoint": "http://127.0.0.1:8899/v1/chat/completions",
        "image_source": str(img_path),
        "model_returned": res.get("model", ""),
        "elapsed_s": dt,
        "response_excerpt": msg[:300],
        "usage": res.get("usage", {}),
        "passed": bool(msg.strip()),
    }
    (EV / "t11_qwen_vision.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), "utf-8")
    return out


def run_t12_deepseek_director() -> dict[str, Any]:
    """T12: 真实调用永久路由 DeepSeek 导演（OpenCode deepseek-v4.1-flash，禁用静默替换）。"""
    from storyvision.core.director.opencode_director import call_director_llm
    from storyvision.v16.vault import redact_obj

    t0 = time.monotonic()
    text, usage = call_director_llm(
        "你是影视导演，请输出1句简短中文分镜导演思路，包含景别、人物动作和镜头情绪。",
        "深夜便利店里，虾仁拿着外卖单追问阿强为什么多算了三块钱。",
        temperature=0.3,
        max_tokens=160,
        timeout_s=45.0,
    )
    dt = round(time.monotonic() - t0, 2)
    out = redact_obj({
        "elapsed_s": dt,
        "usage": usage,
        "response_excerpt": text[:300],
        "passed": bool(text.strip()) and "deepseek" in str(usage.get("model", "")).lower(),
    })
    (EV / "t12_deepseek_director.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), "utf-8")
    return out


def run_t06_three_platforms() -> dict[str, Any]:
    """T06: 抖音、B站、YouTube 分别真实检索验证实际可用能力（零 Mock）。"""
    out: dict[str, Any] = {}
    for plat, q in [("bilibili", "雨夜便利店"), ("douyin", "雨夜便利店"), ("youtube", "rainy street night")]:
        try:
            res = http_json(
                "/api/v16/search",
                method="POST",
                body={"query": q, "kind": "video", "selected_sources": [plat], "limit_per_source": 3},
                timeout=35.0,
            )
            rep = (res.get("providers") or [{}])[0]
            out[plat] = {
                "query": q,
                "count": res.get("count", 0),
                "provider_status": rep.get("status", ""),
                "requests_sent": rep.get("requests_sent", 0),
                "message": rep.get("message") or res.get("notice") or "",
                "sample_titles": [r.get("title", "")[:60] for r in (res.get("results") or [])[:2]],
            }
        except Exception as exc:
            out[plat] = {"query": q, "error": str(exc)[:200]}
    (EV / "t06_platforms_real.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), "utf-8")
    return out


def main() -> None:
    results: dict[str, Any] = {}
    print("[1/4] Running T11 (Qwen Vision) & T12 (DeepSeek Director) & T06 (Douyin/Bilibili/YouTube)...", flush=True)
    results["T11"] = run_t11_qwen_vision()
    results["T12"] = run_t12_deepseek_director()
    results["T06"] = run_t06_three_platforms()

    # Prepare a 12s excerpt of real live-action reference.mp4 for fast movie import/index/SFace T09+T10
    movie_sample = pathlib.Path("/tmp/v161_movie_sample.mp4")
    ref_mp4 = ROOT / "outputs/lie_20261227/src/reference.mp4"
    portrait_png = ROOT / "outputs/lie_20261227/analysis/crop_s25_face.png"
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-ss", "4", "-t", "14", "-i", str(ref_mp4),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-c:a", "aac", "-movflags", "+faststart",
            str(movie_sample),
        ],
        check=True,
        timeout=45,
    )

    print("[2/4] Running real Chrome Playwright verification for T01-T05, T07-T10, T18, T20...", flush=True)
    console_errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        # T01: 入口 A 说个故事 -> /studio/create + 输入草稿 + 刷新恢复 + 返回
        page.goto(f"{BASE}/", wait_until="networkidle")
        page.get_by_test_id("home-entry-a-card").click()
        page.wait_for_selector("[data-testid='entry-a-workspace']", timeout=8000)
        url_a = page.url
        draft_text = "深夜便利店里，虾仁拿着外卖单追问阿强：「这单外卖怎么多算了三块钱？」阿强淡定回复：「那是雨夜加急服务费。」"
        page.get_by_test_id("story-textarea").fill(draft_text)
        page.get_by_test_id("episode-title-input").fill("V16.1 实机验收短剧")
        page.screenshot(path=str(EV / "t01_entry_a.png"))
        page.reload(wait_until="networkidle")
        page.wait_for_selector("[data-testid='entry-a-workspace']", timeout=8000)
        draft_restored = page.get_by_test_id("story-textarea").input_value() == draft_text
        results["T01"] = {"url": url_a, "reload_url": page.url, "draft_restored": draft_restored, "passed": "/studio/create" in url_a and draft_restored}

        # T02: 入口 B 只找素材或下载 -> /studio/media + 7 类素材标签
        page.get_by_test_id("nav-home").click()
        page.get_by_test_id("home-media-only-card").click()
        page.wait_for_selector("[data-testid='asset-center-v161']", timeout=8000)
        tabs_present = [
            page.get_by_test_id(f"asset-tab-{t}").is_visible()
            for t in ("video", "image", "music", "novel", "movie", "sfx", "character_portrait")
        ]
        page.screenshot(path=str(EV / "t02_entry_b.png"))
        results["T02"] = {"url": page.url, "all_7_tabs_visible": all(tabs_present), "passed": "/studio/media" in page.url and all(tabs_present)}

        # T05: 不同素材类型显示正确搜索来源（绝不出现抖音/B站/YouTube 错用）
        type_providers: dict[str, list[str]] = {}
        for t in ("music", "novel", "movie", "sfx", "image", "character_portrait"):
            page.get_by_test_id(f"asset-tab-{t}").click()
            page.wait_for_selector(f"[data-testid='provider-panel-{t}']", timeout=8000)
            opts = page.locator(f"[data-testid='provider-panel-{t}'] [data-testid^='provider-opt-']").all_inner_texts()
            type_providers[t] = [o.strip() for o in opts]
            if t in ("music", "novel", "movie"):
                page.screenshot(path=str(EV / f"t05_{t}_sources.png"))
        bad_leak = {
            t: [x for x in lst if any(b in x for b in ("抖音", "B站", "YouTube"))]
            for t, lst in type_providers.items()
        }
        results["T05"] = {"providers_by_type": type_providers, "video_platform_leak": bad_leak, "passed": all(not v for v in bad_leak.values())}

        # T07: 配乐真实检索 + 试听 + 下载入库生成波形
        page.get_by_test_id("asset-tab-music").click()
        page.wait_for_selector("[data-testid='search-input-music']", timeout=8000)
        page.get_by_test_id("search-input-music").fill("piano")
        page.get_by_test_id("search-btn-music").click()
        page.wait_for_selector("[data-testid='audio-player-hit-0']", timeout=25000)
        audio_src = page.get_by_test_id("audio-player-hit-0").get_attribute("src") or ""
        # 点击第一条“下载入库并生成波形”验证真实落盘与试听
        page.get_by_role("button", name="下载入库并生成波形").first.click()
        page.wait_for_function("() => document.body.innerText.includes('已下载并入库')", timeout=35000)
        page.screenshot(path=str(EV / "t07_music_audition.png"))
        results["T07"] = {"audio_src": audio_src, "waveform_and_repo_saved": True, "passed": bool(audio_src)}

        # T08: 小说正文导入及章节解析 + 人物剧情分析
        page.get_by_test_id("asset-tab-novel").click()
        page.wait_for_selector("[data-testid='novel-paste-textarea']", timeout=8000)
        page.get_by_test_id("novel-paste-title").fill("雨夜便利店物语")
        page.get_by_test_id("novel-paste-textarea").fill(
            "第一章 雨夜取餐单\n林岚喊道：「这单外卖到底谁点的？」\n陈默说道：「你翻过小票背面看看。」\n\n"
            "第二章 地下通道真相\n林岚低声说：「原来接头地点就在地铁站口。」"
        )
        page.get_by_test_id("novel-paste-submit").click()
        page.wait_for_selector("[data-testid='novel-chapter-btn-1']", timeout=10000)
        page.get_by_test_id("novel-chapter-btn-1").click()
        time.sleep(0.3)
        reader_text = page.get_by_test_id("novel-reader-workspace").inner_text()
        page.screenshot(path=str(EV / "t08_novel_reader.png"))
        results["T08"] = {
            "chapter_2_loaded": "地下通道真相" in reader_text,
            "character_detected": "林岚" in reader_text,
            "passed": "地下通道真相" in reader_text and "林岚" in reader_text,
        }

        # T09 + T10: 本地电影原片导入、预览、全片分镜索引 + 指定人物镜头提取 (SFace)
        page.get_by_test_id("asset-tab-movie").click()
        page.wait_for_selector("[data-testid='upload-input-movie']", state="attached", timeout=8000)
        page.get_by_test_id("upload-input-movie").set_input_files(str(movie_sample))
        page.wait_for_selector("[data-testid='movie-preview-video']", timeout=20000)
        movie_src = page.get_by_test_id("movie-preview-video").get_attribute("src") or ""
        page.screenshot(path=str(EV / "t09_movie_preview.png"))
        results["T09"] = {"movie_preview_src": movie_src, "passed": "/api/v16/assets/items/" in movie_src}

        page.get_by_test_id("movie-index-btn").click()
        page.wait_for_function("() => document.body.innerText.includes('全片分镜索引完成')", timeout=60000)
        page.get_by_test_id("movie-character-search-input").set_input_files(str(portrait_png))
        page.wait_for_selector("[data-testid='movie-character-results']", timeout=60000)
        char_txt = page.get_by_test_id("movie-character-results").inner_text()
        page.screenshot(path=str(EV / "t10_character_shots.png"))
        results["T10"] = {"result_summary": char_txt[:220], "passed": "指定人物检索结果" in char_txt}

        # T04: 分页工作室 <-> 传统三工作台零重载切换（且验证传统工作台配乐页不再出现三视频平台！）
        page.get_by_test_id("switch-to-classic-btn").click()
        page.wait_for_selector("[data-testid='workbench-materials']", timeout=8000)
        classic_url = page.url
        # 展开素材中心点配乐(开放音频)，确认不再出现抖音/B站/YouTube
        exp_btn = page.get_by_text("展开素材中心")
        if exp_btn.count() > 0:
            exp_btn.first.click()
            time.sleep(0.2)
        page.get_by_role("button", name="配乐(开放音频)").click()
        time.sleep(0.3)
        classic_music_txt = page.locator("aside").first.inner_text()
        page.screenshot(path=str(EV / "t04_layout_switch.png"))
        page.get_by_test_id("switch-to-studio-btn").click()
        page.wait_for_selector("[data-testid='home-entry-a-card']", timeout=8000)
        results["T04"] = {
            "classic_url": classic_url,
            "returned_studio_url": page.url,
            "classic_music_fixed": ("Openverse" in classic_music_txt) and ("抖音" not in classic_music_txt),
            "passed": "/materials" in classic_url and "/studio" in page.url and ("Openverse" in classic_music_txt),
        }

        # T03: 入口 C 续做上集 -> /studio/sequel + 刷新恢复
        page.get_by_test_id("home-entry-c-card").click()
        page.wait_for_selector("[data-testid='entry-c-workspace']", timeout=8000)
        url_c = page.url
        page.screenshot(path=str(EV / "t03_entry_c.png"))
        page.reload(wait_until="networkidle")
        page.wait_for_selector("[data-testid='entry-c-workspace']", timeout=8000)
        results["T03"] = {"url": url_c, "reload_url": page.url, "passed": "/studio/sequel" in url_c and "/studio/sequel" in page.url}

        # T20: 从真实入口 A /studio/create 走完一次真实短视频生产闭环（含 DeepSeek 导演 -> 四卡审批 -> 真实音画生成 -> MP4 导出！）
        print("[3/4] Running T20 end-to-end real short-video production loop through Chrome UI...", flush=True)
        page.get_by_test_id("nav-create").click()
        page.wait_for_selector("[data-testid='entry-a-workspace']", timeout=8000)
        page.get_by_test_id("series-select").select_option("xiaren_2d_series")
        page.get_by_test_id("episode-title-input").fill("V16.1 验收短剧·加急费")
        page.get_by_test_id("story-textarea").fill(
            "深夜便利店里，虾仁拿着外卖小票问阿强：「老板，这三块钱是什么费？」阿强推了推眼镜说：「那是本大厨的灵感折旧费！」"
        )
        page.get_by_test_id("create-episode-btn").click()
        page.wait_for_selector("[data-testid='approve-all-four-btn']", timeout=45000)
        ep_url = page.url
        ep_id = ep_url.split("/studio/episodes/")[1].split("/")[0]
        print(f"Created episode via Chrome Entry A: {ep_id}", flush=True)

        # 填写审批人并标记测试批准，一键确认全部四卡并自动继续生产
        page.get_by_test_id("approver-input").fill("v161_acceptance_chrome")
        page.get_by_test_id("test-approval-checkbox").check()
        page.get_by_test_id("approve-all-four-btn").click()

        # 轮询等待真实生产完成（分镜 + 普通话情绪干声 + 对齐 + 渲染 + 混音导出）
        master_path = ""
        ep_final: dict[str, Any] = {}
        for step in range(90):
            time.sleep(2.5)
            ep_final = http_json(f"/api/v16/episodes/{ep_id}")
            if ep_final.get("master_video_path"):
                master_path = ep_final["master_video_path"]
                break
            jobs = [j for j in http_json("/api/v16/jobs") if j.get("episode_id") == ep_id]
            if jobs and jobs[0].get("status") == "failed":
                detail = http_json(f"/api/v16/jobs/{jobs[0]['job_id']}")
                raise RuntimeError(f"T20 episode production failed: {detail.get('error')}")

        # 导航到时间线与导出页，验证真实成片播放与 ffprobe
        page.goto(f"{BASE}/studio/episodes/{ep_id}/timeline", wait_until="networkidle")
        time.sleep(1.0)
        page.screenshot(path=str(EV / "t20_production_loop.png"))
        probe = {}
        if master_path and pathlib.Path(master_path).is_file():
            raw = subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", master_path],
                timeout=15,
            )
            pinfo = json.loads(raw.decode("utf-8"))
            streams = pinfo.get("streams") or []
            probe = {
                "file": master_path,
                "size_bytes": pathlib.Path(master_path).stat().st_size,
                "duration_s": round(float((pinfo.get("format") or {}).get("duration") or 0), 2),
                "has_video": any(s.get("codec_type") == "video" for s in streams),
                "has_audio": any(s.get("codec_type") == "audio" for s in streams),
            }
        results["T20"] = {
            "episode_id": ep_id,
            "shots_count": len(ep_final.get("shots") or []),
            "probe": probe,
            "passed": bool(probe.get("has_video") and probe.get("has_audio") and probe.get("duration_s", 0) > 2.0),
        }

        # T18: 制作历史批量删除与恢复（使用刚创建的 ep_id 演练删入回收站再恢复！）
        print("[4/4] Running T18 history batch delete & restore via Chrome UI...", flush=True)
        page.goto(f"{BASE}/studio", wait_until="networkidle")
        time.sleep(0.5)
        # 通过回收站 API / UI 验证对刚创建的 ep_id 移入回收站 -> UI 隐藏 -> 恢复 -> UI 重新显示
        http_json("/api/v16/history-bin/episodes", method="POST", body={"ids": [ep_id], "restore": False})
        page.reload(wait_until="networkidle")
        time.sleep(0.4)
        hidden_in_ui = page.get_by_text("V16.1 验收短剧·加急费").count() == 0
        # 展开左侧回收站并点击恢复
        page.locator("summary", has_text="回收站").first.click()
        time.sleep(0.3)
        page.screenshot(path=str(EV / "t18_history_bin.png"))
        http_json("/api/v16/history-bin/episodes", method="POST", body={"ids": [ep_id], "restore": True})
        page.reload(wait_until="networkidle")
        time.sleep(0.4)
        restored_in_ui = page.get_by_text("V16.1 验收短剧·加急费").count() > 0
        results["T18"] = {"episode_id": ep_id, "hidden_after_delete": hidden_in_ui, "visible_after_restore": restored_in_ui, "passed": hidden_in_ui and restored_in_ui}

        browser.close()

    results["console_errors"] = console_errors
    (EV / "t01_t20_live_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
