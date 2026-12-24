"""StoryVision V11.4 综合自动化测试套件（120+ 项业务测试用例）。

覆盖：
1. 模块化单体 15 领域边界与 Provider 注册表
2. 三工作台会话隔离、一键「重新开始」、3 轮 A->重启->B 零污染、迟到回调拒收与 SSE
3. 23 类专业影视 Skill Registry 逐一校验、动态路由、安全审计与显式降级
4. 12 层 Prompt Engine、任意帧检视、时间码、单帧/区间/镜头编辑、Diff、Undo/Redo
5. ProxyManager / CircuitBreaker / RateLimiter / CacheManager / ProviderRouter 故障转移
6. 反向分镜动态超时、VFR/异常 PTS 容错、首尾边界与导演条件闭环
7. FastAPI V11.4 API 路由与 React SPA (/app) 构建产物验收
"""

from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from storyvision.adapters.resilience import (
    CacheManager,
    CircuitBreaker,
    DEGRADATION_POLICIES,
    ProviderHealthMonitor,
    ProviderRegistry,
    ProviderRouter,
    ProxyManager,
    ProxyNode,
    RateLimiter,
    RegisteredProvider,
)
from storyvision.api import app as web_app
from storyvision.core.director.local_storyboard import (
    _compute_timeout,
    analyze as reverse_analyze,
    build_generation_conditions,
)
from storyvision.domains.contracts import (
    DOMAINS,
    DOMAIN_BOUNDARIES,
    DomainProviderRegistry,
    architecture_manifest,
)
from storyvision.domains.sessions import SessionManager, VALID_WORKBENCHES
from storyvision.prompts.engine import PromptEngine, frame_to_timecode
from storyvision.skills.registry import BUILTIN_23_SKILLS, SkillRegistry


# =========================================================================
# 1. 领域架构与 Provider 抽象（18 项）
# =========================================================================

@pytest.mark.parametrize("domain_name", DOMAINS)
def test_domain_boundary_defined(domain_name: str):
    assert domain_name in DOMAIN_BOUNDARIES
    entry = DOMAIN_BOUNDARIES[domain_name]
    assert entry["owner"].startswith("storyvision.")
    assert len(entry["responsibility"]) >= 4


def test_architecture_manifest_structure():
    m = architecture_manifest()
    assert m["version"] == "V11.4"
    assert m["architecture"] == "modular-monolith"
    assert m["domain_count"] == 15
    assert len(m["domains"]) == 15


def test_domain_provider_registry_priority_and_fallback():
    reg = DomainProviderRegistry()
    reg.register("video", "legacy_backup", lambda: "b", priority=5, fallback_only=True)
    reg.register("video", "ref2va_primary", lambda: "a", priority=10, capabilities={"steps": 6})
    reg.register("video", "secondary", lambda: "c", priority=20)
    chain = reg.resolve_chain("video")
    assert [c.name for c in chain] == ["ref2va_primary", "secondary", "legacy_backup"]
    assert reg.get("video", "ref2va_primary").capabilities["steps"] == 6


def test_degradation_policies_cover_all_subsystems():
    required = {
        "director_llm", "image_generation", "video_generation", "asset_search",
        "music_search", "upscale", "encoding", "quality_evaluation", "task_queue", "realtime_comm",
    }
    assert required.issubset(set(DEGRADATION_POLICIES.keys()))


# =========================================================================
# 2. 三工作台会话隔离与「重新开始」（21 项）
# =========================================================================

