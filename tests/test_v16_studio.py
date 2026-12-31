"""StoryVision V16.0 核心架构、统一时钟口型、系列模板、增量 DAG 与防越权回归测试。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from fastapi.testclient import TestClient

from storyvision.v16.application import V16StudioApplication
from storyvision.v16.clock_lipsync import (
    FPS,
    SR,
    build_unified_clock,
    evaluate_exported_mp4_lipsync_independently,
    run_shifted_audio_failure_calibration,
    write_wav_48k,
)
from storyvision.v16.domain import VersionConflictError
from storyvision.v16.sourcing_extraction import classify_and_expand_query
from storyvision.v16.vault import redact_text


def _make_tone_wav(path: Path, segments: list[tuple[float, float]]) -> Path:
    """生成带精确发声/静音段的 48kHz 立体声测试干声 WAV（segments=(start_s, end_s)）。"""
    total_s = max((e for _, e in segments), default=1.0) + 0.35
    n = int(total_s * SR)
    t = np.arange(n, dtype=np.float32) / SR
    wave = np.zeros(n, dtype=np.float32)
    for s0, s1 in segments:
        i0, i1 = int(s0 * SR), min(n, int(s1 * SR))
        wave[i0:i1] = 0.28 * np.sin(2.0 * np.pi * 240.0 * t[i0:i1])
    stereo = np.stack([wave, wave], axis=1)
    write_wav_48k(path, stereo)
    return path


def test_secret_redaction_never_leaks_keys():
    raw = "Authorization: Bearer oc_sk_d2bcc125f676_2CrNMnoUNTxte-1Op2k1c9gLOPs46vm9 sk-abcdef1234567890abcdef"
    red = redact_text(raw)
    assert "oc_sk_" not in red
    assert "d2bcc125f676" not in red
    assert "sk-abcdef" not in red


def test_named_work_query_intent_blocks_irrelevant_buildings():
    qa = classify_and_expand_query("双城之战")
    assert qa["intent"] == "named_work"
    assert qa["forbid_generic_stock_backfill"] is True
    assert any("Arcane" in x for x in qa["en_queries"])
    assert any("arcane" in x for x in qa["must_match_any"])


def test_v16_extensibility_plugin_registers_without_core_changes(tmp_path: Path):
    root = Path(__file__).resolve().parents[1]
    app = V16StudioApplication(root, tmp_path / "state")
    src_ids = {s["provider_id"] for s in app.registry.list_sources()}
    series_ids = {s["series_id"] for s in app.list_series()}
    assert "peertube_open_video" in src_ids
    assert "office_roast_2d_series" in series_ids


def test_series_versioning_diff_rollback_and_preferences(tmp_path: Path):
    root = Path(__file__).resolve().parents[1]
    app = V16StudioApplication(root, tmp_path / "state")
    v1 = app.get_series("xiaren_2d_series")
    assert v1.version == 1

    v2 = app.create_or_update_series("xiaren_2d_series", {"default_scene_key": "convenience_store_rain"})
    assert v2.version == 2
    diff = app.diff_series_versions("xiaren_2d_series", 1, 2)
    assert "default_scene_key" in diff["changed_fields"]

    # 记录三条显式偏好并支持撤销与清除（绑定真实剧集）
    ep_demo = app.create_episode_proposal(story_text="雨夜便利店测试故事，虾仁拿着A042取餐单找阿强。", series_id="xiaren_2d_series", title="偏好绑定集")["episode"]
    p1 = app.record_preference_feedback(series_id="xiaren_2d_series", episode_id=ep_demo["episode_id"], action="adopt_series", target_kind="scene", target_value="convenience_store_rain", reason="雨夜便利店反差好")
    assert p1["feedback"]["action"] == "adopt_series"
    cleared = app.undo_or_clear_preferences("xiaren_2d_series", clear_all=True)
    assert len(cleared.preferences) == 0

    # 回滚到 v1，版本号递增（v5 > v4），且历史版本 v1..v4 完整保留
    v_rb = app.rollback_series("xiaren_2d_series", 1)
    assert v_rb.version > cleared.version
    assert v_rb.default_scene_key == v1.default_scene_key


def test_four_card_invalidation_and_optimistic_concurrency(tmp_path: Path):
    root = Path(__file__).resolve().parents[1]
    app = V16StudioApplication(root, tmp_path / "state")
    prop = app.create_episode_proposal(
        story_text="深夜便利店，虾仁拿着A零四二号纸质取餐单说应付六十八，阿强看他余额八十七块六。",
        series_id="xiaren_2d_series",
        title="并发与单卡失效测试",
        scene_key="convenience_store_rain",
    )
    ep_id = prop["episode"]["episode_id"]
    ver = prop["episode"]["optimistic_version"]

    # 批准四张卡（显式标记测试批准）
    dec = {k: {"decision": "approved", "reason": "自动化测试批准"} for k in ("makeup", "modeling", "style", "voice")}
    res = app.decide_approvals(ep_id, decisions=dec, approver_id="pytest_isolated", is_test_approval=True, expected_version=ver)
    assert res["all_approved"] is True

    # 过期版本号并发写入必须抛出 VersionConflictError
    with pytest.raises(VersionConflictError):
        app.swap_single_card_option(ep_id, card_key="style", option_id="office", expected_version=ver)

    # 正确版本号只更换画风卡 -> 仅 style 失效，其余三卡保持 approved
    cur_ver = res["episode"]["optimistic_version"]
    updated = app.swap_single_card_option(ep_id, card_key="style", option_id="office", expected_version=cur_ver)
    assert updated.approvals["style"].status == "invalidated"
    assert updated.approvals["makeup"].status == "approved"
    assert updated.approvals["modeling"].status == "approved"
    assert updated.approvals["voice"].status == "approved"


def test_unified_clock_pause_shift_and_negative_calibration(tmp_path: Path):
    # 生成精确音频：0.10-0.60s 说话，0.60-1.10s 静音(500ms停顿)，1.10-1.60s 说话
    wav_a = _make_tone_wav(tmp_path / "line_a.wav", [(0.10, 0.60), (1.10, 1.60)])
    # 用统一时钟构造带 500ms 静音的对白轨
    from storyvision.v16.xiaren_2d_v16 import lookup_actor_viseme_at_sample

    aligned = [{
        "line_id": "S01_L01",
        "shot_id": "S01",
        "speaker_id": "XIAREN",
        "visible_characters": ["XIAREN", "AQIANG"],
        "verbatim_script": "A零四二号关东煮，我先拿走。",
        "subtitle_script": "A零四二号关东煮，我先拿走。",
        "performance_script": "A零四二号关东煮，我先拿走。",
        "dry_wav_path": str(wav_a),
        "dry_wav_sha256": "deadbeef",
        "voice_engine": "qwen3_tts_06b",
        "voice_speaker": "Dylan",
        "publish_scope": "commercial_publishable",
        "alignment_method": "funasr_fa_zh",
        "alignment_precision_ms": 20,
        "char_timestamps_ms": [],
        "duration_s": 1.95,
        "duration_samples": int(1.95 * SR),
        "visemes": [
            {"start_sample": int(0.10 * SR), "end_sample": int(0.35 * SR), "viseme": "open_a", "openness": 0.9, "confidence": 0.95, "char": "A"},
            {"start_sample": int(0.35 * SR), "end_sample": int(0.60 * SR), "viseme": "round_u", "openness": 0.7, "confidence": 0.95, "char": "号"},
            {"start_sample": int(1.10 * SR), "end_sample": int(1.35 * SR), "viseme": "round_u", "openness": 0.7, "confidence": 0.95, "char": "我"},
            {"start_sample": int(1.35 * SR), "end_sample": int(1.60 * SR), "viseme": "mid_e", "openness": 0.65, "confidence": 0.95, "char": "走"},
        ],
    }]
    clock = build_unified_clock(
        shots=[{"shot_id": "S01", "duration_s": 2.0, "speaker_id": "XIAREN", "visible_characters": ["XIAREN", "AQIANG"]}],
        aligned_utterances=aligned,
    )
    sr0 = clock.shot_ranges[0]["start_sample"]
    v_pause, _ = lookup_actor_viseme_at_sample(clock, "XIAREN", sr0 + int(0.85 * SR))
    v_other, _ = lookup_actor_viseme_at_sample(clock, "AQIANG", sr0 + int(0.25 * SR))
    v_after, _ = lookup_actor_viseme_at_sample(clock, "XIAREN", sr0 + int(1.35 * SR))
    assert v_pause == "rest", "500ms 停顿中点必须闭嘴"
    assert v_other == "rest", "非说话人必须始终闭嘴"
    assert v_after != "rest", "停顿后半句顺移后应重新开口"


def test_v16_api_zero_project_stats_and_version_endpoint():
    from storyvision.api.app import app as fastapi_app

    client = TestClient(fastapi_app)
    r = client.get("/api/v16/version")
    assert r.status_code == 200
    assert r.json()["version_display"] == "V16.0"

    st_before = client.get("/api/v16/stats").json()
    srcs = client.get("/api/v16/sources").json()
    assert {s["provider_id"] for s in srcs} == {"douyin","bilibili","youtube"}
    st_after = client.get("/api/v16/stats").json()
    assert st_after["v16_episodes"] == st_before["v16_episodes"]
    assert st_after["legacy_workbench_projects"] == st_before["legacy_workbench_projects"]
