"""Location and prop references inherit global style without shot actors."""
import pytest

from storyvision.api import workbench_runtime as runtime


@pytest.mark.parametrize("style", [
    {"texture": "35mm photographic texture", "palette": "cool stone and warm light"},
    "35mm photographic texture, cool stone and warm light",
    "35mm photographic texture; readable faces, natural skin and cloth",
])
def test_scene_asset_prompt_does_not_inherit_foreground_shot_subject(monkeypatch, style):
    class Engine:
        def get_timeline(self, pid):
            return {"cursor_version": 2, "state": {"layers": {
                "4_character_scene_bible": {"scenes": [{"id": "SC1", "name": "alley"}],
                    "style": style,
                    "shots": [{"shot_id": "S01", "characters": ["C1"], "props": ["P1"], "scene_id": "SC1"}]},
                "2_director_plan": {"design": {"S01": {"render": "UNRELATED_ACTOR_AND_PINWHEEL", "grade": "shot-specific grading"}}},
            }}}
    monkeypatch.setattr(runtime, "get_prompt_engine", Engine)
    monkeypatch.setattr(runtime, "new_job", lambda *args: args)
    submitted = runtime.visual_asset("asset_scope", runtime.VisualAssetBody(
        asset_id="SC1", kind="scene", prompt="Empty wet alley, one bench, no people."))
    prompt = submitted[6]["image_prompt"]
    assert "Empty wet alley" in prompt
    assert "35mm photographic texture" in prompt
    assert "UNRELATED_ACTOR_AND_PINWHEEL" not in prompt
    assert "readable faces" not in prompt


@pytest.mark.parametrize("mode", [None, "first_frame", "reference_only"])
def test_render_passes_selected_frame_through_actual_conditioning_mode(monkeypatch, tmp_path, mode):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from storyvision.plugins import video_tela
    from storyvision.prompts.engine import PromptEngine
    from storyvision.visual_quality import gpu_lock

    root = tmp_path / "project"
    root.mkdir()
    engine = PromptEngine(tmp_path / "prompts.db")
    timeline = engine.build_project_plan(project_id="conditions", user_intent="Morning light gradually reaches a ridge.")
    shot = timeline["state"]["shots"][0]
    if mode:
        shot["model_params"]["conditioning_mode"] = mode
    frame = root / "selected-frame.png"
    frame.write_bytes(b"offline conditioning fixture")
    runtime.save(root / "takes.json", [{"take_id": "frame", "shot_id": "S01", "kind": "keyframe", "file": frame.name}])
    runtime.save(root / "selection.json", {"S01:keyframe": "frame"})
    monkeypatch.setattr(runtime, "project_dir", lambda pid: root)
    monkeypatch.setattr(runtime, "get_prompt_engine", lambda: engine)
    monkeypatch.setattr(gpu_lock, "acquire_gpu_lock", lambda **kwargs: nullcontext())
    monkeypatch.setattr(runtime, "validate_video", lambda *args: {"sha256": "offline"})
    captured = []

    class Backend:
        def __init__(self, **kwargs):
            pass

        def render(self, request):
            captured.append(request)
            output = root / "offline-video-fixture.mp4"
            output.write_bytes(b"unit fixture only")
            return SimpleNamespace(error=None, output=output, meta={})

    monkeypatch.setattr(video_tela, "TelaBackend", Backend)
    result = runtime.render("conditions", "S01", "video", shot, 1)
    request = captured[0]
    manifest = runtime.read(root / result["request"])
    if mode == "reference_only":
        assert request.first_frame is None
        assert request.extra["ref_paths"] == [str(frame)]
        assert manifest["references"][0]["sha256"] == runtime.digest(frame)
        assert manifest["conditioning"]["first_frame"] is None
    else:
        assert request.first_frame == frame
        assert request.extra["ref_paths"] == []
        assert manifest["conditioning"]["first_frame"]["sha256"] == runtime.digest(frame)
    assert manifest["conditioning"]["mode"] == (mode or "first_frame")
