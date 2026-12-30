"""StoryVision V16 领域层（Domain Layer）。

保存版本化核心领域实体：
Series、Episode、Asset、Shot、DialogueTake、UnifiedClockTimeline、Approval、Run。
支持乐观并发版本校验（`VersionConflictError`）、细粒度确认失效与样本级有理数帧率统一时钟。
"""

from __future__ import annotations

import hashlib
import json
import time
from fractions import Fraction
from typing import Any, Literal

from pydantic import BaseModel, Field


class VersionConflictError(RuntimeError):
    """客户端持有的实体版本过期，发生并发写入冲突（HTTP 409）。"""

    def __init__(self, entity: str, entity_id: str, expected: int, actual: int):
        super().__init__(f"{entity}({entity_id}) 版本冲突：请求基于 v{expected}，当前最新为 v{actual}，请刷新后重试")
        self.entity = entity
        self.entity_id = entity_id
        self.expected = expected
        self.actual = actual


def canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def file_sha256(path_str: str) -> str:
    from pathlib import Path

    p = Path(path_str)
    if not p.is_file():
        return ""
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class VoiceCandidateSpec(BaseModel):
    candidate_id: str
    label_zh: str
    engine: Literal["qwen3_tts_06b", "chattts_verbatim", "edge_tts"]
    speaker_key: str
    license_spdx: str
    publish_scope: Literal["commercial_publishable", "research_audition_only"]
    pitch_register: str = "medium"
    cadence_note: str = ""
    sample_audio_url: str = ""


class CharacterRigSpec(BaseModel):
    character_id: str
    name: str
    species_or_type: Literal["2d_puppet", "humanoid_cgi", "animal_snout_cgi"]
    head_body_ratio: str = "1:2.4"
    default_costume: str = "casual_blue_hoodie"
    available_costumes: list[str] = Field(default_factory=list)
    available_expressions: list[str] = Field(
        default_factory=lambda: ["calm", "angry", "sarcastic", "guilty", "aggrieved", "surprised", "impatient", "excited"]
    )
    available_visemes: list[str] = Field(
        default_factory=lambda: [
            "rest",
            "bilabial_closed",
            "labiodental_f",
            "alveolar_narrow",
            "open_a",
            "spread_i",
            "round_u",
            "pucker_v",
            "mid_e",
        ]
    )
    physical_height_m: float = 1.72
    standing_pivot: str = "floor"
    visual_anchor_prompt: str = ""
    locked_voice_id: str = ""
    voice_candidates: list[VoiceCandidateSpec] = Field(default_factory=list)
    reference_image_paths: list[str] = Field(default_factory=list)


class PreferenceFeedbackRecord(BaseModel):
    feedback_id: str
    action: Literal["adopt_episode", "adopt_series", "reject_with_reason"]
    target_kind: Literal["character", "costume", "scene", "voice", "style", "camera", "subtitle"]
    target_value: str
    reason: str = ""
    source_episode_id: str
    scope: Literal["episode_only", "series_future"]
    active: bool = True
    created_at: float = Field(default_factory=time.time)


class SeriesTemplate(BaseModel):
    series_id: str
    version: int = 1
    title_zh: str
    route_kind: Literal["xiaren_2d", "cgi_comedy", "custom_template"]
    render_backend: str = "xiaren_2d_v16"
    description_zh: str = ""
    characters: list[CharacterRigSpec] = Field(default_factory=list)
    spatial_map: dict[str, Any] = Field(default_factory=dict)
    default_scene_key: str = "convenience_store_rain"
    scene_presets: dict[str, dict[str, Any]] = Field(default_factory=dict)
    prop_catalog: dict[str, dict[str, Any]] = Field(default_factory=dict)
    camera_grammar: dict[str, Any] = Field(default_factory=dict)
    subtitle_rules: dict[str, Any] = Field(
        default_factory=lambda: {
            "style_mode": "golden",
            "text_color": "#FFE05C",
            "outline_color": "#0E0E12",
            "pill_bg": "#D92B2B",
            "safe_bottom_pct": 0.16,
            "max_chars_per_line": 15,
        }
    )
    acceptance_criteria: dict[str, Any] = Field(
        default_factory=lambda: {
            "fps": 24,
            "aspect": "9:16",
            "target_median_lip_err_frames": 2,
            "target_p95_lip_err_frames": 4,
            "require_four_card_approval": True,
        }
    )
    locked_fields: list[str] = Field(default_factory=list)
    preferences: list[PreferenceFeedbackRecord] = Field(default_factory=list)
    updated_at: float = Field(default_factory=time.time)

    def content_hash(self) -> str:
        d = self.model_dump(exclude={"updated_at"})
        return canonical_sha256(d)