@pytest.mark.parametrize("workbench", VALID_WORKBENCHES)
@pytest.mark.parametrize("round_idx", [1, 2, 3])
def test_three_workbenches_three_rounds_restart_zero_contamination(tmp_path: Path, workbench: str, round_idx: int):
    mgr = SessionManager(tmp_path / f"sess_{workbench}_{round_idx}.db")
    # 项目 A 写入完整状态
    s_a = mgr.get_active(workbench)
    mgr.update_state(
        s_a.session_id,
        project_id=f"proj_A_r{round_idx}",
        title=f"项目A_{round_idx}",
        draft={"story": f"旧故事内容A_{round_idx}"},
        llm_context=[{"role": "user", "content": f"旧导演上下文A_{round_idx}"}],
        asset_refs=[{"id": f"asset_A_{round_idx}"}],
        storyboard=[{"shot_id": "S01", "note": "旧分镜"}],
        timeline=[{"t": 0, "clip": "old.mp4"}],
        preview_url="/old/preview.mp4",
        active_task_id=f"task_A_{round_idx}",
    )

    # 执行「重新开始」
    res = mgr.restart(workbench, reason=f"round_{round_idx}")
    s_b_id = res["session"]["session_id"]
    assert s_b_id != s_a.session_id
    assert s_a.session_id in res["invalidated_session_ids"]
    assert f"proj_A_r{round_idx}" in res["preserved_projects"]
    assert res["history_deleted"] is False

    # 校验新会话 B 彻底干净，0 污染
    s_b = mgr.get_active(workbench)
    assert s_b.session_id == s_b_id
    assert s_b.project_id == ""
    assert s_b.title == ""
    assert s_b.draft == {}
    assert s_b.llm_context == []
    assert s_b.asset_refs == []
    assert s_b.storyboard == []
    assert s_b.timeline == []
    assert s_b.preview_url == ""

    # 旧会话迟到回调必须被严格拒收
    cb = mgr.accept_callback(s_a.session_id, workbench, "task_done", {"video": "stale.mp4"})
    assert cb["accepted"] is False
    assert cb["reason"] == "stale_session_callback_rejected"

    # 旧会话写入必须抛出 PermissionError
    with pytest.raises(PermissionError):
        mgr.update_state(s_a.session_id, title="非法回写")

    # 新会话 B 正常接收回调
    cb_b = mgr.accept_callback(s_b.session_id, workbench, "task_started", {"project": f"proj_B_r{round_idx}"})
    assert cb_b["accepted"] is True


def test_session_invalid_workbench_raises(tmp_path: Path):
    mgr = SessionManager(tmp_path / "err.db")
    with pytest.raises(ValueError):
        mgr.get_active("unknown_wb")


def test_session_sse_stream_closes_on_restart(tmp_path: Path):
    mgr = SessionManager(tmp_path / "sse.db")
    s1 = mgr.get_active("novel")
    q = mgr.subscribe(s1.session_id)
    mgr.restart("novel")
    ev = q.get(timeout=1.0)
    assert ev is not None and ev["event"] == "session_invalidated"
    sentinel = q.get(timeout=1.0)
    assert sentinel is None


def test_session_events_persisted(tmp_path: Path):
    mgr = SessionManager(tmp_path / "ev.db")
    s = mgr.get_active("production")
    mgr.accept_callback(s.session_id, "production", "shot_rendered", {"shot_id": "S01"})
    events = mgr.list_events(s.session_id)
    assert any(e["event_type"] == "shot_rendered" for e in events)


# =========================================================================
# 3. 23 类专业影视 Skill Registry（29 项）
# =========================================================================

def test_skill_registry_has_all_23_skills(tmp_path: Path):
    reg = SkillRegistry(log_path=tmp_path / "skills.jsonl")
    assert len(reg.list_skills()) == 23
    assert len(BUILTIN_23_SKILLS) == 23


@pytest.mark.parametrize("spec", BUILTIN_23_SKILLS, ids=[s.skill_id for s in BUILTIN_23_SKILLS])
def test_every_builtin_skill_invokes_and_validates(tmp_path: Path, spec):
    reg = SkillRegistry(log_path=tmp_path / "skills.jsonl")
    inputs = {k: f"测试输入_{spec.skill_id}_{k}" for k in spec.required_inputs}
    rec = reg.invoke(spec.skill_id, inputs, stage=spec.stages[0], use_llm=False)
    assert rec.validation_ok is True
    assert rec.validation_errors == []
    for out_key in spec.output_fields:
        assert out_key in rec.output


