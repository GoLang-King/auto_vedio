from __future__ import annotations

import importlib
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from storyvision.core.director import reference
from storyvision.core.editors.dewatermark import detect_watermark_regions, dewatermark_video
from storyvision.core.pipeline.material_edit import Beat, EditBrief, edit_material
from storyvision.core.pipeline.shot_splitter import detect_shot_boundaries, split_video_into_shots
from storyvision.core.pipeline.transcript_index import default_srt_from_references, index_media_segments, segments_to_srt
from storyvision.core.workflow.comfy_graph import export_workflow_graph, parse_imported_workflow
from storyvision.core.workflow.visual_patches import (
    compile_patch_ffmpeg_filter,
    compile_patch_prompt,
    probe_comfyui_bridge,
)


def test_vlm_settings_falls_back_to_yaml_and_llm(monkeypatch):
    """P0: 即使未设 STORYVISION_VLM_* 环境变量，也能自动回退到本机配置的多模态 VLM。"""
    monkeypatch.delenv("STORYVISION_VLM_BASE_URL", raising=False)
    monkeypatch.delenv("STORYVISION_VLM_MODEL", raising=False)
    monkeypatch.delenv("STORYVISION_VLM_API_KEY", raising=False)
    cfg = reference.vlm_settings()
    assert cfg["base_url"].startswith("http://127.0.0.1:")
    assert cfg["model"]