class ApprovalCardState(BaseModel):
    card_key: Literal["makeup", "modeling", "style", "voice"]
    title_zh: str
    status: Literal["pending", "approved", "rejected", "invalidated"] = "pending"
    asset_version: int = 1
    asset_sha256: str = ""
    preview_urls: list[str] = Field(default_factory=list)
    audio_preview_url: str = ""
    summary_zh: str = ""
    options: list[dict[str, Any]] = Field(default_factory=list)
    selected_option_id: str = ""
    locked: bool = False
    approver_id: str = ""
    is_test_approval: bool = False
    rejection_reason: str = ""
    decided_at: float | None = None


class VisemeKeyframe(BaseModel):
    start_sample: int
    end_sample: int
    start_frame: int
    end_frame: int
    start_s: float
    end_s: float
    viseme: Literal[
        "rest",
        "bilabial_closed",
        "labiodental_f",
        "alveolar_narrow",
        "open_a",
        "spread_i",
        "round_u",
        "pucker_v",
        "mid_e",
    ]
    phoneme: str = ""
    char: str = ""
    openness: float = 0.0
    confidence: float = 1.0


class DialogueTake(BaseModel):
    line_id: str
    shot_id: str
    speaker_id: str
    speaker_name: str
    visible_actors: list[str] = Field(default_factory=list)
    is_narration: bool = False
    emotion: str = "calm"
    verbatim_script: str
    performance_script: str = ""
    subtitle_script: str = ""
    allow_improvisation: bool = False
    voice_engine: str = "qwen3_tts_06b"
    voice_speaker: str = "Dylan"
    publish_scope: str = "commercial_publishable"
    dry_wav_path: str = ""
    dry_wav_sha256: str = ""
    sample_rate: int = 48000
    duration_samples: int = 0
    duration_s: float = 0.0
    timeline_start_sample: int = 0
    timeline_end_sample: int = 0
    alignment_method: str = "funasr_fa_zh"
    alignment_precision_ms: int = 20
    char_timestamps_ms: list[dict[str, Any]] = Field(default_factory=list)
    visemes: list[VisemeKeyframe] = Field(default_factory=list)


