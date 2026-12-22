"""Fail-closed, per-shot routing for optional lip-sync providers."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Literal

VisualCheck = Literal["identity", "teeth", "deformation", "flicker", "pauses", "naturalness", "speaker_isolation"]
REQUIRED: frozenset[VisualCheck] = frozenset(
    {"identity", "teeth", "deformation", "flicker", "pauses", "naturalness", "speaker_isolation"}
)


@dataclass(frozen=True)
class Evidence:
    visually_passed: frozenset[VisualCheck]
    timing_reviewed: bool
    speaker_ids: frozenset[str]

    def passes(self, active: frozenset[str]) -> bool:
        return self.timing_reviewed and REQUIRED <= self.visually_passed and self.speaker_ids == active


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str


def decide(*, dialogue_speakers: list[str], visible_roles: list[str],
           source_has_synced_dialogue: bool = False, animation: bool = False,
           provider_enabled: bool = False, native: Evidence | None = None,
           repair: Evidence | None = None, repair_worse: bool = False,
           isolated_tracks: bool = False) -> Decision:
    if source_has_synced_dialogue:
        return Decision("preserve", "existing_synced_source")
    if not dialogue_speakers:
        return Decision("skip", "no_visible_dialogue")
    active = frozenset(dialogue_speakers) & frozenset(visible_roles)
    if not active:
        return Decision("skip", "offscreen_dialogue")
    if native is not None and native.passes(active):
        return Decision("preserve", "verified_native")
    if animation:
        return Decision("preserve", "requires_validated_animation_provider")
    if not provider_enabled:
        return Decision("preserve", "repair_provider_not_enabled")
    if (len(set(visible_roles)) > 1 or len(active) > 1) and not isolated_tracks:
        return Decision("preserve", "speaker_tracks_not_isolated")
    if repair_worse:
        return Decision("rollback", "repair_degraded")
    if repair is not None:
        return Decision("use_repair", "verified_no_regression") if repair.passes(active) else Decision(
            "rollback", "repair_not_verified")
    return Decision("try_repair", "native_unverified_or_failed")