def test_auto_director_brief_template_and_api(monkeypatch, tmp_path):
    """需求 6: 基于已分析视觉参考片生成默认中文导演要求，LLM 不可用时优雅走模板保底。"""
    from fastapi.testclient import TestClient
    import storyvision.api.app as web_app
    import storyvision.api.studio as studio

    monkeypatch.setattr(web_app, "ARTIFACTS", tmp_path)
    rid = "va1b2c3d4e5f60708"
    rdir = tmp_path / "_references" / rid
    rdir.mkdir(parents=True)
    studio._save(rdir / "state.json", {"status": "done"})
    studio._save(rdir / "analysis.json", {
        "mode": "measured+vision",
        "palette": {"shadows": "#111820", "midtones": "#455566", "highlights": "#ccd8e0"},
        "median_shot_seconds": 3.2,
        "estimated_cuts": 8,
        "visual": {
            "medium": "80年代经典手绘二维动画，纸纹与墨线质感",
            "character_design": "古典清瘦人物比例，淡红腮红与平涂上色",
            "sets": "昏暗木质书斋与微弱灯笼光影",
            "lighting": "暖黄灯笼与青蓝窗光冷暖对照",
            "lens_and_framing": "近景特写与中景交替，节奏沉稳",
            "grade_and_texture": "轻度泛黄旧胶片纸纹，禁止3D塑料高光",
            "expression": "克制含蓄的眼神与微动作表演",
        },
    })
    # 模拟 LLM 离线验证模板保底同样输出高质量中文导演要求
    monkeypatch.setattr("storyvision.core.models.llm._chat", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    client = TestClient(web_app.app)
    resp = client.post("/api/references/director-brief", json={"references": [{"id": rid, "role": "overall"}], "title": "聊斋试拍"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "template"
    assert "手绘二维动画" in data["brief"]
    assert "3.2 秒" in data["brief"]


def test_comfyui_workflow_presets_patches_and_roundtrip(tmp_path):
    """需求 2: ComfyUI 风格工作流预设、视觉增强补丁、节点图导出与导入复用闭环。"""
    from fastapi.testclient import TestClient
    import storyvision.api.app as web_app
    import storyvision.api.studio as studio

    prompt_boost = compile_patch_prompt("anime_cel", ["vlm_continuity_lock", "edge_sharpen"])
    assert "hand-drawn 2D cel animation" in prompt_boost
    assert "visual continuity" in prompt_boost
    vf = compile_patch_ffmpeg_filter("cinema_film", ["edge_sharpen", "color_punch"])
    assert "unsharp=" in vf and "noise=" in vf and "vignette=" in vf and "eq=" in vf
    # finish_filter 必须透传 patch_filter
    assert "unsharp=" in reference.finish_filter({"patch_filter": vf})

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(web_app, "ARTIFACTS", tmp_path)
    try:
        wd = tmp_path / "swf00000000000001"
        studio._save(wd / "input/studio.json", {
            "mode": "novel", "title": "工作流测试", "style_route": "animation",
            "quality": "detail", "profile": "720p", "workflow_preset": "anime_cel",
            "visual_patches": ["vlm_continuity_lock", "edge_sharpen"],
            "brief": "手绘复古动画风", "notes": "保留纸纹", "audio_mode": "auto",
            "shot_seeds": {"clip:S01": 42},
        })
        studio._save(wd / "input/plan.json", {"requested_model": "qwen4-35b-a3b", "bible": {"title": "工作流测试", "shots": [{"shot_id": "S01"}]}})
        studio._save(wd / "studio_state.json", {"status": "done"})
        graph = export_workflow_graph(wd)
        assert graph["schema"] == "storyvision.comfy_workflow.v1"
        assert len(graph["nodes"]) == 6 and len(graph["links"]) == 7

        client = TestClient(web_app.app)
        assert client.get("/api/workflow/comfy").status_code == 200
        exp = client.get(f"/api/studio/{wd.name}/workflow")
        assert exp.status_code == 200
        imp = client.post("/api/workflow/import", json=exp.json())
        assert imp.status_code == 200
        parsed = imp.json()
        assert parsed["workflow_preset"] == "anime_cel"
        assert parsed["visual_patches"] == ["vlm_continuity_lock", "edge_sharpen"]
        assert parsed["style_route"] == "animation"
        assert parsed["brief"] == "手绘复古动画风"
    finally:
        monkeypatch.undo()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_dewatermark_and_shot_splitting_pipeline(tmp_path):
    """需求 3 & 9: 模拟带右上角水印的双镜头拼接视频 → 自动去水印 → 自动拆镜 → 去水印拼装成片。"""
    # 构造 5 秒两段明显不同画面的视频（前 2.5s 蓝底白角标，后 2.5s 橙底白角标）模拟平台剪辑视频
    clip_a = tmp_path / "a.mp4"
    clip_b = tmp_path / "b.mp4"
    joined = tmp_path / "platform_edit.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=480x360:d=2.5:r=24",
         "-vf", "drawbox=x=380:y=10:w=88:h=24:color=white@0.95:t=fill",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip_a)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "smptebars=s=480x360:d=2.5:r=24",
         "-vf", "drawbox=x=380:y=10:w=88:h=24:color=white@0.95:t=fill",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip_b)],
        check=True,
    )
    list_txt = tmp_path / "list.txt"
    list_txt.write_text(f"file '{clip_a}'\nfile '{clip_b}'\n", encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(list_txt),
         "-f", "lavfi", "-i", "sine=f=440:d=5",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(joined)],
        check=True,
    )

    # 1) 验证去水印管线真实应用 delogo + 边角清理
    cleaned = tmp_path / "cleaned.mp4"
    dw = dewatermark_video(joined, cleaned, platform="douyin", force_edge_clean=True)
    assert dw["applied"] is True
    assert "tl" in dw["regions"] and "br" in dw["regions"]
    assert dw["edge_crop"] is True
    assert cleaned.is_file() and cleaned.stat().st_size > 1024

    # 2) 验证平台视频自动去水印并拆成 >= 2 个独立镜头（含缩略图）
    bin_dir = tmp_path / "bin"
    split = split_video_into_shots(joined, bin_dir, title="抖音混剪样片", platform="bilibili", dewatermark=True, max_shots=6)
    assert split["dewatermark"]["applied"] is True
    assert len(split["shots"]) >= 2
    assert all((bin_dir / s["file"]).is_file() for s in split["shots"])
    assert all((bin_dir / "_thumbs" / s["thumb"]).is_file() for s in split["shots"])

    # 3) 验证拆镜索引自动生成默认 SRT 与精准拼装成片（含去水印记录）
    seg_items = index_media_segments(bin_dir, topic="二次混剪")
    srt_default = segments_to_srt(seg_items)
    assert "-->" in srt_default
    beats = [
        Beat(query=s["title"], caption=s["title"], seconds=s["duration"], source_file=s["file"], start_s=0.0, end_s=s["duration"])
        for s in split["shots"][:2]
    ]
    out_dir = tmp_path / "assembled"
    rep = edit_material(EditBrief(title="二次拆镜拼装", beats=beats), out_dir, local=bin_dir, own=True, commons=False, dewatermark=True)
    assert rep["qc"] == "PASS" and rep["shots"] == 2
    edl = json.loads((out_dir / "edl.json").read_text("utf-8"))
    assert all("dewatermark" in row for row in edl["timeline"])


