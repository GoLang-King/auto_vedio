"""Build explicit first-frame-conditioned H3 prompts; keep one physical event per shot."""
from __future__ import annotations

from storyvision.core.director.bible import MotionSpec, Shot, StoryBible

_CAMERA = {
    "固定": "locked tripod, no pan, no zoom, no reframing",
    "推": "a short, smooth forward dolly, no digital zoom",
    "拉": "a short, smooth backward dolly",
    "摇": "one slow horizontal pan with a level horizon",
    "移": "a subtle sideways camera track",
    "跟": "track the subject at a consistent distance",
}


def compile_motion(shot: Shot, bible: StoryBible, *, seconds: float, tail: bool = False,
                   override: bool = False) -> str:
    motion = shot.motion
    description = shot.video_prompt.strip() or shot.action.strip()
    # A deliberate human rework overrides the previously generated motion spec.
    if override and description:
        return (description + "\nHonor the supplied starting frame"
                + (" and land on the supplied ending frame." if tail else ".")
                + "\nPreserve identities, prop geometry and layout. One continuous shot, no new objects.")
    camera = _CAMERA.get(shot.camera_movement, shot.camera_movement or _CAMERA["固定"])
    parts = [
        f"Single continuous {seconds:.1f}-second shot, {shot.shot_size}, {shot.camera_angle}. "
        "Establish the exact layout and subject from the input image. Keep the horizon and landmarks consistent.",
        f"Beginning: {motion.initial if motion and motion.initial else 'match the supplied first frame.'}",
        f"Main physical action: {motion.event if motion and motion.event else description or 'hold the original composition.'}",
        f"Result: {motion.result if motion and motion.result else 'allow the action to settle, with identities and object shapes preserved.'}",
        f"Camera: {motion.camera if motion and motion.camera else camera}. Animate the subject independently of the camera.",
        f"Atmosphere and small physical motion: {motion.atmosphere if motion and motion.atmosphere else (shot.lighting or 'preserve the mood and light of the reference')}.",
    ]
    if shot.continuity:
        parts.append(f"Continuity: {shot.continuity}")
    if tail:
        parts.append("End on the provided end frame. Use one plausible continuous motion between the two states.")
    parts.append(f"Consistent visual treatment: {bible.look.prompt() if bible.look else bible.style or 'natural texture, no artificial gloss'}."
                 " Keep key light direction, color temperature, facial identity, and prop geometry locked without flicker."
                 " One single clear physical action, no scene jumps, no cuts, no new props, no text.")
    return "\n".join(parts)


def reviewed_action(spec: MotionSpec | None, fallback: str) -> str:
    """Compile an observable completion, not a montage of abstract intentions."""
    if not spec or not all(x.strip() for x in (spec.initial, spec.event, spec.result)):
        return fallback
    lines = [f"Start in this visible state: {spec.initial.strip()}",
             f"Perform one continuous physical action: {spec.event.strip()}",
             f"By the end, clearly show this completed state and settle: {spec.result.strip()}"]
    if spec.camera.strip():
        lines.append(f"Camera: {spec.camera.strip()}")
    if spec.atmosphere.strip():
        lines.append(f"Secondary movement only: {spec.atmosphere.strip()}")
    lines.append("Keep people and props recognizable throughout. Do not cut or introduce objects.")
    return "\n".join(lines)