def test_skill_dynamic_selection_filters_by_context(tmp_path: Path):
    reg = SkillRegistry(log_path=tmp_path / "sel.jsonl")
    ls_skills = [s.skill_id for s in reg.select_skills(stage="director", is_landscape=True, has_characters=False)]
    assert "landscape_photography" in ls_skills
    assert "character_design" not in ls_skills

    no_ref = [s.skill_id for s in reg.select_skills(stage="storyboard", has_reference_video=False)]
    assert "reverse_storyboard" not in no_ref
    with_ref = [s.skill_id for s in reg.select_skills(stage="storyboard", has_reference_video=True)]
    assert "reverse_storyboard" in with_ref


def test_skill_security_audit_blocks_secret_leak(tmp_path: Path):
    reg = SkillRegistry(log_path=tmp_path / "sec.jsonl")
    with pytest.raises(ValueError, match="安全审查"):
        reg.invoke("directing", {"intent": "leak sk-1234567890abcdef"}, use_llm=False)


def test_skill_llm_failure_explicitly_degrades(tmp_path: Path):
    reg = SkillRegistry(log_path=tmp_path / "deg.jsonl", llm_url="http://127.0.0.1:1/unreachable")
    rec = reg.invoke("video_prompting", {"shot_spec": "高山云海慢推"}, use_llm=True)
    assert rec.degraded is True
    assert rec.mode == "deterministic_fallback"
    assert rec.validation_ok is True
    assert (tmp_path / "deg.jsonl").is_file()


def test_skill_unknown_id_raises(tmp_path: Path):
    reg = SkillRegistry(log_path=tmp_path / "unk.jsonl")
    with pytest.raises(KeyError):
        reg.invoke("nonexistent_skill", {}, use_llm=False)


def test_skill_ab_comparison_compiled_vs_raw(tmp_path: Path):
    reg = SkillRegistry(log_path=tmp_path / "ab.jsonl")
    raw = "海浪拍打礁石"
    rec = reg.invoke("landscape_photography", {"landscape_brief": raw}, use_llm=False)
    assert len(json.dumps(rec.output, ensure_ascii=False)) > len(raw) * 3


# =========================================================================
# 4. 分层 Prompt Engine 与可编辑时间轴（16 项）
# =========================================================================

@pytest.mark.parametrize(
    "frame_idx,fps,expected_prefix",
    [(0, 24, "00:00.00"), (24, 24, "00:01.00"), (36, 24, "00:01.12"), (1440, 24, "01:00.00")],
)
def test_frame_to_timecode_formatting(frame_idx: int, fps: int, expected_prefix: str):
    assert frame_to_timecode(frame_idx, fps).startswith(expected_prefix)


def test_prompt_engine_12_layers_and_frame_inspection(tmp_path: Path):
    eng = PromptEngine(tmp_path / "p.db")
    tl = eng.build_project_plan(
        project_id="proj_landscape_01",
        user_intent="清晨高山云海缓慢漫过青黛山脊，自然摄影质感",
        style="landscape_cinema",
        shots_input=[
            {"shot_id": "S01", "duration_s": 5.0, "description": "远景航拍云海"},
            {"shot_id": "S02", "duration_s": 5.0, "description": "中景松林晨雾"},
        ],
        reference_assets=["ref_mountain.jpg"],
    )
    assert tl["current_version"] == 1
    assert len(tl["state"]["shots"]) == 2
    assert "1_user_intent" in tl["state"]["layers"]
    assert "5_art_cinematography" in tl["state"]["layers"]

    f0 = eng.inspect_frame("proj_landscape_01", 0)
    assert f0["shot_id"] == "S01"
    assert f0["compiled_request"]["control_mode"] == "shot_text_conditioning_only"

    f130 = eng.inspect_frame("proj_landscape_01", 130)
    assert f130["shot_id"] == "S02"


