"""StoryVision V14.0-E 环境真实感与场景资产生成独立测试集。"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from storyvision.environment.adapters import (
    EnvironmentDirectorAdapter,
    EnvironmentPromptAdapter,
    EnvironmentQualityGateAdapter,
    EnvironmentReferenceAdapter,
)
from storyvision.environment.art_direction import design_scene_environment, list_supported_scene_types
from storyvision.environment.dof_policy import DOF_POLICIES, resolve_dof_policy
from storyvision.environment.prompt_compiler import (
    BANNED_VAGUE_BUZZWORDS,
    compile_character_in_scene_prompt,
    compile_empty_scene_prompt,
    compile_ref2va_environment_video_prompt,
)
from storyvision.environment.quality_gate import DIMENSION_WEIGHTS, review_environment_image


def test_six_scene_types_structured_art_direction() -> None:
    supported = list_supported_scene_types()
    keys = {s["scene_type"] for s in supported}
    assert keys == {
        "chinese_commercial_street",
        "old_residential_compound",
        "ordinary_home_interior",
        "night_public_road",
        "after_rain_city_street",
        "natural_landscape",
    }
    for key in keys:
        spec = design_scene_environment(key)
        assert spec.spatial_structure.architecture_layout
        assert spec.spatial_structure.ground_geometry
        assert len(spec.materials) >= 3
        assert len(spec.lived_in_details) >= 2
        assert spec.lighting_physics.contact_shadow_rule
        assert len(spec.angles) == 4


def test_dof_policy_differentiates_framings_without_blanket_sharpening() -> None:
    assert len(DOF_POLICIES) == 8
    est = resolve_dof_policy("establishing")
    med = resolve_dof_policy("人物中景")
    ec = resolve_dof_policy("情绪特写")
    nat = resolve_dof_policy("自然风景")

    assert est.allow_shallow_bokeh is False
    assert med.allow_shallow_bokeh is False
    assert ec.allow_shallow_bokeh is True
    assert nat.allow_shallow_bokeh is False
    assert est.min_bg_to_fg_sharpness_ratio > med.min_bg_to_fg_sharpness_ratio > ec.min_bg_to_fg_sharpness_ratio


def test_prompt_compiler_avoids_buzzwords_and_isolates_portrait_bg() -> None:
    spec = design_scene_environment("after_rain_city_street")
    c_empty = compile_empty_scene_prompt(spec)
    assert c_empty.environment_token_share == 1.0
    for bad in BANNED_VAGUE_BUZZWORDS:
        assert bad not in c_empty.positive_prompt.lower()

    c_char = compile_character_in_scene_prompt(
        spec,
        character_description_en="30-year-old Chinese woman in camel trench coat",
        character_action_en="folds her umbrella outside the convenience store",
        framing_type="medium",
    )
    assert c_char.environment_token_share >= 0.65
    assert "f/5.6" in c_char.positive_prompt

    c_vid = compile_ref2va_environment_video_prompt(
        spec,
        character_description_en="30-year-old Chinese woman in camel trench coat",
        action_start_en="Stands on the wet sidewalk tiles",
        action_process_en="Walks two steps toward the convenience store awning",
        action_end_en="Pauses with clear puddle reflection beneath her shoes",
        framing_type="full_body",
        has_scene_ref=True,
        has_character_ref=True,
    )
    assert "<Picture 1>" in c_vid.positive_prompt
    assert "<Picture 2>" in c_vid.positive_prompt
    assert "COMPLETELY IGNORING any background from <Picture 2>" in c_vid.positive_prompt


def test_quality_gate_weights_sum_100_and_catches_blurred_bg_blob(tmp_path: Path) -> None:
    assert sum(DIMENSION_WEIGHTS.values()) == 100.0

    # 构造“中心清晰但四周大面积糊团色块”的人造反例，验证一票否决生效
    img = np.full((360, 640, 3), (40, 50, 90), dtype=np.uint8)
    # 中心画高对比纹理模拟清晰人脸/服装，外圈完全平滑模拟重度虚化色块
    rng = np.random.default_rng(42)
    img[95:270, 200:440] = rng.integers(30, 220, size=(175, 240, 3), dtype=np.uint8)
    bad_path = tmp_path / "blurred_bg_case.png"
    cv2.imwrite(str(bad_path), img)

    rep = review_environment_image(bad_path, framing_type="medium", scene_type="chinese_commercial_street")
    assert rep.passed is False
    veto_names = {v["veto"] for v in rep.veto_triggered}
    assert "unexpected_background_blur" in veto_names
    assert len(rep.defect_regions) > 0
    assert len(rep.rework_suggestions) > 0


def test_codex_integration_adapters_contract(tmp_path: Path) -> None:
    dir_ad = EnvironmentDirectorAdapter()
    pr_ad = EnvironmentPromptAdapter()
    ref_ad = EnvironmentReferenceAdapter()
    qg_ad = EnvironmentQualityGateAdapter()

    spec_dict = dir_ad.plan_scene("old_residential_compound")
    assert spec_dict["scene_type"] == "old_residential_compound"
    assert pr_ad.resolve_dof("establishing")["aperture_fstop"] == "f/8 - f/11"

    p_scene = tmp_path / "empty.png"
    p_char = tmp_path / "char.png"
    p_scene.write_bytes(b"fake_png")
    p_char.write_bytes(b"fake_png")
    bound = ref_ad.bind_ref2va_slots(empty_scene_plate=p_scene, character_portrait=p_char)
    assert len(bound["ref_paths"]) == 2
    assert bound["slots"][0]["role"] == "empty_scene_spatial_anchor"
    assert bound["slots"][1]["role"] == "character_identity_only_ignore_bg"
    assert bound["use_first_frame"] is False
    assert qg_ad.CONTRACT_VERSION == "1.0.0"


def test_v142_anti_passport_staging_and_zoom_drift_protection() -> None:
    spec = design_scene_environment("after_rain_city_street")
    c_vid = compile_ref2va_environment_video_prompt(
        spec,
        character_description_en="30-year-old woman in khaki trench coat",
        action_start_en="Stands off-center by storefront",
        action_process_en="Walks two steps forward along wet sidewalk",
        action_end_en="Turns smoothly toward the street",
        framing_type="full_body",
    )
    assert "off-center" in c_vid.positive_prompt
    assert "zero unintended zoom-in" in c_vid.positive_prompt
    assert "unintended zoom-in" in c_vid.negative_prompt
    assert "dead-center passport cutout" in c_vid.negative_prompt
