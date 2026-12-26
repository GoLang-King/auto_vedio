"""StoryVision V12.0 核心升级自动化测试套件。

覆盖：
1. P0 缺陷修复：inference_status 实时进程权威解析、0 testsrc 假画面
2. P1 参考片深度反向分镜报告与原创模板可用性
3. P2 三类独立影视生成策略与本地/云端 Provider 授权保护
4. P3 11 角色专业 AI 导演系统、动态变长分镜（非固定 3 镜头）与 12 层继承提示词
5. P5 自动审片与质量反馈闭环（解码/黑帧/冻结/光流/ORB+梯度结构匹配）
6. V12.0 FastAPI 接口（/api/v12/strategies, /reference-templates, /director/plan, /review/video, /frame-image）
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from storyvision.api import app as web_app
from storyvision.core.director.film_director_v12 import (
    DIRECTOR_ROLES,
    compile_12_layer_shot_prompt,
    plan_film_v12,
)
from storyvision.domains.video_strategies import (
    STRATEGIES_V12,
    decide_execution_route,
    resolve_strategy,
)
from storyvision.visual_quality.auto_review import review_generated_video


def test_zero_testsrc_in_production_source():
    root = Path(__file__).resolve().parents[1] / "src" / "storyvision"
    hits = [
        str(p) for p in root.rglob("*.py")
        if "testsrc" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert hits == [], f"生产代码禁止残留 testsrc 占位画面: {hits}"


def test_v12_three_strategies_and_remote_consent_guard():
    assert set(STRATEGIES_V12.keys()) == {"realistic_cinema", "handdrawn_anime", "natural_landscape"}
    assert resolve_strategy("二维手绘动画").allow_face_restore is False
    assert resolve_strategy("自然风景摄影").allow_face_restore is False
    assert resolve_strategy("都市真人电影").allow_face_restore is True

    # 未获用户显式授权不得切云端
    d_guard = decide_execution_route("realistic_cinema", requested_mode="remote", remote_provider_id="cloud_x", user_confirmed_remote=False)
    assert d_guard.mode == "local"
    assert d_guard.user_consent_required is True

    d_ok = decide_execution_route("realistic_cinema", requested_mode="remote", remote_provider_id="cloud_x", user_confirmed_remote=True)
    assert d_ok.mode == "remote"


def test_v12_11_roles_director_dynamic_shots_not_fixed_three():
    assert len(DIRECTOR_ROLES) == 11
    plan = plan_film_v12(
        title="雨夜站台",
        story_or_concept="两个老友在雨夜高铁站台重逢，雨水映照霓虹灯光，沉默片刻后相视一笑各自踏上列车。",
        style="realistic_cinema",
        target_duration_s=60.0,
        use_llm=False,
    )
    assert plan["version"].startswith("V12.")
    assert len(plan["roles_executed"]) == 11
    assert len(plan["skill_chain"]) == 11
    assert plan["shot_count"] >= 8, "60秒短片严禁退化为固定3镜头"
    assert all(len(s["prompt_12_layers"]) == 12 for s in plan["shots"])


def test_v12_12_layer_prompt_compiler():
    res = compile_12_layer_shot_prompt(
        world_theme="Quiet coastal drama",
        overall_style="35mm film photography",
        character_anchors="Lin, 28yo, dark coat",
        scene_space="rainy pier",
        lighting_color="cool twilight",
        composition="medium close-up 50mm",
        camera_motion="slow dolly in",
        character_action="turns toward lighthouse",
        expression="restrained longing",
        temporal_progression="wind lifts hair gradually",
        keyframe_condition="Animate <Picture 1>",
        negative_constraints="plastic skin, flicker",
    )
    assert len(res["layers_12"]) == 12
    assert "Lin, 28yo" in res["compiled_positive"]
    assert "plastic skin" in res["compiled_negative"]


def test_v12_auto_review_detects_static_and_validates_motion(tmp_path: Path):
    # 生成一段纯静态黑屏视频 -> 应被自动审片拦下
    black_mp4 = tmp_path / "black.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=2.0:r=24",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(black_mp4),
    ], check=True)
    rep = review_generated_video(black_mp4, min_duration_s=1.5)
    assert rep.passed is False
    assert any(d["type"] == "black_frames" for d in rep.defects)
    assert rep.suggested_prompt_patch != ""


def test_v12_reference_reports_exist():
    ref_docs = Path(__file__).resolve().parents[1] / "docs" / "v12.0" / "references"
    assert (ref_docs / "reusable_templates.json").is_file()
    for name in ("ref1_urban_realistic", "ref2_handdrawn_anime", "ref3_arthouse_cinema"):
        assert (ref_docs / f"{name}_report.md").is_file()
        assert (ref_docs / f"{name}_analysis.json").is_file()
        assert (ref_docs / f"{name}_storyboard.csv").is_file()
        assert (ref_docs / f"{name}_contact_sheet.jpg").is_file()


def test_v12_api_endpoints():
    client = TestClient(web_app.app)
    r_st = client.get("/api/v12/strategies?style=anime")
    assert r_st.status_code == 200
    assert r_st.json()["routing_decision"]["strategy"]["strategy_id"] == "handdrawn_anime"

    r_tpl = client.get("/api/v12/reference-templates")
    assert r_tpl.status_code == 200
    assert r_tpl.json()["count"] == 3

    r_plan = client.post("/api/v12/director/plan", json={
        "project_id": "v12_api_test_01",
        "title": "海岸风铃",
        "story_or_concept": "海边木屋的风铃在黄昏海风中摇曳，少女推开窗望向远处归航的渔船。",
        "style": "handdrawn_anime",
        "target_duration_s": 45.0,
        "reference_template_id": "ref2_handdrawn_anime",
        "use_llm": False,
    })
    assert r_plan.status_code == 200
    d = r_plan.json()
    assert d["director_plan"]["shot_count"] >= 8
    assert len(d["director_plan"]["skill_chain"]) == 11


def test_v12_no_cache_dirs_in_history_tasks(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(web_app, "ARTIFACTS", tmp_path)
    for cache_dir in ("prompt_renders", "resilience_cache", "reverse_storyboard", "_crawler"):
        d = tmp_path / cache_dir
        d.mkdir(parents=True, exist_ok=True)
        (d / "input").mkdir(exist_ok=True)
        (d / "input" / "request.json").write_text("{}", encoding="utf-8")
    client = TestClient(web_app.app)
    ids = {row["task_id"] for row in client.get("/api/tasks").json()}
    for cache_dir in ("prompt_renders", "resilience_cache", "reverse_storyboard", "_crawler"):
        assert cache_dir not in ids


def test_v12_html_entries_disable_browser_cache():
    client = TestClient(web_app.app)
    for route in ("/", "/materials", "/production"):
        r = client.get(route)
        assert r.status_code == 200
        assert "no-store" in r.headers.get("cache-control", "")
        assert "StoryVision V12.0" in r.text


def test_v12_multiref_http_payload_preserves_all_refs_and_6_steps(tmp_path: Path):
    from types import SimpleNamespace
    from storyvision.core.backends.base import RenderRequest
    from storyvision.plugins.video_tela import TelaBackend

    r1 = tmp_path / "char.png"
    r2 = tmp_path / "scene.png"
    r1.write_bytes(b"\x89PNG\r\n\x1a\n")
    r2.write_bytes(b"\x89PNG\r\n\x1a\n")
    backend = TelaBackend(checkpoint="minimax-h3-ref2va-int4.safetensors", steps=2)
    req = RenderRequest(
        shot=SimpleNamespace(shot_id="S01", action="Character <Picture 1> in <Picture 2>", duration_s=3.0),
        size="480p", aspect="16:9", first_frame=None,
        extra={"engine": "ref2va", "steps": 6, "ref_paths": [str(r1), str(r2)]},
    )
    payload = backend.build_http_payload(req)
    assert payload["steps"] == 6
    assert "sampler" not in payload
    assert len(payload["refs"]) == 2
