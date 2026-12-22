"""V11.3 自然风景提示词编译器与 ComfyUI ControlNet / 参考条件控制测试套件。"""

from __future__ import annotations

import pytest

from storyvision.core.director.landscape_prompt import (
    FIVE_LANDSCAPE_PRESETS,
    LANDSCAPE_NEGATIVE_PROMPT,
    compile_landscape_prompts,
    get_landscape_preset,
)
from storyvision.core.workflow.comfy_runner import (
    _style_negative_prompt,
    build_keyframe_workflow,
)


@pytest.mark.parametrize("scene_key", list(FIVE_LANDSCAPE_PRESETS.keys()))
def test_five_landscape_presets_compile_completely(scene_key: str):
    spec = get_landscape_preset(scene_key)
    compiled = compile_landscape_prompts(spec)
    assert compiled["scene_type"] == scene_key
    assert "Foreground:" in compiled["keyframe_prompt"]
    assert "Midground:" in compiled["keyframe_prompt"]
    assert "Background:" in compiled["keyframe_prompt"]
    assert "Lighting:" in compiled["keyframe_prompt"]
    assert "Atmosphere:" in compiled["keyframe_prompt"]
    assert len(compiled["motion_prompt"]) > 40
    # 严禁空洞营销词
    for banned in ("8K", "masterpiece", "best quality"):
        assert banned.lower() not in compiled["keyframe_prompt"].lower()


def test_landscape_negative_prompt_forbids_people_hdr_and_cgi():
    neg = LANDSCAPE_NEGATIVE_PROMPT.lower()
    for term in ("people", "face", "artificial hdr", "oversaturated", "3d render", "plastic foliage"):
        assert term in neg


def test_landscape_consistency_anchors_injected():
    spec = get_landscape_preset("alpine_cloud_sea")
    compiled = compile_landscape_prompts(spec, consistency_anchors=["same granite peak", "dawn cool-gold"])
    assert "same granite peak, dawn cool-gold" in compiled["keyframe_prompt"]


def test_unknown_landscape_preset_raises():
    with pytest.raises(ValueError):
        get_landscape_preset("nonexistent_desert")


def test_comfy_controlnet_graph_wires_canny_and_apply_advanced():
    wf = build_keyframe_workflow(
        "alpine ridge",
        width=1280,
        height=704,
        ckpt="sd_xl_base_1.0.safetensors",
        vae="sdxl_vae_fp16_fix.safetensors",
        reference_image_name="ref.png",
        controlnet_name="controlnet-canny-sdxl-1.0-small.safetensors",
        control_strength=0.55,
    )
    assert wf["11"]["class_type"] == "LoadImage"
    assert wf["13"]["class_type"] == "ControlNetLoader"
    assert wf["13"]["inputs"]["control_net_name"] == "controlnet-canny-sdxl-1.0-small.safetensors"
    assert wf["14"]["class_type"] == "Canny"
    assert wf["15"]["class_type"] == "ControlNetApplyAdvanced"
    assert wf["15"]["inputs"]["strength"] == 0.55
    assert wf["6"]["inputs"]["positive"] == ["15", 0]
    assert wf["6"]["inputs"]["negative"] == ["15", 1]
    assert wf["5"]["class_type"] == "EmptyLatentImage"


def test_comfy_img2img_denoise_clamping():
    wf_hi = build_keyframe_workflow("test", reference_image_name="r.png", denoise=0.99)
    wf_lo = build_keyframe_workflow("test", reference_image_name="r.png", denoise=0.10)
    assert wf_hi["5"]["class_type"] == "VAEEncode"
    assert 0.55 <= wf_hi["6"]["inputs"]["denoise"] <= 0.82
    assert 0.55 <= wf_lo["6"]["inputs"]["denoise"] <= 0.82


@pytest.mark.parametrize(
    "style,must_have,must_not_have",
    [
        ("urban_live", "plastic skin", "photorealistic"),
        ("art_film", "commercial advertisement", "photorealistic"),
        ("anime_2d", "photorealistic", "anime"),
        ("landscape", "artificial hdr", "photorealistic"),
    ],
)
def test_style_negative_prompt_isolation(style: str, must_have: str, must_not_have: str):
    neg = _style_negative_prompt("test scene", style=style).lower()
    assert must_have in neg
    assert must_not_have not in neg