class UnifiedClockTimeline(BaseModel):
    """以音频采样点（48000 Hz）与有理数帧率（24/1 fps）为单一事实源的时间线。"""

    sample_rate: int = 48000
    fps_num: int = 24
    fps_den: int = 1
    total_samples: int = 0
    total_frames: int = 0
    total_duration_s: float = 0.0
    utterances: list[DialogueTake] = Field(default_factory=list)
    shot_ranges: list[dict[str, Any]] = Field(default_factory=list)
    remap_history: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def fps_fraction(self) -> Fraction:
        return Fraction(self.fps_num, self.fps_den)

    def sample_to_frame(self, sample_idx: int) -> int:
        fps = self.fps_fraction
        return int((Fraction(sample_idx, self.sample_rate) * fps))

    def frame_to_sample(self, frame_idx: int) -> int:
        fps = self.fps_fraction
        return int((Fraction(frame_idx, 1) / fps) * self.sample_rate)

    def remap_on_offset_or_trim(self, line_id: str, new_start_sample: int, reason: str) -> None:
        for u in self.utterances:
            if u.line_id == line_id:
                delta_samples = new_start_sample - u.timeline_start_sample
                u.timeline_start_sample = new_start_sample
                u.timeline_end_sample = new_start_sample + u.duration_samples
                for vk in u.visemes:
                    vk.start_sample = max(0, vk.start_sample + delta_samples)
                    vk.end_sample = max(vk.start_sample, vk.end_sample + delta_samples)
                    vk.start_frame = self.sample_to_frame(vk.start_sample)
                    vk.end_frame = self.sample_to_frame(vk.end_sample)
                    vk.start_s = round(vk.start_sample / self.sample_rate, 4)
                    vk.end_s = round(vk.end_sample / self.sample_rate, 4)
                self.remap_history.append({
                    "at": time.time(),
                    "line_id": line_id,
                    "delta_samples": delta_samples,
                    "reason": reason,
                })
                break


class ShotCausalSpec(BaseModel):
    shot_id: str
    version: int = 1
    duration_s: float = 3.5
    shot_type: str = "establishing_two_shot"
    source_sentence: str = ""
    prev_action: str = ""
    viewer_must_see_now: str = ""
    next_new_info: str = ""
    cut_reason: str = ""
    speaker_id: str = "NONE"
    speaker_name: str = ""
    visible_characters: list[str] = Field(default_factory=list)
    actor_positions: dict[str, str] = Field(default_factory=dict)
    eyelines: dict[str, str] = Field(default_factory=dict)
    axis_180: str = "A_left_facing_right | B_right_facing_left"
    axis_cross_basis: str = ""
    prop_states: dict[str, dict[str, Any]] = Field(default_factory=dict)
    dialogue: str = ""
    emotion_from: str = "calm"
    emotion_to: str = "calm"
    action_anticipation: str = ""
    action_burst: str = ""
    action_hold_rebound: str = ""
    edit_transition: Literal["hard_cut", "j_cut", "l_cut", "neutral_bridge"] = "hard_cut"
    sfx_cue: str = ""
    visual_prompt: str = ""
    negative_prompt: str = ""
    seed: int = 16001
    trace: dict[str, Any] = Field(default_factory=dict)


class EpisodeProject(BaseModel):
    episode_id: str
    series_id: str = "xiaren_2d_series"
    pinned_series_version: int = 1
    episode_number: int = 1
    parent_episode_id: str = ""
    optimistic_version: int = 1
    workbench: str = "novel"
    title: str = ""
    story_text: str = ""
    immutable_source_lines: list[str] = Field(default_factory=list)
    creative_latitude_notes: str = ""
    scene_key: str = "bbq_night"
    style_route: str = "xiaren_2d"
    aspect: str = "9:16"
    target_duration_s: float = 26.0
    character_costume_overrides: dict[str, str] = Field(default_factory=dict)
    character_voice_overrides: dict[str, str] = Field(default_factory=dict)
    subtitle_style_overrides: dict[str, Any] = Field(default_factory=dict)
    approvals: dict[str, ApprovalCardState] = Field(default_factory=dict)
    shots: list[ShotCausalSpec] = Field(default_factory=list)
    clock: UnifiedClockTimeline = Field(default_factory=UnifiedClockTimeline)
    bound_extracted_assets: dict[str, str] = Field(default_factory=dict)
    master_video_path: str = ""
    master_video_sha256: str = ""
    telemetry: dict[str, Any] = Field(
        default_factory=lambda: {
            "manual_clicks": 0,
            "tts_requests": 0,
            "align_requests": 0,
            "shot_render_requests": 0,
            "mix_requests": 0,
            "composite_requests": 0,
            "cache_hits": 0,
            "rework_count": 0,
            "elapsed_total_s": 0.0,
        }
    )
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
