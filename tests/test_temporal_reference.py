"""Sampling, privacy routing and segment retention regression tests."""
import json

import pytest

from storyvision.core.director import reference, temporal


def test_sampling_retains_shot_phases_and_motion_triplets():
    motion = {"motion_candidates": [{"seconds": 4, "frame_difference": .1}]}
    plan = temporal.sampling_plan(10, [2, 7], motion)
    assert plan["times_s"] == sorted(set(plan["times_s"]))
    assert all(t in plan["times_s"] for t in [3.833, 4, 4.167, 2.15, 6.85])
    assert plan["complete_candidate_coverage"]
    limited = temporal.sampling_plan(10, [2, 7], motion, max_frames=12)
    assert len(limited["times_s"]) == 12
    assert limited["omitted_times_s"]
    assert not limited["complete_candidate_coverage"]


def test_read_visual_preserves_late_segments_and_image_order(tmp_path, monkeypatch):
    from storyvision.core.models import llm
    monkeypatch.setattr(reference, "vlm_settings", lambda: {"base_url": "http://127.0.0.1:9876/v1", "model": "offline-unit", "api_key": ""})
    calls = []

    def chat(messages, **kwargs):
        calls.append(messages[0]["content"])
        return json.dumps({key: "离线请求契约测试字段" for key in reference.VisualReading.model_fields})

    monkeypatch.setattr(llm, "_chat", chat)
    frames = []
    for i in range(25):
        path = tmp_path / f"{i}.jpg"
        path.write_bytes(f"offline image transport fixture {i}".encode())
        frames.append({"file": path.name, "seconds": i * 3})
    result, usage = reference._read_visual(tmp_path, list(reversed(frames)))
    assert usage["frames_analyzed"] == 25
    assert len(result["temporal_segments"]) == 4
    assert result["temporal_segments"][-1]["end_s"] == 72
    assert len(calls) == 4
    assert "72s" in calls[-1][0]["text"]
    traces = [json.loads(p.read_text()) for p in tmp_path.glob("vision-*.json")]
    assert sum(len(row["frames"]) for row in traces) == 25
    assert all(row["status"] == "completed" for row in traces)


def test_remote_media_requires_explicit_authorization(tmp_path, monkeypatch):
    monkeypatch.delenv("STORYVISION_ALLOW_REMOTE_MEDIA", raising=False)
    monkeypatch.setattr(reference, "vlm_settings", lambda: {"base_url": "https://example.org/v1", "model": "remote", "api_key": ""})
    with pytest.raises(ValueError, match="尚未授权"):
        reference._read_visual(tmp_path, [{"file": "never-open.jpg", "seconds": 0}])
