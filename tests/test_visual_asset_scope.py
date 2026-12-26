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
