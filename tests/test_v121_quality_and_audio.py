"""StoryVision V12.1 电影级成片质量专项回归测试。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from storyvision.core.audio.sound_studio_v12 import (
    DialogueLine,
    lock_character_voices,
    probe_audio_metrics,
    produce_film_soundtrack,
)
from storyvision.core.audio import synth
from storyvision.core.director.film_director_v12 import compile_concise_ref2va_prompt, plan_film_v12
from storyvision.visual_quality.auto_review import review_generated_video
from storyvision.visual_quality.identity_sface import models_available
from storyvision.api.app import app


def test_character_voice_locking_and_new_sfx_recipes(tmp_path: Path) -> None:
    voices = lock_character_voices([
        {"asset_id": "CHAR_01", "name": "林岚", "gender": "女"},
        {"asset_id": "CHAR_02", "name": "陈默", "gender": "男"},
        {"asset_id": "CHAR_03", "name": "周平", "gender": "男", "age_build": "50岁成熟"},
    ])
    assert voices["CHAR_01"] != voices["CHAR_02"]
    assert voices["CHAR_02"] != voices["CHAR_03"]
    assert voices["NARRATOR"]

    for recipe in ("ocean", "creek", "birds", "train"):
        arr = synth.sfx(recipe, 1.5, seed=7)
        assert arr.shape[1] == 2
        assert float(abs(arr).max()) > 0.01


def test_sound_studio_natural_landscape_prohibits_lipsync_and_is_non_silent(tmp_path: Path) -> None:
    m = produce_film_soundtrack(
        out_dir=tmp_path / "nature_audio",
        total_duration_s=5.0,
        style="natural_landscape",
        mood="hope",
        ambience_recipe="ocean",
        characters=[],
        dialogue_lines=[],
        foley_cues=[{"recipe": "birds", "start_s": 0.5, "duration_s": 2.5}],
    )
    assert m["lipsync_prohibited"] is True
    assert m["audio_metrics"]["has_audio"] is True
    assert m["audio_metrics"]["non_silent"] is True
    assert Path(m["master_m4a"]).is_file()
    assert Path(m["stems"]["ambience"]).is_file()
    assert Path(m["stems"]["music"]).is_file()


def test_v121_director_film_state_six_questions_and_concise_prompt() -> None:
    plan = plan_film_v12(
        title="雨夜车站",
        story_or_concept="两个老友在雨夜火车站重逢并交换一封迟来的信。",
        style="realistic_cinema",
        target_duration_s=30.0,
        use_llm=False,
    )
    assert plan["version"] == "V12.1"
    assert "film_state" in plan
    assert "emotion_arc" in plan["film_state"]
    assert "voice_map" in plan
    assert len(plan["shots"]) >= 4
    s0 = plan["shots"][0]
    assert set(s0["director_six_questions"].keys()) == {
        "why_needed",
        "plot_advancement",
        "character_action",
        "emotion_shift",
        "transition_from_prev",
        "inherit_to_next",
    }
    p = compile_concise_ref2va_prompt(
        style="realistic_cinema",
        shot_size="medium shot",
        camera_motion="slow dolly in",
        subject_anchor="woman in trench coat",
        action_start="Stands under station awning",
        action_process="Opens an envelope carefully",
        action_end="Looks up toward the platform",
        scene_lighting="warm tungsten overhead light in rain",
        has_character_ref=True,
    )
    assert "<Picture 1>" in p and "<Picture 2>" in p
    assert "Start:" in p and "Action:" in p and "End:" in p


def test_sface_models_present_and_4tier_review_rejects_silent_v120_baseline() -> None:
    assert models_available() is True
    v120_urban = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v12.0/production/v12_urban_drama_1080p.mp4")
    if v120_urban.is_file():
        rep = review_generated_video(v120_urban, style="realistic_cinema", require_audio=True, min_duration_s=40.0)
        d = rep.to_dict()
        assert d["passed"] is False
        assert d["tiers"]["tier1_technical_integrity"]["has_non_silent_audio"] is False
        assert d["identity_metrics"]["method"] == "opencv_yunet_sface_128d"
        assert d["review_provenance"]["human_review"] == "pending_visual_contact_sheet_inspection"


def test_v121_audio_api_endpoint() -> None:
    client = TestClient(app)
    r = client.post(
        "/api/v12/audio/produce",
        json={
            "project_id": "pytest_v121_audio",
            "total_duration_s": 4.0,
            "style": "natural_landscape",
            "mood": "warm",
            "ambience_recipe": "creek",
            "characters": [],
            "dialogue_lines": [],
            "foley_cues": [{"recipe": "birds", "start_s": 0.4, "duration_s": 1.8}],
        },
    )
    assert r.status_code == 200
    m = r.json()["sound_manifest"]
    assert m["audio_metrics"]["non_silent"] is True
    assert probe_audio_metrics(Path(m["master_m4a"]))["has_audio"] is True