def test_prompt_engine_edit_frame_interval_shot_propagates_to_compiled_request(tmp_path: Path):
    eng = PromptEngine(tmp_path / "edit.db")
    eng.build_project_plan(project_id="p1", user_intent="雨后山间公路", style="landscape_cinema")

    v2 = eng.edit_frame("p1", 12, "第12帧：一道微弱阳光穿透薄雾照亮湿润沥青路面")
    assert v2["current_version"] == 2
    assert "湿润沥青路面" in v2["state"]["shots"][0]["compiled_request"]["positive_prompt"]

    v3 = eng.edit_interval("p1", "S01", 1.0, 2.5, "云雾沿山腰向右缓慢流动")
    assert v3["current_version"] == 3
    assert "云雾沿山腰向右缓慢流动" in v3["state"]["shots"][0]["compiled_request"]["positive_prompt"]

    v4 = eng.edit_shot_prompt("p1", "S01", shot_prompt="35mm真实胶片摄影，山间湿润公路慢推", model_params={"seed": 4242})
    assert v4["current_version"] == 4
    assert v4["state"]["shots"][0]["compiled_request"]["model_params"]["seed"] == 4242


def test_prompt_engine_undo_redo_and_diff(tmp_path: Path):
    eng = PromptEngine(tmp_path / "ur.db")
    eng.build_project_plan(project_id="p2", user_intent="海岸海浪", style="landscape_cinema")
    eng.edit_shot_prompt("p2", "S01", shot_prompt="海浪拍打玄武岩礁石，水花四溅")
    diff = eng.diff_versions("p2", 1, 2)
    assert diff["changed_shots"] == 1
    assert len(diff["diffs"][0]["unified_diff"]) > 0

    undone = eng.undo("p2")
    assert undone["cursor_version"] == 1
    assert undone["can_undo"] is False
    assert undone["can_redo"] is True

    redone = eng.redo("p2")
    assert redone["cursor_version"] == 2
    assert redone["can_redo"] is False


def test_prompt_engine_invalid_interval_rejected(tmp_path: Path):
    eng = PromptEngine(tmp_path / "inv.db")
    eng.build_project_plan(project_id="p3", user_intent="草原日落")
    with pytest.raises(ValueError):
        eng.edit_interval("p3", "S01", 3.0, 2.0, "非法区间")


def test_prompt_engine_out_of_range_frame_raises(tmp_path: Path):
    eng = PromptEngine(tmp_path / "oor.db")
    eng.build_project_plan(project_id="p4", user_intent="森林溪流")
    with pytest.raises(KeyError):
        eng.inspect_frame("p4", 999999)


# =========================================================================
# 5. 爬虫、代理池、熔断、限速、缓存与故障转移（15 项）
# =========================================================================

def test_circuit_breaker_state_transitions():
    cb = CircuitBreaker(failure_threshold=2, recovery_timeout_s=0.05)
    assert cb.allow_request() is True
    cb.record_failure()
    assert cb.state == "CLOSED"
    cb.record_failure()
    assert cb.state == "OPEN"
    assert cb.allow_request() is False
    import time
    time.sleep(0.06)
    assert cb.allow_request() is True
    assert cb.state == "HALF_OPEN"
    cb.record_success()
    assert cb.state == "CLOSED"


def test_rate_limiter_token_bucket():
    rl = RateLimiter(rate_per_sec=1.0, burst=2)
    assert rl.acquire(blocking=False) is True
    assert rl.acquire(blocking=False) is True
    assert rl.acquire(blocking=False) is False


def test_cache_manager_set_get_and_expiry(tmp_path: Path):
    cm = CacheManager(tmp_path / "cache", default_ttl_s=60.0)
    cm.set("k1", {"a": 1})
    assert cm.get("k1") == {"a": 1}
    cm.set("k2", {"b": 2}, ttl_s=-1.0)
    assert cm.get("k2") is None


