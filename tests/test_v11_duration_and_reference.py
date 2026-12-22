"""Frame-budget regressions and an offline test of a cut after 45 seconds."""
import shutil
from pathlib import Path

import pytest

from storyvision.core.director import analyze, atelier, reference
from storyvision.core.editors import assemble as ed


@pytest.mark.parametrize(("target", "n"), [(5, 1), (10, 2), (15, 3), (30, 6), (60, 12)])
def test_exact_frames_with_transitions(target, n):
    transitions = ["dissolve" if i % 2 else "fade" for i in range(n - 1)]
    durations = ed.fit_picture_duration([3.5, 4.4, 6.6][:n] if n <= 3 else [5.] * n,
                                        [1.6] * n, transitions, target, 24)
    starts, overlaps, total = ed.picture_timeline(durations, transitions, 24)
    assert total == target
    assert all(d - o >= 1.78 for d, o in zip(durations, overlaps + [0]))
    assert len(starts) == n


def test_duration_cannot_silently_cut_speech():
    with pytest.raises(ValueError, match="完整语音"):
        ed.fit_picture_duration([5], [4.9], [], 5, 24)


def test_micro_scene_rejects_extra_shots_and_keeps_grounding(monkeypatch):
    source = "她把地图递向陌生人。窗外的灯随雨点晃动。"
    shot = {"shot_id": "S01", "shot_size": "中景", "source_text": "她把地图递向陌生人。",
            "image_prompt": "A folded map in her hand", "video_prompt": "She holds out the map"}
    answers = iter([{"shots": [shot, {**shot, "shot_id": "S02"}]}, {"shots": [shot]}])
    requests = []

    def chat(messages, **kwargs):
        requests.append(messages)
        return next(answers)

    monkeypatch.setattr("storyvision.core.models.llm.llm_settings", lambda *args, **kwargs: {})
    monkeypatch.setattr("storyvision.core.models.llm._chat", chat)
    monkeypatch.setattr("storyvision.core.models.llm._extract_json", lambda result: result)
    result = analyze.analyze_chapter(source, strict_source=True, micro_scene=True)
    atelier.validate_plan(result, source, target_duration_s=5)
    with pytest.raises(ValueError, match="过少"):
        atelier.validate_plan(result, source)
    assert len(result.shots) == 1
    assert result.shots[0].source_text in source
    assert "恰好一镜" in requests[0][0]["content"]
    assert "必须恰好一镜" in requests[1][-1]["content"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs FFmpeg")
def test_reference_scans_past_first_45_seconds(tmp_path: Path):
    video = tmp_path / "late-cut.mp4"
    ed.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=black:s=160x96:r=6:d=46",
            "-f", "lavfi", "-i", "color=white:s=160x96:r=6:d=4",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-c:v", "libx264", str(video)])
    result = reference.analyze_reference(video, tmp_path / "frames")
    assert result["scan_seconds"] == pytest.approx(50., abs=0.17)
    assert result["cut_candidates_s"] == pytest.approx([46.], abs=0.17)
    assert sum(result["shot_intervals_s"]) == pytest.approx(50., abs=0.17)