def test_novel_search_hides_broken_source_warnings_when_results_succeed(monkeypatch):
    """需求 5: 搜索已成功返回可用书源结果时，不再把个别失效书源的 404/403 噪音暴露到前端 warnings。"""
    from storyvision.adapters.crawlers import novels

    novels._search_cache.clear()
    monkeypatch.setattr(novels, "_sources_map", lambda: {"shuhaige": {"name": "书海阁"}})
    monkeypatch.setattr(novels, "_search_sites", lambda: ["shuhaige", "ixdzs8"])
    monkeypatch.setattr(
        novels,
        "_post_json",
        lambda path, payload, timeout=45: {
            "sites": ["shuhaige"],
            "warnings": [
                {"site": "alicesw", "error": "http 404 for https://www.alicesw1.homes/search.html?q=test"},
                {"site": "novalpie", "error": "<!doctype html>Attention Required Cloudflare 403"},
            ],
            "results": [
                {"title": "聊斋志异", "author": "蒲松龄", "primary": {"site": "shuhaige", "book_id": "12345", "url": "https://example.com/12345"}}
            ],
        },
    )
    res = novels.search_novels("聊斋志异", limit=5)
    assert len(res["results"]) == 1
    assert res["warnings"] == []
    assert len(res["skipped_sources"]) == 2
    # 确认 alicesw 与 novalpie 已被短期拉黑跳过
    assert "alicesw" in novels._UNHEALTHY_DEFAULT_SITES
    assert "novalpie" in novels._runtime_skip_sites


def test_default_srt_from_references_and_ui_elements():
    """需求 4/7/8/9: 验证参考片默认 SRT 生成与前端工作台所有新增控件存在。"""
    from fastapi.testclient import TestClient
    import storyvision.api.app as web_app

    ref_srt = default_srt_from_references([{"median_shot_seconds": 3.0, "visual": {"sets": "江南雨夜茶室", "lighting": "暖黄灯笼"}}], topic="雨夜品茶")
    assert ref_srt["step_seconds"] == 3.0
    assert "-->" in ref_srt["default_srt"]

    client = TestClient(web_app.app)
    assert client.get("/").status_code == 200
    assert "StoryVision V16.0" in client.get("/").text
    # Archived HTML remains a regression fixture. Its URL now leads to the React app.
    assert client.get("/legacy", follow_redirects=False).headers["location"] == "/materials"
    html = (Path(__file__).resolve().parents[1] / "src/storyvision/api/static/studio.html").read_text("utf-8")
    for marker in (
        'id="brief-auto-btn"',
        'id="comfy-workflow-panel"',
        'id="workflow-preset"',
        'id="visual-patches"',
        'id="workflow-import-btn"',
        'id="edit-platform-q"',
        'id="edit-platform-btn"',
        'id="edit-dewatermark"',
        '退出历史/清空草稿',
    ):
        assert marker in html, f"missing {marker}"
    assert "载入试拍小说" not in html, "V11.4 要求彻底删除载入试拍小说按钮"
    assert (Path(__file__).parent / "fixtures" / "sample_novel.json").is_file()
    css = client.get("/crawler.css").text
    assert ".crawl-results>*{flex-shrink:0}" in css