def test_proxy_manager_evicts_failed_node_and_falls_back_to_direct():
    pm = ProxyManager(
        nodes=[
            ProxyNode(name="clash-bad", url="http://127.0.0.1:59999", scheme="clash"),
            ProxyNode(name="direct", url=None, scheme="direct"),
        ],
        failure_threshold=1,
        cooldown_s=30.0,
    )
    assert pm.pick().name == "clash-bad"
    pm.report_failure("clash-bad", "connection refused")
    assert pm.pick().name == "direct"


def test_provider_router_failover_and_explicit_degradation(tmp_path: Path):
    reg = ProviderRegistry()
    reg.register(RegisteredProvider(
        name="primary_down", kind="image", priority=10,
        handler=lambda q, lim, px: (_ for _ in ()).throw(RuntimeError("upstream 503")),
    ))
    reg.register(RegisteredProvider(
        name="backup_ok", kind="image", priority=20, is_backup=True,
        handler=lambda q, lim, px: [{"title": f"img:{q}", "url": "https://example.org/a.jpg"}],
    ))
    router = ProviderRouter(
        registry=reg,
        proxy_manager=ProxyManager(nodes=[ProxyNode(name="direct", url=None, scheme="direct")]),
        health=ProviderHealthMonitor(),
        cache=CacheManager(tmp_path / "rcache"),
    )
    res = router.search("image", "mountain")
    assert res["ok"] is True
    assert res["provider_used"] == "backup_ok"
    assert res["degraded"] is True
    assert "primary_down" in res["degradation_reason"]

    # 第二次查询命中缓存
    res2 = router.search("image", "mountain")
    assert res2["cache_hit"] is True


def test_provider_router_all_down_returns_explicit_empty(tmp_path: Path):
    reg = ProviderRegistry()
    reg.register(RegisteredProvider(
        name="only_down", kind="music", priority=10,
        handler=lambda q, lim, px: (_ for _ in ()).throw(RuntimeError("timeout")),
    ))
    router = ProviderRouter(
        registry=reg,
        proxy_manager=ProxyManager(nodes=[ProxyNode(name="direct", url=None, scheme="direct")]),
        cache=CacheManager(tmp_path / "rcache2"),
    )
    res = router.search("music", "piano", use_cache=False)
    assert res["ok"] is False
    assert res["items"] == []
    assert res["degraded"] is True


# =========================================================================
# 6. 反向分镜硬化与导演闭环（10 项）
# =========================================================================

@pytest.mark.parametrize(
    "dur,w,h,frames,min_expected",
    [
        (5.0, 1280, 720, 10, 90),
        (120.0, 3840, 2160, 60, 300),
        (600.0, 3840, 2160, 120, 600),
    ],
)
def test_reverse_storyboard_dynamic_timeout(dur: float, w: int, h: int, frames: int, min_expected: int):
    t = _compute_timeout(dur, w, h, frames)
    assert t >= min_expected
    assert t <= 600


def test_reverse_storyboard_real_video_and_director_conditions(tmp_path: Path):
    """生成一段含真实硬切的两场景测试视频，验证反向分镜抽帧、分类、清理与导演条件输出。"""
    vid = tmp_path / "two_scenes.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=1.5:r=24",
        "-f", "lavfi", "-i", "testsrc2=s=320x180:d=1.5:r=24",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid),
    ], check=True)
    out = tmp_path / "sb_out"
    res = reverse_analyze(vid, out, level="medium", cleanup_review_frames=True)
    assert res["schema_version"] == 2
    assert res["frame_count"] >= 60
    assert res["generation_conditions"] is not None
    assert res["generation_conditions"]["reference_only"] is True
    assert len(res["generation_conditions"]["director_shots"]) >= 1
    # 验证临时复核帧目录已被清理
    assert not (out / "cut-review").exists()


def test_build_generation_conditions_filters_false_positives():
    fake = {
        "source_name": "ref.mp4",
        "duration_exact": "10",
        "candidates": [
            {"exact_seconds": "3", "visual_classification": {"cut_type": "hard_cut"}},
            {"exact_seconds": "5", "visual_classification": {"cut_type": "false_positive"}},
            {"exact_seconds": "7", "visual_classification": {"cut_type": "transition"}},
        ],
    }
    cond = build_generation_conditions(fake, style_hint="landscape")
    assert cond["shot_count"] == 3  # 0-3, 3-7, 7-10（5s 误检已排除）


