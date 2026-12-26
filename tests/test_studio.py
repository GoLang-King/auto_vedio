from __future__ import annotations

import importlib
import json
import shutil
import subprocess
from zipfile import ZipFile

import pytest

from storyvision.core.director import atelier, reference
from storyvision.core.director.bible import Shot, StoryBible
from storyvision.core.pipeline.material_edit import plan_edit

STORY = "海风穿窗，女孩抓住白纸船。灯闪了一下，光掠过铜扣。她把开关推到底。"
BIBLE = StoryBible(title="试拍", shots=[
    Shot(shot_id="S01", shot_size="远景", source_text="海风穿窗，女孩抓住白纸船。",
         image_prompt="old frame", video_prompt="old direction"),
    Shot(shot_id="S02", shot_size="特写", source_text="灯闪了一下，光掠过铜扣。",
         image_prompt="old frame", video_prompt="old direction"),
    Shot(shot_id="S03", shot_size="中景", source_text="她把开关推到底。",
         image_prompt="old frame", video_prompt="old direction"),
])


def test_reviewed_plan_fields_and_usage(monkeypatch, tmp_path):
    monkeypatch.setattr(atelier, "analyze_chapter", lambda *a, **kw: BIBLE.model_copy(deep=True))
    monkeypatch.setattr(atelier.llm, "llm_settings", lambda: {
        "base_url": "http://127.0.0.1:8899/v1", "api_key": "", "model": "test"})
    counts = []
    def chat(messages, usage_out, **kw):
        counts.append(messages[0]["content"])
        context = json.loads(messages[1]["content"])
        assert context["reference"]["user_style_notes"] == "soft cool line"
        usage_out.update(model="test", prompt_tokens=100, completion_tokens=100, total_tokens=200)
        item = {key: "visible changes are specified across shadows and near objects. " * 3
                for key in atelier.ShotDesign.model_fields}
        item["motion"] = {"initial": "The paper boat rests on the window sill.",
                          "event": "A hand grips the paper boat and lifts it.",
                          "result": "The paper boat is held securely above the sill.",
                          "camera": "Locked tripod.", "atmosphere": "A curtain sways gently."}
        return json.dumps({"shots": [{"shot_id": x["shot_id"], **item} for x in context["shots"]]})
    monkeypatch.setattr(atelier.llm, "_chat", chat)
    plan = atelier.make_plan(STORY, workdir=tmp_path, title="试拍", brief="开场悬念",
                             reference={"user_style_notes": "soft cool line"})
    assert len(counts) == 4
    assert len(plan["usage"]) == 4
    assert "Opening state:" in plan["bible"]["shots"][0]["image_prompt"]
    assert "Performance:" not in plan["bible"]["shots"][0]["image_prompt"]
    assert "Grade:" not in plan["bible"]["shots"][0]["image_prompt"]
    assert "Continuity:" in plan["bible"]["shots"][0]["video_prompt"]
    bible = StoryBible.model_validate(plan["bible"])
    bible.shots[0].source_text = "虚假台词"
    with pytest.raises(ValueError, match="逐字引用"):
        atelier.validate_plan(bible, STORY)


def test_stage_review_guard_and_edited_prompt(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    api = importlib.import_module("storyvision.api.app")
    studio = importlib.import_module("storyvision.api.studio")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    tid = "stest"
    wd = tmp_path / tid
    (wd / "input").mkdir(parents=True)
    (wd / "input/story.txt").write_text(STORY, "utf-8")
    studio._save(wd / "input/studio.json", {"title": "试拍"})
    studio._save(wd / "input/plan.json", {"bible": BIBLE.model_dump(), "reference": None})
    studio._save(wd / "studio_state.json", {"status": "prompts"})
    calls = []
    monkeypatch.setattr(api._workers, "submit", lambda *args: calls.append(args))
    c = TestClient(api.app)
    assert c.post(f"/api/studio/{tid}/stage", json={"stage": "clips"}).status_code == 409
    prompts = {"S01": {"image_prompt": "user-approved composition", "video_prompt": "user-approved motion"}}
    assert c.post(f"/api/studio/{tid}/stage", json={"stage": "keyframes", "prompts": prompts}).status_code == 202
    assert calls[0][3]["bible"]["shots"][0]["image_prompt"] == "user-approved composition"
    assert c.post(f"/api/studio/{tid}/stage", json={"stage": "keyframes"}).status_code == 409


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_reference_reads_local_color_and_keeps_visual_separate(tmp_path):
    src = tmp_path / "red.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=192x256:d=2",
                    "-c:v", "libx264", str(src)], check=True)
    result = reference.analyze_reference(src, tmp_path / "frames")
    assert len(result["frames"]) == 12 and result["visual"] is None
    assert int(result["palette"]["midtones"][1:3], 16) > 180
    style = reference.style_context(result, "No faces")
    assert "colorbalance" in reference.finish_filter(style)
    style["measured"]["median_shot_seconds"] = 2.0
    paced = plan_edit("瀑布", style=style).beats
    assert min(s.seconds for s in paced) >= 2
    assert sum(s.seconds for s in paced) < 10
    invalid = tmp_path / "playlist.mp4"
    invalid.write_text("#EXTM3U\nfile:test.mp4")
    with pytest.raises(ValueError, match="MP4"):
        reference.analyze_reference(invalid, tmp_path / "reject")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
