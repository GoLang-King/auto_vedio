"""StoryVision V15.2 导演逻辑、字幕防重叠、情绪配音与草稿诚实状态回归测试。"""

from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from storyvision.api.app import app
from storyvision.v15.cgi_comedy_v152 import parse_srt_to_non_overlapping_cues
from storyvision.v15.emotional_voice_v152 import CHARACTER_VOICE_BIBLE, EMOTION_SPECS, normalize_emotion
from storyvision.v15.social_drafts import create_social_draft
from storyvision.v15.stateful_director_v152 import (
    LogicalShotSpec,
    align_shots_to_actual_dialogue_durations,
    validate_and_enforce_continuity,
)

client = TestClient(app)


def test_srt_overlap_clipper_eliminates_dual_subtitles():
    overlapping_srt = (
        "1\n00:00:00,100 --> 00:00:05,800\n紫霸：第一句故意超时侵入下一镜\n\n"
        "2\n00:00:04,000 --> 00:00:07,500\n小浣熊：第二句在4秒准时开始\n"
    )
    cues = parse_srt_to_non_overlapping_cues(overlapping_srt)
    assert len(cues) == 2
    assert cues[0]["subtitle_end_s"] < cues[1]["subtitle_start_s"]


def test_stateful_director_rejects_uniform_durations_and_inherits_props():
    shots = [
        LogicalShotSpec(
            shot_id=f"S0{i}",
            duration_s=4.0,  # 故意传入机械等长 4.0s
            shot_type="reaction_pause" if i == 2 else "establishing_two_shot",
            narrative_purpose="测试",
            character_motivation="测试",
            visible_characters=["C_THANOS", "C_RACCOON"],
            speaker_id="NONE" if i == 2 else "C_THANOS",
            speaker_name="紫霸",
            dialogue="" if i == 2 else "测试台词",
            emotion_from="calm",
            emotion_to="guilty",
            start_state="站立",
            action_process="藏托盘",
            end_state="托盘藏在身后",
            camera_position="medium",
            axis_180_rule="A_left_facing_right | B_right_facing_left",
            eyeline_target="right",
            inherited_prop_state={},
            updated_prop_state={"tray": "hidden"} if i == 1 else {},
            prev_shot_link="",
            cut_reason="反应切镜",
            edit_transition="j_cut" if i == 2 else "hard_cut",
        )
        for i in (1, 2, 3)
    ]
    rep = validate_and_enforce_continuity(shots)
    assert rep["passed"] is True
    assert rep["duration_std_s"] >= 0.30
    assert shots[1].inherited_prop_state.get("tray") == "hidden"
    assert shots[2].inherited_prop_state.get("tray") == "hidden"

    tl = align_shots_to_actual_dialogue_durations(shots, {"S01": 4.9, "S03": 3.2})
    assert tl[0]["audio_end_s"] < tl[2]["audio_start_s"]
    assert tl[0]["duration_s"] >= 4.9


def test_eight_emotions_and_series_registry_api():
    for zh in ("愤怒", "嘲讽", "心虚", "委屈", "惊讶", "不耐烦", "激动", "平静"):
        assert normalize_emotion(zh) in EMOTION_SPECS
    assert {"C_THANOS", "C_RACCOON", "XIAREN", "AQIANG", "BOSS"} <= set(CHARACTER_VOICE_BIBLE.keys())

    r = client.get("/api/v15/series")
    assert r.status_code == 200
    series = r.json()["series"]
    assert "xiaren_2d_series" in series and "thanos_raccoon_cgi_series" in series


def test_social_draft_never_fakes_platform_verified(tmp_path: Path):
    mp4 = tmp_path / "t.mp4"
    mp4.write_bytes(b"0000ftypmp42" + b"\x00" * 64)
    d = create_social_draft(
        project_id="p1",
        platform="xiaohongshu",
        video_path=mp4,
        cover_path=None,
        title="测试仅草稿",
        caption="不自动发布",
        hashtags=["AI短剧"],
    )
    assert d["auto_publish"] is False
    assert d["platform_draft_verified"] is False