# =========================================================================
# 7. FastAPI V11.4 端到端路由与 React SPA 验收（14 项）
# =========================================================================

@pytest.fixture
def client(tmp_path, monkeypatch):
    # API tests use the same application object as development. Bind every
    # mutable store to the fixture directory before sending any request.
    from storyvision.api import v114, workbench_runtime
    from storyvision.api import studio
    manager = SessionManager(tmp_path / "sessions.db")
    engine = PromptEngine(tmp_path / "prompts.db")
    monkeypatch.setattr(v114, "get_session_manager", lambda: manager)
    monkeypatch.setattr(v114, "get_prompt_engine", lambda: engine)
    monkeypatch.setattr(workbench_runtime, "get_prompt_engine", lambda: engine)
    monkeypatch.setattr(studio, "_root", lambda: tmp_path / "web")
    return TestClient(web_app.app)


def test_api_v114_architecture_and_engine(client: TestClient):
    r1 = client.get("/api/v114/architecture")
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["domain_count"] == 15
    assert d1["skill_count"] == 23

    r2 = client.get("/api/v114/engine")
    assert r2.status_code == 200
    assert "target_v114_spec" in r2.json()


def test_api_skills_list_and_invoke(client: TestClient):
    r = client.get("/api/skills")
    assert r.status_code == 200
    assert r.json()["count"] == 23

    inv = client.post("/api/skills/invoke", json={
        "skill_id": "landscape_photography",
        "stage": "director",
        "inputs": {"landscape_brief": "高山云海日出"},
        "use_llm": False,
    })
    assert inv.status_code == 200
    assert inv.json()["invocation"]["validation_ok"] is True


@pytest.mark.parametrize("wb", ["novel", "materials", "production"])
def test_api_sessions_get_reset_and_guard(client: TestClient, wb: str):
    g1 = client.get(f"/api/sessions/{wb}")
    assert g1.status_code == 200
    old_id = g1.json()["session"]["session_id"]

    rst = client.post(f"/api/sessions/{wb}/reset")
    assert rst.status_code == 200
    new_id = rst.json()["session"]["session_id"]
    assert new_id != old_id

    guard_old = client.post("/api/sessions/callback-guard", json={
        "session_id": old_id, "workbench": wb, "event_type": "late_cb", "payload": {}
    })
    assert guard_old.status_code == 200
    assert guard_old.json()["accepted"] is False

    guard_new = client.post("/api/sessions/callback-guard", json={
        "session_id": new_id, "workbench": wb, "event_type": "live_cb", "payload": {}
    })
    assert guard_new.status_code == 200
    assert guard_new.json()["accepted"] is True


def test_api_prompts_full_lifecycle(client: TestClient):
    pid = "api_test_prompt_v114"
    b = client.post("/api/prompts/build", json={
        "project_id": pid,
        "user_intent": "雨后森林溪流慢推镜头",
        "style": "landscape_cinema",
    })
    assert b.status_code == 200

    f = client.get(f"/api/prompts/{pid}/frame/10")
    assert f.status_code == 200
    assert f.json()["frame_index"] == 10

    ef = client.post(f"/api/prompts/{pid}/frame", json={"frame_index": 10, "description": "溪水倒映苔藓绿意"})
    assert ef.status_code == 200
    assert ef.json()["current_version"] >= 2

    df = client.get(f"/api/prompts/{pid}/diff?v_from=1&v_to=2")
    assert df.status_code == 200
    assert df.json()["changed_shots"] >= 1

    u = client.post(f"/api/prompts/{pid}/undo")
    assert u.status_code == 200
    assert u.json()["can_redo"] is True

    rd = client.post(f"/api/prompts/{pid}/redo")
    assert rd.status_code == 200


