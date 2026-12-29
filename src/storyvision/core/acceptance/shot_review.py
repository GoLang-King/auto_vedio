"""Evidence-bound editorial review. A playable take is not an approved take."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DIMENSIONS = frozenset(("look", "story", "identity", "performance", "intent", "camera", "sound"))
ENVIRONMENT_CHECKS = frozenset((
    "geometry", "materials_and_lived_in_detail", "depth_of_field", "lighting_and_contact",
    "occlusion_and_integration", "camera_and_perspective", "scene_continuity",
))
DEFECTS = frozenset((
    "identity_drift", "invalid_anatomy", "invalid_motion", "action_incomplete",
    "asset_disappears", "space_discontinuity", "intent_mismatch", "static_or_loop",
    "dialogue_mismatch", "editorial_error",
))


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    outcome: Literal["pass", "fail", "unknown", "not_applicable"]
    at_s: float = Field(ge=0)
    evidence: str = Field(min_length=8, max_length=1600)


class ShotReview(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    reviewer_id: str = Field(min_length=3, max_length=100)
    basis: Literal["observed_playback", "sampled_frames", "automated_observations"]
    take_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    request_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    in_s: float = Field(ge=0)
    out_s: float = Field(gt=0)
    dimensions: dict[str, Observation]
    environment: dict[str, Observation] | None = None
    blocking_defects: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.out_s <= self.in_s or self.dimensions.keys() != DIMENSIONS:
            raise ValueError("审片须提交有效的镜头时间范围与全部七项观察")
        defects = set(self.blocking_defects)
        if defects - DEFECTS or len(defects) != len(self.blocking_defects):
            raise ValueError("一票否决项不受支持或重复")
        if self.environment is not None:
            if self.environment.keys() != ENVIRONMENT_CHECKS:
                raise ValueError("环境审片须提交全部七项观察")
            if any(o.outcome == "not_applicable" for o in self.environment.values()):
                raise ValueError("环境条件未核实不能标记为不适用")
        for name, result in (self.dimensions | (self.environment or {})).items():
            if not self.in_s <= result.at_s <= self.out_s:
                raise ValueError("观察时间必须在审片范围内")
            if name not in {"identity", "sound"} and result.outcome == "not_applicable":
                raise ValueError("仅身份（无角色）与声音（无镜头声画任务）允许明确不适用")
        return self

    @property
    def status(self) -> Literal["rejected", "pending", "approved"]:
        observed = (self.dimensions | (self.environment or {})).values()
        if self.blocking_defects or any(v.outcome == "fail" for v in observed):
            return "rejected"
        if self.basis != "observed_playback" or any(v.outcome == "unknown" for v in observed):
            return "pending"
        return "approved"
