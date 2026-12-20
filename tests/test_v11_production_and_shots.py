from pathlib import Path
import shutil
import subprocess

from fastapi.testclient import TestClient
import pytest

from storyvision.api import production, studio
from storyvision.core.acceptance.delivery_gate import check_pictures
from storyvision.core.pipeline.shot_boundaries import shot_segments, detect_cuts
from storyvision.core.pipeline.takes import file_sha


def test_controller_runs_each_stage_in_order(tmp_path, monkeypatch):
    wd = tmp_path / "p1"
    cfg = studio.PlanInput(story="A character looks onto the empty rainy platform", style_route="drama")
    studio._save(wd / "input/studio.json", cfg.model_dump())
    (wd / "input/story.txt").write_text(cfg.story)
    studio._save(wd / "studio_state.json", {"status": "planning"})
    studio._save(wd / production._CONTROL, {"desired": "run", "status": "queued"})
    stage_log = []

    def run_plan(wd, body, ref):
        assert body.story == cfg.story
        stage_log.append("plan")
        studio._save(wd / "input/plan.json", {"bible": {"shots": []}})
        studio._save(wd / "studio_state.json", {"status": "prompts"})

    def run_stage(wd, stage, plan, resume):
        stage_log.append(stage)
        resulting = dict(keyframes="frames", clips="clips", export="done")[stage]
        studio._save(wd / "studio_state.json", {"status": resulting})

    monkeypatch.setattr(studio, "_run_plan", run_plan)
    monkeypatch.setattr(studio, "_run_stage", run_stage)
    production._execute(wd)
    assert production._control(wd)["status"] == "done"
    assert stage_log == ["plan", "keyframes", "clips", "export"]


def test_no_render_can_start_when_paused_and_history_persists(tmp_path):
    studio._save(tmp_path / production._CONTROL, {"desired": "pause", "status": "queued"})
    production._execute(tmp_path)
    assert production._control(tmp_path)["status"] == "paused"
    assert not (tmp_path / "studio_state.json").exists()


def test_api_submissions_are_idempotent_and_recoverable(monkeypatch, tmp_path):
    from storyvision.api import app as service
    monkeypatch.setattr(service, "ARTIFACTS", tmp_path)
    scheduled = []
    monkeypatch.setattr(production, "_schedule", lambda wd: scheduled.append(wd))
    client = TestClient(service.app)
    body = {"request_id": "1" * 32, "concept": "A woman turns beside the railing"}
    first = client.post("/api/production", json=body)
    second = client.post("/api/production", json=body)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert len(scheduled) == 1
    conflict = client.post("/api/production", json={**body, "concept": body["concept"] + " at night"})
    assert conflict.status_code == 409
    production.resume_pending()
    assert scheduled[0] == scheduled[-1] and len(scheduled) == 2
    assert client.get("/api/production").json()[0]["task_id"] == first.json()["task_id"]


def test_inventory_links_more_than_100_assets_without_marking_them_generated():
    shots = [{"shot_id": f"S{i:03}", "characters": ["C1"], "scene_id": "L1"} for i in range(120)]
    detail = {"plan": {"bible": {"characters": [{"id": "C1"}], "scenes": [{"id": "L1"}], "shots": shots}},
              "assets": {}, "references": [{"id": "v123"}]}
    graph = production._inventory(detail)
    assert len(graph) == 243
    assert len({x["id"] for x in graph}) == len(graph)
    assert graph[-2]["depends_on"] == ["character:C1", "scene:L1"]
    assert graph[-1]["depends_on"] == ["keyframe:S119"]
    assert all(x["status"] == "pending" for x in graph[1:])


def test_reference_bytes_are_blocked_before_the_picture_probe(tmp_path):
    clip = tmp_path / "copied.mp4"
    clip.write_bytes(b"not an actual media file")
    results = check_pictures(["S01"], {"S01": clip}, {"S01": {"mode": "tela"}},
                             require_video_origin=True, reference_hashes={file_sha(clip)})
    assert [r.code for r in results] == ["reference_only"]
    assert results[0].needs_retake


def test_subtitle_candidate_preserves_long_shot_and_dialogue_crossing_cut():
    cues = [{"start": 7.2, "end": 11.1, "speaker": "阿兰", "text": "请等我一下"},
            {"start": 18., "end": 19., "speaker": "旁人", "text": "我没听清"}]
    hit = shot_segments([2., 10., 15., 20.], 24., cues, "找到阿兰的镜头")
    assert [(row["start"], row["end"]) for row in hit] == [(2., 15.)]
    assert hit[0]["text"] == ""  # Cue is a search hint, not new burnt-in narration.


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires FFmpeg")
def test_real_edit_detector_scans_color_cut_and_rejects_damage(tmp_path: Path):
    out = tmp_path / "hard-cut.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=128x128:r=24:d=2",
                    "-f", "lavfi", "-i", "color=white:s=128x128:r=24:d=2",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-c:v", "libx264", str(out)], check=True)
    assert detect_cuts(out, 4.) == pytest.approx([2.])
    bad = tmp_path / "damaged.mp4"
    bad.write_bytes(b"not a video")
    with pytest.raises(ValueError, match="解码"):
        detect_cuts(bad, 4.)


def test_short_novel_budget_is_enforced_after_plan_review():
    from storyvision.core.director.atelier import validate_plan
    from storyvision.core.director.bible import StoryBible
    text = "雨落在手上，窗外有人敲门"
    shots = [{"shot_id": "S01", "shot_size": "全景", "source_text": "雨落在手上",
              "image_prompt": "wide shot", "video_prompt": "raindrops hit a hand"},
             {"shot_id": "S02", "shot_size": "近景", "source_text": "窗外有人敲门",
              "image_prompt": "close up", "video_prompt": "a person knocks on glass"}]
    bible = StoryBible.model_validate({"shots": shots})
    validate_plan(bible, text, target_duration_s=10)
    with pytest.raises(ValueError, match="恰好 3 镜"):
        validate_plan(bible, text, target_duration_s=15)


def test_final_download_uses_scoped_relative_urls(tmp_path):
    (tmp_path / "final").mkdir()
    path = tmp_path / "final/final.mp4"
    path.write_bytes(b"file")
    assert production._relative_output(tmp_path, str(path)) == "final/final.mp4"
    assert production._relative_output(tmp_path, "final/final.mp4") == "final/final.mp4"
    assert production._relative_output(tmp_path, "final/missing.mp4") is None
    assert production._relative_output(tmp_path, "../outside.mp4") is None