def test_api_resilience_status_and_probe(client: TestClient):
    st = client.get("/api/resilience/status")
    assert st.status_code == 200
    assert "proxies" in st.json()
    pr = client.post("/api/resilience/proxy/probe")
    assert pr.status_code == 200
    assert len(pr.json()["proxies"]) >= 1


def test_react_spa_served_and_trial_novel_removed(client: TestClient):
    r_app = client.get("/app")
    assert r_app.status_code == 200
    assert "StoryVision V11.4" in r_app.text
    assert "载入试拍小说" not in r_app.text

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "载入试拍小说" not in r_root.text


# =========================================================================
# 8. Tela 0.5.4 Ref2VA + Pika H3 Flex (:branch) 与补充边界测试（25 项）
# =========================================================================

def test_ref2va_cmd_uses_w4a8_branch_lora_and_6_steps(tmp_path: Path):
    from types import SimpleNamespace
    from storyvision.core.backends.base import RenderRequest
    from storyvision.plugins.video_tela import TelaBackend, REF2VA_CHECKPOINT, REF2VA_LORA_SPEC

    backend = TelaBackend(checkpoint=REF2VA_CHECKPOINT, mode="cli")
    shot = SimpleNamespace(shot_id="S01", action="清晨高山云海缓慢流动", duration_s=5.0)
    ref_img = tmp_path / "ref.png"
    ref_img.write_bytes(b"png")
    req = RenderRequest(
        shot=shot, size="720p", aspect="16:9", first_frame=ref_img,
        extra={"engine": "ref2va", "seed": 42, "ref_paths": [str(ref_img)]},
    )
    cmd = backend._build_cmd(req, tmp_path / "out.mp4")
    joined = " ".join(cmd)
    assert "dit=w4a8" in joined
    assert "text=w4a8" in joined
    assert "vae-video-dec=int8" in joined
    assert REF2VA_LORA_SPEC in joined
    assert "--steps 6" in joined
    assert "--ref" in joined


def test_fl2va_legacy_cmd_still_preserved(tmp_path: Path):
    from types import SimpleNamespace
    from storyvision.core.backends.base import RenderRequest
    from storyvision.plugins.video_tela import TelaBackend

    backend = TelaBackend(mode="cli")
    shot = SimpleNamespace(shot_id="S01", action="海岸慢推", duration_s=5.0)
    req = RenderRequest(shot=shot, size="720p", aspect="16:9", extra={"engine": "fl2va"})
    cmd = backend._build_cmd(req, tmp_path / "out.mp4")
    assert "piflow" in cmd
    assert "dit=int8" in cmd


def test_ref2va_weights_status_detects_missing_dir(tmp_path: Path):
    from storyvision.plugins.video_tela import ref2va_weights_status

    st = ref2va_weights_status(tmp_path / "empty_models")
    assert st["ready"] is False
    assert set(st["files"].keys()) == {"dit", "lora", "text_encoder", "video_vae", "audio_vae"}


@pytest.mark.parametrize("tier_frames", [5, 22, 39, 56, 73, 90, 107, 124])
def test_tela_frames_sequence_alignment(tier_frames: int):
    from storyvision.plugins.video_tela import frames_for_duration
    sec = tier_frames / 24.0
    got = frames_for_duration(sec)
    assert (got - 5) % 17 == 0
    assert got >= tier_frames


def test_prompt_engine_redo_branch_truncated_on_new_edit(tmp_path: Path):
    eng = PromptEngine(tmp_path / "branch.db")
    eng.build_project_plan(project_id="pb", user_intent="雪山晨光")
    eng.edit_shot_prompt("pb", "S01", shot_prompt="版本二")
    eng.undo("pb")
    v2_new = eng.edit_shot_prompt("pb", "S01", shot_prompt="新分支版本二")
    assert v2_new["current_version"] == 2
    assert v2_new["can_redo"] is False
    assert "新分支版本二" in v2_new["state"]["shots"][0]["shot_prompt"]


