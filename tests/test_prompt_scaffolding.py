"""Editor scaffolding must not crowd actual motion prompts until authored."""
from storyvision.prompts.engine import PromptEngine


def test_only_authored_frame_and_interval_plans_enter_model_request(tmp_path):
    engine = PromptEngine(tmp_path / "prompts.db")
    timeline = engine.build_project_plan(project_id="scaffold", user_intent="The child turns a blue paper windmill.", shots_input=[{
        "shot_id": "S01", "duration_s": 6, "video_prompt": "A child gently blows on a blue paper windmill.",
        "image_prompt": "A child holding a blue paper windmill.",
    }])
    shot = timeline["state"]["shots"][0]
    request = engine.compile_shot_request(shot)
    assert request.positive_prompt == shot["shot_prompt"]
    assert request.control_mode == "shot_level_native"
    assert len(shot["intervals"]) == 3
    assert request.time_intervals == []
    edited = engine.edit_interval("scaffold", "S01", 0, 2, "The windmill starts rotating slowly.")
    shot = edited["state"]["shots"][0]
    request = engine.compile_shot_request(shot)
    assert "starts rotating slowly" in request.positive_prompt
    assert request.control_mode == "shot_text_conditioning_only"
    assert len(request.time_intervals) == 1
    edited = engine.edit_frame("scaffold", 3, "The child's cheeks puff gently.")
    request = engine.compile_shot_request(edited["state"]["shots"][0])
    assert "cheeks puff gently" in request.positive_prompt
    assert len(request.keyframe_anchors) == 1


def test_legacy_authored_intervals_keep_their_controls(tmp_path):
    engine = PromptEngine(tmp_path / "prompts.db")
    request = engine.compile_shot_request({"shot_id": "old", "shot_prompt": "A person walks.",
        "intervals": [{"start_s": 1, "end_s": 2, "prompt": "The person turns."}]})
    assert "The person turns." in request.positive_prompt
