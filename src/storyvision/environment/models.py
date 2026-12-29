"""StoryVision V14.0-E 环境真实感与场景资产强类型数据模型。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class SpatialStructure:
    architecture_layout: str
    ground_geometry: str
    foreground: str
    midground: str
    background: str
    character_zone: str
    camera_position: str
    perspective_type: str = "natural one-point and two-point architectural perspective"
    spatial_scale_note: str = "real human-to-doorway and street width proportions"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MaterialSpec:
    surface: str
    material: str
    wear_and_imperfection: str
    reflectance: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LivedInDetail:
    category: str
    item: str
    placement: str
    narrative_purpose: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LightingPhysics:
    key_light: str
    practical_lights: list[str]
    color_temperature: str
    contact_shadow_rule: str
    reflections_and_occlusion: str
    weather_physics: str
    atmospheric_depth: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CameraAngleSpec:
    angle_id: str
    label_zh: str
    framing: str
    lens_mm: int
    camera_height_m: float
    view_direction: str
    description_en: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SceneEnvironmentSpec:
    scene_id: str
    scene_type: str
    title: str
    location_context: str
    time_of_day: str
    weather: str
    narrative_mood: str
    spatial_structure: SpatialStructure
    materials: list[MaterialSpec]
    lived_in_details: list[LivedInDetail]
    lighting_physics: LightingPhysics
    angles: list[CameraAngleSpec] = field(default_factory=list)
    forbidden_artifacts: list[str] = field(default_factory=lambda: [
        "heavy background bokeh blur hiding missing geometry",
        "abstract colored bokeh blobs instead of real buildings",
        "warped architectural verticals or melting window frames",
        "floating subject without ground contact shadows",
        "glossy plastic CG surfaces with zero surface wear",
    ])

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_id": self.scene_id,
            "scene_type": self.scene_type,
            "title": self.title,
            "location_context": self.location_context,
            "time_of_day": self.time_of_day,
            "weather": self.weather,
            "narrative_mood": self.narrative_mood,
            "spatial_structure": self.spatial_structure.to_dict(),
            "materials": [m.to_dict() for m in self.materials],
            "lived_in_details": [d.to_dict() for d in self.lived_in_details],
            "lighting_physics": self.lighting_physics.to_dict(),
            "angles": [a.to_dict() for a in self.angles],
            "forbidden_artifacts": list(self.forbidden_artifacts),
        }


@dataclass
class SceneAssetBundle:
    scene_id: str
    scene_type: str
    spec_path: str
    master_empty_plate: str
    angle_plates: dict[str, str] = field(default_factory=dict)
    material_crops: list[str] = field(default_factory=list)
    prop_refs: list[str] = field(default_factory=list)
    layout_data: dict[str, Any] = field(default_factory=dict)
    lighting_data: dict[str, Any] = field(default_factory=dict)
    quality_review: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EnvironmentReviewReport:
    media_path: str
    media_type: str  # "image" | "video"
    framing_type: str
    passed: bool
    total_score_100: float
    dimension_scores: dict[str, float]
    veto_triggered: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    defect_regions: list[dict[str, Any]] = field(default_factory=list)
    rework_suggestions: list[str] = field(default_factory=list)
    evaluation_disclaimer: str = (
        "Automated computer-vision diagnostics calibrated against real samples; "
        "must be paired with human visual crop inspection before final sign-off."
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