def test_reference_video_playback_duration_progress_and_trace(monkeypatch, tmp_path):
    """验证参考视频流式播放、自定义目标时长（多镜拆解）、实时进度 ETA 与参考生效溯源。"""
    from fastapi.testclient import TestClient
    import storyvision.api.app as web_app
    import storyvision.api.studio as studio
    from storyvision.core import resources
    # This test exercises prompt planning and media trace. Host-pressure
    # rejection is covered independently in test_resource_admission.py.
    monkeypatch.setattr(resources, "host_resources", lambda: {
        "ram_total_mib": 24000, "ram_available_mib": 6000, "pressure": {},
    })

    monkeypatch.setattr(web_app, "ARTIFACTS", tmp_path)
    rid = "v0011223344556677"
    rdir = tmp_path / "_references" / rid
    rdir.mkdir(parents=True)
    (rdir / "source.video").write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")
    studio._save(rdir / "state.json", {"status": "done"})
    studio._save(rdir / "analysis.json", {
        "mode": "measured+vision",
        "frames_analyzed": 10,
        "palette": {"shadows": "#12151c", "midtones": "#4a5360", "highlights": "#dce2ea"},
        "luma_10_50_90": [0.12, 0.48, 0.86],
        "chroma": 0.22,
        "median_shot_seconds": 3.5,
        "visual": {
            "medium": "手绘二维国风动画",
            "character_design": "清瘦古典人物",
            "sets": "昏暗木质书斋",
            "lighting": "暖黄灯笼侧光",
            "lens_and_framing": "中近景交替",
            "grade_and_texture": "泛黄纸纹低饱和",
            "expression": "克制沉静微表情",
            "pacing_and_cuts": "稳健中速切换",
            "frame_observations": "第1帧见暖光纸窗；第5帧见近景侧脸。",
        },
    })
    client = TestClient(web_app.app)
    # 1) 参考视频直接可播放
    vresp = client.get(f"/api/references/{rid}/video")
    assert vresp.status_code == 200
    assert "video/mp4" in vresp.headers["content-type"]

    # 2) 直接提示词模式设定 30s 目标总时长 → 拆成多镜总长约 30s，且带 reference_trace 与 progress
    resp = client.post("/api/studio", json={
        "mode": "prompt",
        "title": "30秒自定义时长实测",
        "prompt": "雨夜江南木质茶室里青瓷茶壶缓缓斟茶，水汽氤氲，暖黄灯笼映照竹影，电影质感。",
        "references": [{"id": rid, "role": "overall"}],
        "target_duration_s": 30,
    })
    assert resp.status_code == 202
    tid = resp.json()["task_id"]
    # 等待后台 prompt 规划快速结束
    detail = None
    for _ in range(30):
        detail = client.get(f"/api/studio/{tid}").json()
        if detail["status"] == "prompts":
            break
    assert detail and detail["status"] == "prompts"
    assert detail["target_duration_s"] == 30.0
    shots = detail["plan"]["bible"]["shots"]
    assert len(shots) >= 4
    total_dur = sum(float(s["duration"]) for s in shots)
    assert 24.0 <= total_dur <= 36.0
    # 3) 参考生效溯源透明呈现
    trace = detail["reference_trace"]
    assert trace["active"] is True
    assert trace["references"][0]["frames_analyzed"] == 10
    assert "eq=" in trace["ffmpeg_filter"]
    assert "Reference 1" in trace["prompt_block"]
    assert "progress" in detail

    # 4) 前端 HTML/JS 关键控件校验（独立参考配额、时长按钮、进度条）
    # Archived HTML remains a regression fixture. Its URL now leads to the React app.
    assert client.get("/legacy", follow_redirects=False).headers["location"] == "/materials"
    html = (Path(__file__).resolve().parents[1] / "src/storyvision/api/static/studio.html").read_text("utf-8")
    for marker in ('id="novel-target-dur"', 'id="edit-target-dur"', 'id="novel-progress"', 'id="edit-progress"', 'id="ref-quota-badge"'):
        assert marker in html
    js = client.get("/studio.js").text
    assert 'storyvision.references.materials.v1' in js
    assert 'storyvision.references.novel.v1' in js


