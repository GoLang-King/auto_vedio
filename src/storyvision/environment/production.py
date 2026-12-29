"""Project-scoped Scene Bible conditions; no automatic adoption or optical claims."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from storyvision.environment.art_direction import design_scene_environment
from storyvision.environment.prompt_compiler import compile_empty_scene_prompt
from storyvision.environment.dof_policy import resolve_dof_policy

SceneType = Literal["chinese_commercial_street", "old_residential_compound", "ordinary_home_interior",
                    "night_public_road", "after_rain_city_street", "natural_landscape"]
ImageId = str
ID = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"


class SceneBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    scene_type: SceneType
    plate_id: ImageId = Field(pattern=ID)
    continuity_anchor: str = Field(min_length=12, max_length=1600)
    portrait_ids: dict[str, ImageId] = Field(default_factory=dict, max_length=6)
    prop_ids: dict[str, ImageId] = Field(default_factory=dict, max_length=5)


def scene_spec(scene_type: SceneType, scene_id: str) -> dict:
    return design_scene_environment(scene_type, scene_id=scene_id).to_dict()


def scene_plate_prompt(scene_type: SceneType, scene_id: str, site_description: str) -> tuple[str, str]:
    compiled = compile_empty_scene_prompt(design_scene_environment(scene_type, scene_id=scene_id))
    return f"{compiled.positive_prompt}\nDirector location specifics (empty of principal cast): {site_description}", compiled.negative_prompt


def scene_prompt_context(scene: dict, shot: dict, slots: list[dict]) -> dict:
    spec = scene["environment"]
    space, lights = spec["spatial_structure"], spec["lighting_physics"]
    dof = resolve_dof_policy(shot.get("shot_size") or "medium")
    role_text = "; ".join(
        f"<Picture {i}> is {item['role']} {item['target_id']}"
        for i, item in enumerate(slots, 1)
    )
    # Preserve directed motion, action and dialogue in the primary prompt. These
    # are textual conditioning facts, not independently controlled camera data.
    text = (
        f"Reference assignment: {role_text}. Preserve the scene layout from <Picture 1>. "
        "Use character references for identity and wardrobe, not their backgrounds. "
        f"Shared continuity: {scene['continuity_anchor']}. "
        f"Environment layout: {space['architecture_layout']}; ground: {space['ground_geometry']}. "
        f"Depth: foreground {space['foreground']}; midground {space['midground']}; background {space['background']}. "
        f"Weather: {spec['weather']}. Lighting: {lights['key_light']}; contact: {lights['contact_shadow_rule']}. "
        f"Optics intent: {dof.positive_optics_clause}. Maintain geometry during the requested camera motion."
    )
    return {"scene_id": spec["scene_id"], "text": text, "negative": dof.negative_blur_clause,
            "optics": dof.to_dict(), "reference_ids": [i["id"] for i in slots]}


def evidence_path(root: Path, filename: str) -> Path:
    path = (root / filename).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("场景参考文件不在当前项目内或不存在")
    return path
