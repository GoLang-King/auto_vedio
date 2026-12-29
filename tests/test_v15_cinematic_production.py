"""StoryVision V15.0 影视级生产核心架构单元测试。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from storyvision.api.app import app
from storyvision.v15.continuity_engine import SceneState, ShotState, plan_next_shot_conditioning
from storyvision.v15.independent_review import WEIGHTS_100
from storyvision.v15.model_router import route_model_for_shot
from storyvision.v15.performance_camera import CameraIntent, PerformanceEvent, compile_intent_driven_prompt
from storyvision.v15.skill_suite import V15_SKILLS, invoke_v15_skill
from storyvision.v15.sound_events import SoundEvent, build_sound_event_timeline_and_mix


def test_v15_13_executable_skills_and_audit_log(tmp_path: Path) -> None:
    assert len(V15_SKILLS) == 13
    log_p = tmp_path / "skill_audit.jsonl"
    for sid in V15_SKILLS:
        rec = invoke_v15_skill(sid, {"scene_type": "after_rain_city_street", "framing": "medium"}, audit_log_path=log_p)
        assert rec["ok"] is True
        assert rec["output"]
    assert len(log_p.read_text("utf-8").splitlines()) == 13


def test_v15_intent_driven_prompt_allows_intentional_still_and_centered_framing() -> None:
    cam = CameraIntent(movement="static_tripod", framing="medium", composition_rule="centered_confrontation", zoom_expected=False)
    perf = PerformanceEvent(
        character_id="CHAR_01",
        character_desc_en="young woman in dark coat",
        motivation="absorb shocking news",
        emotion_start="numb",
        emotion_end="quiet tears",
        eyeline_target="slightly off camera left",
        prep_action_en="stands motionless by the rain-streaked window",
        execute_action_en="slight exhale and eye blink",
        settle_action_en="holds stillness",
        intentional_still=True,
    )
    out = compile_intent_driven_prompt(
        scene_context_en="dim apartment window overlooking wet street",
        lighting_en="cool blue window twilight",
        camera=cam,
        performance=perf,
    )
    assert "centered symmetrical framing" in out["positive_prompt"]
    assert "Quiet intentional stillness" in out["positive_prompt"]
    assert "never frozen still photo" not in out["positive_prompt"]


def test_v15_continuity_engine_blocks_naive_tail_carry_on_reverse_cut(tmp_path: Path) -> None:
    p_front = tmp_path / "front.png"
    p_rev = tmp_path / "reverse.png"
    p_tail = tmp_path / "s01_tail.png"
    p_c2 = tmp_path / "char2.png"
    for p in (p_front, p_rev, p_tail, p_c2):
        p.write_bytes(b"img")

    scene = SceneState(
        scene_id="SC_01",
        location_name="Lakeside Pier",
        empty_master_plate=str(p_front),
        angle_plates={"front": str(p_front), "reverse": str(p_rev)},
        light_direction_and_temp="cool dusk 6000K + warm pier lamps 3200K",
    )
    prev = ShotState(
        shot_id="S01",
        scene_id="SC_01",
        framing="medium",
        camera_angle_key="front",
        character_ids=["CHAR_01"],
        wardrobe_by_char={"CHAR_01": "dark jacket"},
        end_frame_path=str(p_tail),
        action_end_state="CHAR_01 finishes speaking looking screen right",
    )
    cond = plan_next_shot_conditioning(
        scene=scene,
        prev_shot=prev,
        next_shot_id="S02",
        next_framing="medium",
        next_angle_key="reverse",
        next_character_ids=["CHAR_02"],
        character_portraits={"CHAR_02": str(p_c2)},
        is_reverse_cut=True,
    )
    assert cond["rejected_naive_prev_tail_carry"] is True
    assert cond["use_first_frame"] is False
    assert str(p_tail) not in cond["ref_paths"]
    assert str(p_rev) in cond["ref_paths"]
    assert str(p_c2) in cond["ref_paths"]


def test_v15_model_router_and_sound_events_and_api(tmp_path: Path) -> None:
    assert sum(WEIGHTS_100.values()) == 100.0
    vfx_route = route_model_for_shot("vfx_shot")
    assert vfx_route["execution_profile"]["vfx_compositing"] is True
    assert vfx_route["remote_used"] is False

    m = build_sound_event_timeline_and_mix(
        out_dir=tmp_path / "sound_ev",
        total_duration_s=5.0,
        scene_type="natural_landscape",
        music_mood="hope",
        music_seed=1509,
        characters=[],
        events=[
            SoundEvent("E1", "foley", 0.3, 1.8, "birds", recipe="birds", distance="far"),
            SoundEvent("E2", "silence_beat", 2.5, 0.8, "pause before horizon reveal"),
        ],
    )
    assert m["audio_metrics"]["non_silent"] is True

    client = TestClient(app)
    r_models = client.get("/api/v15/models?shot_category=two_person_dialogue")
    assert r_models.status_code == 200
    assert r_models.json()["route"]["selected_model"] == "tela_ref2va_int4"

    r_skills = client.get("/api/v15/skills")
    assert r_skills.status_code == 200
    assert r_skills.json()["count"] == 13