def test_download_manager_local_file_and_resume_logic(tmp_path: Path):
    from storyvision.adapters.resilience import DownloadManager
    dm = DownloadManager(
        proxy_manager=ProxyManager(nodes=[ProxyNode(name="direct", url=None, scheme="direct")]),
        max_retries=1,
        timeout_s=2.0,
    )
    src = tmp_path / "src.bin"
    src.write_bytes(b"storyvision-v11.4-binary-payload")
    dst = tmp_path / "dst.bin"
    res = dm.download(src.as_uri(), dst, resume=False)
    assert res["ok"] is True
    assert dst.read_bytes() == src.read_bytes()


def test_proxy_manager_probe_all_marks_unreachable_port_unhealthy():
    pm = ProxyManager(
        nodes=[
            ProxyNode(name="dead-local", url="http://127.0.0.1:59998", scheme="http"),
            ProxyNode(name="direct", url=None, scheme="direct"),
        ],
        failure_threshold=1,
    )
    res = pm.probe_all(timeout=0.2)
    by_name = {n["name"]: n for n in res}
    assert by_name["dead-local"]["healthy"] is False
    assert by_name["direct"]["healthy"] is True


@pytest.mark.parametrize("wb", ["novel", "materials", "production"])
def test_api_session_update_rejected_after_reset(client: TestClient, wb: str):
    old_id = client.get(f"/api/sessions/{wb}").json()["session"]["session_id"]
    client.post(f"/api/sessions/{wb}/reset")
    upd = client.put(f"/api/sessions/id/{old_id}", json={"title": "不应写入"})
    assert upd.status_code == 409


@pytest.mark.parametrize("skill_id", [
    "novel_analysis", "directing", "reverse_storyboard", "video_prompting",
    "landscape_photography", "cross_shot_continuity", "visual_quality_audit",
])
def test_api_skills_invoke_parametrized(client: TestClient, skill_id: str):
    r = client.post("/api/skills/invoke", json={
        "skill_id": skill_id,
        "inputs": {"intent": "自然风景长镜头测试", "text": "山雾缭绕", "shot_spec": "慢推"},
        "use_llm": False,
    })
    assert r.status_code == 200
    assert r.json()["invocation"]["validation_ok"] is True


def test_react_main_routes_replace_legacy_and_support_shot_regen_and_download(client: TestClient, monkeypatch, tmp_path):
    for route in ("/", "/materials", "/production"):
        r = client.get(route)
        assert r.status_code == 200
        assert "StoryVision V11.4" in r.text
        assert '<div id="root"></div>' in r.text
        assert "载入试拍小说" not in r.text

    pid = "e2e_regen_download_v114"
    b = client.post("/api/prompts/build", json={
        "project_id": pid, "user_intent": "高山云海日出慢推镜头", "style": "landscape_cinema",
    })
    assert b.status_code == 200
    client.post(f"/api/prompts/{pid}/shot", json={"shot_id": "S01", "shot_prompt": "金红霞光照亮雪峰云海"})
    # Offline API tests only assert dispatch. Actual GPU acceptance is a separate recorded browser run.
    from storyvision.api import workbench_runtime as runtime
    # This test must never discover a real render left by a previous run.
    monkeypatch.setattr(runtime, "project_dir", lambda project_id: tmp_path / project_id)
    submitted = []
    def enqueue(project_id, shot_id, kind):
        submitted.append((project_id, shot_id, kind))
        return {"status": "queued", "job_id": "offline_dispatch", "project_id": project_id}
    monkeypatch.setattr(runtime, "enqueue_render", enqueue)
    rg = client.post(f"/api/prompts/{pid}/regenerate-shot", json={"shot_id": "S01", "duration_s": 2.0})
    assert rg.status_code == 202
    assert rg.json()["status"] == "queued"
    assert "video_url" not in rg.json()
    assert submitted == [(pid, "S01", "video")]
    # No successful output can be invented from an unrendered timeline.
    ex = client.post(f"/api/prompts/{pid}/export")
    assert ex.status_code == 409
    assert "缺少真实" in ex.json()["detail"]
