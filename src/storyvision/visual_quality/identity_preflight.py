"""Conservative identity evidence for locked, single-performer shots.

This is a preflight and identity check, not a film-quality approval or an
identity adapter. A caller supplies the expected foreground region and the
canonical portrait; a rejected render is never promoted to be its own basis.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from storyvision.visual_quality.identity_sface import SFaceIdentityEvaluator, SFACE_SAME_PERSON_THRESHOLD

Verdict = Literal["PASS", "FAIL", "REVIEW"]
Region = tuple[float, float, float, float]


@dataclass(frozen=True)
class IdentityPolicy:
    """The intended performer region is authored, not chosen by best cosine."""

    region: Region
    min_width_px: int = 48
    min_samples: int = 8

    def __post_init__(self):
        x1, y1, x2, y2 = self.region
        if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1 and self.min_width_px >= 1 and self.min_samples >= 1):
            raise ValueError("Invalid foreground identity policy")


def _digest(path: Path) -> str:
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def _target(evaluator, image, policy: IdentityPolicy):
    h, w = image.shape[:2]
    x1, y1, x2, y2 = policy.region
    detected = evaluator.extract_faces(image)
    inside = []
    for f in detected:
        x, y, width, height = f.bbox
        cx, cy = (x + width / 2) / w, (y + height / 2) / h
        if x1 <= cx <= x2 and y1 <= cy <= y2:
            inside.append(f)
    considered = [f for f in inside if f.bbox[2] >= policy.min_width_px]
    details = {"detections": len(detected), "in_region": len(inside),
               "foreground_qualifying": len(considered), "foreground_boxes": [f.bbox for f in inside]}
    if len(considered) != 1:
        reason = "ambiguous_target" if len(considered) > 1 else ("face_too_small" if inside else "target_unseen")
        return None, {**details, "reason": reason}
    return considered[0], {**details, "reason": "observed"}


def _canonical(evaluator, canonical: Path):
    image = cv2.imread(str(canonical))
    faces = evaluator.extract_faces(image) if image is not None else []
    if len(faces) != 1:
        return None
    return faces[0]


def audit_opening(canonical: Path, opening: Path, policy: IdentityPolicy, *, evaluator=None) -> dict:
    """Verify the opening without using it as the expected identity."""
    evaluator = evaluator or SFaceIdentityEvaluator()
    ref = _canonical(evaluator, canonical)
    image = cv2.imread(str(opening))
    if ref is None or image is None:
        return {"status": "REVIEW", "reason": "anchor_or_opening_unreadable", "threshold": SFACE_SAME_PERSON_THRESHOLD}
    face, evidence = _target(evaluator, image, policy)
    value = evaluator.cosine_similarity(ref.embedding, face.embedding) if face else None
    status: Verdict = "REVIEW" if value is None else "PASS" if value >= SFACE_SAME_PERSON_THRESHOLD else "FAIL"
    return {"status": status, "reason": evidence["reason"] if value is None else "observed_cosine",
            "score": value, "threshold": SFACE_SAME_PERSON_THRESHOLD, "canonical_face_width_px": ref.bbox[2],
            "canonical_sha256": _digest(canonical), "opening_sha256": _digest(opening),
            "region": policy.region, **{k:v for k,v in evidence.items() if k != "reason"}}


def assess_samples(samples: list[dict], policy: IdentityPolicy) -> dict:
    """Insufficient/ambiguous observations are REVIEW even if high scores exist."""
    values = [s["score"] for s in samples if s.get("score") is not None]
    n, k = len(samples), len(values)
    failures = sum(value < SFACE_SAME_PERSON_THRESHOLD for value in values)
    enough = n >= policy.min_samples and bool(k) and n - k <= n // 4
    # Ambiguity is never an identity PASS, even if short; no target was tracked.
    ambiguous = any(s.get("reason") == "ambiguous_target" for s in samples)
    if not enough or ambiguous:
        status: Verdict = "REVIEW"
    elif failures > k // 4 or float(np.median(values)) < SFACE_SAME_PERSON_THRESHOLD:
        status = "FAIL"
    else:
        status = "PASS"
    return {"status": status, "threshold": SFACE_SAME_PERSON_THRESHOLD, "sampled": n, "comparable": k,
            "unknown": n-k, "below_threshold": failures, "median": float(np.median(values)) if k else None,
            "minimum": min(values) if k else None}


def audit_video(canonical: Path, video: Path, policy: IdentityPolicy, *, sample_count=27, evaluator=None) -> dict:
    """Observe a deterministic spread of frames including both boundaries."""
    if not 2 <= sample_count <= 120:
        raise ValueError("sample_count outside 2..120")
    evaluator = evaluator or SFaceIdentityEvaluator()
    ref = _canonical(evaluator, canonical)
    report = {"canonical_sha256": _digest(canonical), "video_sha256": _digest(video),
              "canonical_face_width_px": ref.bbox[2] if ref else None,
              "region": policy.region, "min_face_width_px": policy.min_width_px,
              "scope": "locked single-subject foreground; not suitable for tracked side-profile/action as-is"}
    if ref is None:
        return {**report, "status": "REVIEW", "reason": "canonical_face_ambiguous_or_unreadable"}
    cap = cv2.VideoCapture(str(video))
    samples = []
    try:
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = float(cap.get(cv2.CAP_PROP_FPS))
        if frame_count <= 0 or fps <= 0:
            return {**report, "status": "REVIEW", "reason": "video_unreadable"}
        to_sample = sorted(set(np.linspace(0, frame_count-1, min(sample_count,frame_count)).round().astype(int).tolist()))
        todo = set(to_sample)
        for index in range(frame_count):
            ok, image = cap.read()
            if not ok:
                break
            if index not in todo:
                continue
            todo.remove(index)
            face, details = _target(evaluator, image, policy)
            score = evaluator.cosine_similarity(ref.embedding, face.embedding) if face else None
            samples.append({"frame":index,"seconds":round(index/fps,4),"score":score,**details})
        samples.extend({"frame":i,"seconds":round(i/fps,4),"score":None,"reason":"undecoded"} for i in sorted(todo))
    finally:
        cap.release()
    return {**report, **assess_samples(samples,policy), "samples":samples}