def test_ten_min_duration_eta_comfy_runner_and_crawler_persistence(monkeypatch, tmp_path):
    """覆盖 10 分钟(600s)时长上限、不抖动 ETA、ComfyUI API 图构建、混动渲染模式及前端持久态标记。"""
    from fastapi.testclient import TestClient
    from storyvision.api import app as web_app
    from storyvision.api import studio as studio_mod
    from storyvision.core.workflow.comfy_runner import build_keyframe_workflow

    monkeypatch.setattr(web_app, "ARTIFACTS", tmp_path)

    # 1) PlanInput 放宽至 1200s（20 分钟，支持 15 分钟剧场版）并拒绝 1201s；MaterialTask 支持 600s
    p_ok = studio_mod.PlanInput(
        mode="prompt", prompt="test prompt text", target_duration_s=900,
        render_mode="hybrid", aspect="16:9", keyframe_backend="comfyui",
    )
    assert p_ok.target_duration_s == 900
    assert p_ok.render_mode == "hybrid"
    assert p_ok.aspect == "16:9"
    assert p_ok.keyframe_backend == "comfyui"
    m_ok = web_app.MaterialTask(topic="大象席地而坐", target_duration_s=600, aspect="16:9-hd")
    assert m_ok.target_duration_s == 600
    assert m_ok.aspect == "16:9-hd"
    with pytest.raises(Exception):
        studio_mod.PlanInput(mode="prompt", prompt="test", target_duration_s=1201)
    with pytest.raises(Exception):
        web_app.MaterialTask(topic="test", target_duration_s=601)

    # 2) _studio_progress 超出预估时长时返回 eta_s == -1（不再 2s↔1s 弹跳），排队时不伪造高百分比
    q_prog = studio_mod._studio_progress(
        {"status": "planning", "phase": "排队", "started_at": 0.0, "updated_at": 0.0}, None, {},
    )
    assert q_prog["pct"] == 5 and q_prog["eta_s"] == -1
    exp_prog = studio_mod._studio_progress(
        {"status": "running", "phase": "export", "started_at": 1.0, "updated_at": 1.0,
         "sub_pct": 88, "sub_eta_s": 5.0, "sub_updated_at": 1.0, "sub_detail": "正在收尾"},
        {"bible": {"shots": [{"shot_id": "S01"}]}}, {},
    )
    assert exp_prog["pct"] == 88 and exp_prog["eta_s"] == -1

    # 3) ComfyUI 工作流节点图构建（含 LoRA 与 VAE 补丁）
    wf = build_keyframe_workflow("2D ink wash", ckpt="DreamShaper8_LCM.safetensors",
                                 lora="ink_xiakexing.safetensors", vae="sdxl_vae_fp16_fix.safetensors", clip_skip=2)
    assert wf["1"]["inputs"]["ckpt_name"] == "DreamShaper8_LCM.safetensors"
    assert wf["2"]["inputs"]["lora_name"] == "ink_xiakexing.safetensors"
    assert wf["10"]["inputs"]["vae_name"] == "sdxl_vae_fp16_fix.safetensors"

    # 4) 前端静态文件含 1200s(20分钟)/900s(15分钟) 时长按钮、16:9 画幅、ComfyUI 关键帧引擎、防跳顶与跨页持久化
    client = TestClient(web_app.app)
    # Archived HTML remains a regression fixture. Its URL now leads to the React app.
    assert client.get("/legacy", follow_redirects=False).headers["location"] == "/materials"
    html = (Path(__file__).resolve().parents[1] / "src/storyvision/api/static/studio.html").read_text("utf-8")
    assert 'max="1200"' in html and 'data-dur="900"' in html and 'id="render-mode"' in html and 'value="16:9-hd"' in html
    assert 'id="novel-aspect"' in html and 'id="keyframe-backend"' in html
    sjs = client.get("/studio.js").text
    assert "lastSig" in sjs and "savedScrollY" in sjs and "即将完成 · 正在收尾" in sjs
    cjs = client.get("/crawler.js").text
    assert "storyvision.crawler.edit.v1" in cjs and "watchMovieDownloadJob" in cjs and "movie_vlm" in cjs

    # 5) 16:9 单行电影字幕切分与严格防重叠（杜绝 6 行叠字与声音重叠）
    from storyvision.core.editors.subtitle import Cue, enforce_non_overlapping_cues, split_cue_to_lines, write_ass
    split = split_cue_to_lines(
        0.0, 7.2,
        "陵阳有个书生叫朱尔旦，生性豪放不羁，可惜读书迟钝，苦学多年仍默默无闻。",
        max_units=28,
    )
    assert len(split) >= 2
    assert all(len(c.text) <= 18 for c in split)
    overlap_fixed = enforce_non_overlapping_cues([
        Cue(0.0, 5.0, "第一句台词"),
        Cue(2.0, 6.0, "第二句重叠台词"),
    ])
    assert len(overlap_fixed) == 2
    assert overlap_fixed[0].end <= overlap_fixed[1].start - 0.04
    ass_land = write_ass(overlap_fixed, tmp_path / "land.ass", width=1920, height=1080)
    ass_txt = ass_land.read_text("utf-8")
    assert "PlayResX: 1920" in ass_txt and "PlayResY: 1080" in ass_txt

    # 6) speech_origins 严格防跨镜语音重叠
    from storyvision.core.editors.assemble import speech_origins
    origins = speech_origins([0.0, 4.0], [(0.1, 4.6), (0.1, 3.0)], [False, False])
    assert origins[1] + 0.1 >= origins[0] + 4.6 + 0.07

    # 7) EdgeTTSBackend 命中预合成缓存时仍返回真实音色名；前端在 ComfyUI 8188 离线时自动切回 tela
    from storyvision.plugins.tts_edge import EdgeTTSBackend
    fake_mp3 = tmp_path / "cached.mp3"
    fake_mp3.write_bytes(b"0" * 3000)
    import hashlib
    backend = EdgeTTSBackend()
    fake_mp3.with_suffix(".tts.json").write_text(json.dumps({
        "request": backend.cache_request("测试台词", "zh-CN-YunjianNeural"),
        "sha256": hashlib.sha256(fake_mp3.read_bytes()).hexdigest(),
        "duration_s": 1.0,
    }))
    tts_res = EdgeTTSBackend().synthesize("测试台词", fake_mp3, voice_hint="低沉男声", gender_hint="男")
    assert tts_res["cached"] is True and tts_res["voice"] == "zh-CN-YunjianNeural"
    assert "8188 离线" in sjs and 'kfSel.value="tela"' in sjs


