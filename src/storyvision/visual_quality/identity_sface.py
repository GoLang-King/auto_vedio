"""StoryVision V12.1 — 真实人脸身份特征（OpenCV YuNet + SFace 128D ONNX）与动画角色视觉一致性引擎。

严格遵循 V12.1 第三、八节要求：
- 真人影片绝不仅凭颜色直方图或 ORB 宣称人物身份一致，而是使用 OpenCV Zoo 官方 Apache-2.0
  模型（YuNet 人脸检测 + SFace 128 维人脸特征向量余弦相似度，CPU 推理 0 显存占用）
  评估跨镜头同一人物的身份漂移（官方推荐同一人余弦阈值 >= 0.363）。
- 二维手绘动画使用针对动画角色设计的视觉特征与主配色/发色/线条密度一致性评估，
  以及异常黑白/画风跳变检测。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

MODEL_DIR = Path.home() / ".cache" / "storyvision" / "face_models"
YUNET_PATH = MODEL_DIR / "face_detection_yunet_2023mar.onnx"
SFACE_PATH = MODEL_DIR / "face_recognition_sface_2021dec.onnx"

# OpenCV SFace 官方推荐同一身份余弦相似度阈值
SFACE_SAME_PERSON_THRESHOLD = 0.363


def models_available() -> bool:
    return (
        hasattr(cv2, "FaceDetectorYN")
        and hasattr(cv2, "FaceRecognizerSF")
        and YUNET_PATH.is_file()
        and YUNET_PATH.stat().st_size > 100_000
        and SFACE_PATH.is_file()
        and SFACE_PATH.stat().st_size > 10_000_000
    )


@dataclass
class FaceEmbeddingResult:
    detected: bool
    face_count: int
    confidence: float
    bbox: list[float] | None
    embedding: np.ndarray | None


class SFaceIdentityEvaluator:
    """CPU 零显存占用的人脸检测 + 128D 特征提取器。"""

    def __init__(self, score_threshold: float = 0.55) -> None:
        if not models_available():
            raise RuntimeError(
                f"YuNet/SFace ONNX 模型缺失，请确认已下载到 {MODEL_DIR}"
            )
        self._score_threshold = score_threshold
        self._recognizer = cv2.FaceRecognizerSF.create(str(SFACE_PATH), "")

    def extract_faces(self, bgr: np.ndarray) -> list[FaceEmbeddingResult]:
        h, w = bgr.shape[:2]
        detector = cv2.FaceDetectorYN.create(
            str(YUNET_PATH), "", (w, h), self._score_threshold, 0.3, 5000
        )
        _, faces = detector.detect(bgr)
        if faces is None:
            return []
        results = []
        for face in sorted(faces, key=lambda face: face[2] * face[3] * face[-1], reverse=True):
            aligned = self._recognizer.alignCrop(bgr, face)
            results.append(FaceEmbeddingResult(
                detected=True,
                face_count=len(faces),
                confidence=round(float(face[-1]), 4),
                bbox=[round(float(value), 1) for value in face[:4]],
                embedding=self._recognizer.feature(aligned),
            ))
        return results

    def extract_primary_face(self, bgr: np.ndarray) -> FaceEmbeddingResult:
        faces = self.extract_faces(bgr)
        if not faces:
            return FaceEmbeddingResult(False, 0, 0.0, None, None)
        return faces[0]

    def cosine_similarity(self, feat_a: np.ndarray, feat_b: np.ndarray) -> float:
        return round(
            float(self._recognizer.match(feat_a, feat_b, cv2.FaceRecognizerSF_FR_COSINE)),
            4,
        )


def evaluate_video_character_identity(
    video_path: Path,
    reference_portrait: Path | None = None,
    *,
    sample_count: int = 16,
    threshold: float = SFACE_SAME_PERSON_THRESHOLD,
) -> dict[str, Any]:
    """对单镜或全片抽样帧运行 SFace 人脸身份一致性评估。"""
    if not models_available():
        return {
            "available": False,
            "method": "sface_unavailable",
            "reason": "ONNX models not present",
        }
    ev = SFaceIdentityEvaluator()
    ref_emb: np.ndarray | None = None
    if reference_portrait and reference_portrait.is_file():
        ref_img = cv2.imread(str(reference_portrait))
        if ref_img is not None:
            r = ev.extract_primary_face(ref_img)
            ref_emb = r.embedding

    if reference_portrait is not None and ref_emb is None:
        return {"available": True, "method": "opencv_yunet_sface_128d", "ref_detected": False,
                "passed": None, "reason": "reference_face_unavailable"}

    cap = cv2.VideoCapture(str(video_path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    step = max(1, total // max(1, sample_count))
    frame_feats: list[tuple[float, np.ndarray]] = []
    idx = 0
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        if idx % step == 0:
            res = ev.extract_primary_face(frame)
            if res.detected and res.embedding is not None:
                frame_feats.append((round(idx / max(1.0, fps), 2), res.embedding))
        idx += 1
    cap.release()

    if not frame_feats:
        return {
            "available": True,
            "method": "opencv_yunet_sface_128d",
            "faces_detected_samples": 0,
            "ref_detected": ref_emb is not None,
            "median_sim_to_ref": None,
            "min_sim_to_ref": None,
            "median_intra_video_sim": None,
            "drift_timestamps_s": [],
            "passed": None,
        }

    anchor = ref_emb if ref_emb is not None else frame_feats[0][1]
    sims_to_anchor: list[float] = []
    drift_ts: list[float] = []
    for ts, emb in frame_feats:
        sim = ev.cosine_similarity(anchor, emb)
        sims_to_anchor.append(sim)
        if sim < threshold:
            drift_ts.append(ts)

    intra_sims: list[float] = []
    for (_, e1), (_, e2) in zip(frame_feats, frame_feats[1:]):
        intra_sims.append(ev.cosine_similarity(e1, e2))

    med_ref = round(float(np.median(sims_to_anchor)), 4)
    min_ref = round(float(np.min(sims_to_anchor)), 4)
    med_intra = round(float(np.median(intra_sims)), 4) if intra_sims else med_ref
    return {
        "available": True,
        "method": "opencv_yunet_sface_128d",
        "threshold": threshold,
        "faces_detected_samples": len(frame_feats),
        "ref_detected": ref_emb is not None,
        "median_sim_to_ref": med_ref,
        "min_sim_to_ref": min_ref,
        "median_intra_video_sim": med_intra,
        "drift_timestamps_s": drift_ts,
        "passed": bool(med_ref >= threshold and len(drift_ts) <= max(1, len(frame_feats) // 4)),
    }


def assign_character_faces(similarities: np.ndarray) -> dict[int, int]:
    """Assign each visible face to at most one expected character."""
    from scipy.optimize import linear_sum_assignment

    if not similarities.size:
        return {}
    roles, faces = linear_sum_assignment(-similarities)
    return dict(zip(roles.tolist(), faces.tolist()))


def evaluate_video_character_identities(
    video_path: Path,
    reference_portraits: dict[str, Path],
    *,
    sample_count: int = 16,
    threshold: float = SFACE_SAME_PERSON_THRESHOLD,
    start_s: float = 0.,
    end_s: float | None = None,
) -> dict[str, Any]:
    """Evaluate all expected roles with one-to-one per-frame face assignment."""
    if not models_available():
        return {"available": False, "passed": None, "reason": "ONNX models not present"}
    if not reference_portraits:
        return {"available": True, "passed": None, "reason": "no_reference_portraits"}
    if start_s < 0 or (end_s is not None and end_s <= start_s):
        raise ValueError("身份检测时间窗口无效")
    evaluator = SFaceIdentityEvaluator()
    references = {}
    results = {}
    for role, path in reference_portraits.items():
        image = cv2.imread(str(path)) if Path(path).is_file() else None
        face = evaluator.extract_primary_face(image) if image is not None else None
        if face is None or not face.detected:
            results[role] = {"passed": None, "ref_detected": False, "reason": "reference_face_unavailable"}
        else:
            references[role] = face.embedding
            results[role] = {"ref_detected": True, "samples": []}
    roles = list(references)
    cap = cv2.VideoCapture(str(video_path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.)
    first_frame = int(start_s * fps)
    last_frame = min(total, int(end_s * fps)) if end_s is not None else total
    step = max(1, (last_frame - first_frame) // max(1, sample_count))
    index = first_frame
    if first_frame:
        cap.set(cv2.CAP_PROP_POS_FRAMES, first_frame)
    sampled = 0
    while index < last_frame:
        ok, frame = cap.read()
        if not ok:
            break
        if (index - first_frame) % step == 0:
            sampled += 1
            faces = evaluator.extract_faces(frame)
            scores = np.array([[evaluator.cosine_similarity(references[role], face.embedding)
                                for face in faces] for role in roles])
            assignment = assign_character_faces(scores)
            for role_index, role in enumerate(roles):
                face_index = assignment.get(role_index)
                results[role]["samples"].append({
                    "seconds": round(index / fps, 3),
                    "cosine": float(scores[role_index, face_index]) if face_index is not None else None,
                    "bbox": faces[face_index].bbox if face_index is not None else None,
                })
        index += 1
    cap.release()
    for role in roles:
        samples = results[role]["samples"]
        visible = [sample["cosine"] for sample in samples if sample["cosine"] is not None]
        drift = [sample["seconds"] for sample in samples
                 if sample["cosine"] is not None and sample["cosine"] < threshold]
        missing = len(samples) - len(visible)
        enough_evidence = bool(visible) and missing <= max(1, sampled // 4)
        results[role].update(
            faces_detected_samples=len(visible), missing_samples=missing,
            median_sim_to_ref=round(float(np.median(visible)), 4) if visible else None,
            min_sim_to_ref=min(visible) if visible else None,
            drift_timestamps_s=drift,
            passed=(bool(np.median(visible) >= threshold and len(drift) <= max(1, len(visible) // 4))
                    if enough_evidence else None),
        )
    outcomes = [result["passed"] for result in results.values()]
    passed = False if False in outcomes else (None if None in outcomes else True)
    return {"available": True, "method": "opencv_yunet_sface_one_to_one_assignment",
            "threshold": threshold, "sampled_frames": sampled, "window_s": [start_s, end_s], "roles": results, "passed": passed,
            "assignment": "maximum_sum_cosine_one_face_per_character_per_frame",
            "limitations": "occlusion and unrecognised faces yield insufficient evidence; narrative and acting require visual review"}


def evaluate_anime_style_consistency(
    video_path: Path,
    reference_sheet: Path | None = None,
    *,
    sample_count: int = 16,
) -> dict[str, Any]:
    """针对二维手绘动画评估画风线条密度、配色连续性与异常黑白跳变。"""
    cap = cv2.VideoCapture(str(video_path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    step = max(1, total // max(1, sample_count))

    ref_hist = None
    ref_edge_density = None
    if reference_sheet and reference_sheet.is_file():
        r_bgr = cv2.imread(str(reference_sheet))
        if r_bgr is not None:
            r_small = cv2.resize(r_bgr, (320, 180))
            r_hsv = cv2.cvtColor(r_small, cv2.COLOR_BGR2HSV)
            ref_hist = cv2.calcHist([r_hsv], [0, 1], None, [24, 16], [0, 180, 0, 256])
            cv2.normalize(ref_hist, ref_hist)
            ref_edge_density = float(np.mean(cv2.Canny(r_small, 80, 180) > 0))

    hists: list[tuple[float, np.ndarray]] = []
    sats: list[tuple[float, float]] = []
    edge_dens: list[float] = []
    idx = 0
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        if idx % step == 0:
            ts = round(idx / max(1.0, fps), 2)
            small = cv2.resize(frame, (320, 180))
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            sats.append((ts, float(np.mean(hsv[:, :, 1]))))
            edge_dens.append(float(np.mean(cv2.Canny(small, 80, 180) > 0)))
            h = cv2.calcHist([hsv], [0, 1], None, [24, 16], [0, 180, 0, 256])
            cv2.normalize(h, h)
            hists.append((ts, h))
        idx += 1
    cap.release()

    if not hists:
        return {"method": "anime_palette_lineart_audit", "passed": False, "drift_timestamps_s": []}

    anchor_hist = ref_hist if ref_hist is not None else hists[0][1]
    sims = [float(cv2.compareHist(anchor_hist, h, cv2.HISTCMP_CORREL)) for _, h in hists]
    med_sat = float(np.median([s for _, s in sats]))
    bw_anomaly_ts = [ts for ts, s in sats if med_sat > 35.0 and s < 12.0]
    style_shift_ts = [ts for (ts, _), sim in zip(hists, sims) if sim < 0.25]

    return {
        "method": "anime_palette_lineart_audit",
        "median_palette_corr": round(float(np.median(sims)), 4),
        "mean_lineart_edge_density": round(float(np.mean(edge_dens)), 4),
        "ref_lineart_edge_density": round(ref_edge_density, 4) if ref_edge_density is not None else None,
        "abnormal_bw_timestamps_s": bw_anomaly_ts,
        "style_shift_timestamps_s": style_shift_ts,
        "passed": bool(float(np.median(sims)) >= 0.30 and len(bw_anomaly_ts) == 0),
    }