@pytest.mark.parametrize("handoff", ["cut", "mixed", "unavailable"])
def test_real_assembly_uses_approved_prompts_and_explicit_gates(monkeypatch, tmp_path, handoff):
    """Fixture renderer; real FFmpeg. External model availability is not a test dependency."""
    from types import SimpleNamespace
    from storyvision.core.pipeline import production

    wd = tmp_path / "work"
    (wd / "input").mkdir(parents=True)
    bible = BIBLE.model_copy(deep=True)
    if handoff == "mixed":
        bible.shots[0].transition, bible.shots[1].transition = "dissolve", "fade"
    (wd / "input/approved.json").write_text(bible.model_dump_json(), "utf-8")
    fixture = tmp_path / "moving.mp4"
    still = tmp_path / "still.png"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=192x320:d=3:r=24",
                    "-c:v", "libx264", str(fixture)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(fixture), "-frames:v", "1", "-threads", "1", str(still)], check=True)
    called = {"images": [], "clips": []}

    class Images:
        def __init__(self, **_): pass
        def generate(self, request, folder):
            called["images"].append(request.prompt)
            path = folder / (request.label + ".png")
            shutil.copyfile(still, path)
            return SimpleNamespace(path=path, error=None, elapsed_s=0., peak_vram_mb=0)

    class Clips:
        name = "tela"
        def __init__(self, **_): pass
        def health(self): return True
        def render(self, request):
            called["clips"].append(request.shot.action)
            out = wd / "tmp" / (request.shot.shot_id + ".mp4")
            shutil.copyfile(fixture, out)
            return SimpleNamespace(output=out, error=None, meta={"backend":"fixture"}, elapsed_s=0., peak_vram_mb=0)

    def load(kind, _):
        return {"image_backend": Images, "video_backend": Clips, "tts_backend": object}[kind]

    monkeypatch.setattr(production, "autoload_plugins", lambda: None)
    monkeypatch.setattr(production, "registry", SimpleNamespace(get=load))
    opts = production.ProductionOptions(workdir=wd, reviewed_plan=True, width=192, height=320,
                                         use_identity=False, stop_after="keyframes")
    frames = production.produce(STORY, opts)
    assert len(frames.keyframes) == 3 and not frames.clips and not frames.final
    assert called["images"] == ["old frame"] * 3 and not called["clips"]
    opts.stop_after = "clips"
    clips = production.produce(STORY, opts)
    assert len(clips.clips) == 3 and not clips.final
    assert called["clips"] == ["old direction"] * 3
    opts.stop_after = ""
    if handoff == "unavailable":
        def fail(*args, **kwargs):
            raise OSError("test: ZIP write failed")
        monkeypatch.setattr(production, "export_handoff", fail)
    final = production.produce(STORY, opts)
    assert final.final and final.final.is_file()
    assert len(called["clips"]) == 3  # Export reused the three approved takes.
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(final.final), "-f", "null", "-"], check=True)
    if handoff == "unavailable":
        assert not final.edit_bundle and not (wd / "final/edit-handoff.zip").exists()
        assert any("ZIP write failed" in e for e in final.errors)
        return
    assert final.edit_bundle
    with ZipFile(wd / "final/edit-handoff.zip") as bundle:
        assert bundle.testzip() is None
        timeline = json.loads(bundle.read("timeline.otio"))
        video, audio = timeline["tracks"]["children"]
        assert [c["name"] for c in video["children"] if c["OTIO_SCHEMA"] == "Clip.1"] == [
            "S01", "S02", "S03"]
        if handoff == "mixed":
            assert [t["name"] for t in video["children"] if t["OTIO_SCHEMA"] == "Transition.1"] == [
                "dissolve", "fade"]
        assert bundle.read("media/mix.wav") == final.mix_path.read_bytes()
        assert bundle.read("subtitle.ass") == final.ass.read_bytes()
        ff = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                      "-show_entries", "stream=nb_frames", "-of", "csv=p=0",
                                      str(final.final)], text=True)
        assert audio["children"][0]["source_range"]["duration"]["value"] == int(ff)
