"""Rank adopted shot segments by a single, user-selected face on the local CPU."""
import base64
import binascii
from io import BytesIO

import cv2
import numpy as np
from PIL import Image

from storyvision.visual_quality.identity_sface import SFaceIdentityEvaluator, SFACE_SAME_PERSON_THRESHOLD


def read_portrait(data: str):
    try:
        raw = base64.b64decode(data, validate=True)
        with Image.open(BytesIO(raw)) as img:
            if img.format not in {"PNG", "JPEG", "WEBP"} or img.width * img.height > 16000000:
                raise ValueError
            img.thumbnail((1024, 1024))
            return cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2BGR)
    except (OSError, ValueError, binascii.Error, Image.DecompressionBombError) as exc:
        raise ValueError("请上传小于 4 MB 的单人正脸图片") from exc


def find_person(segments, paths, portrait):
    evaluator = SFaceIdentityEvaluator()
    faces = evaluator.extract_faces(read_portrait(portrait))
    if len(faces) != 1 or faces[0].embedding is None:
        raise ValueError("请裁剪到画面中仅有一张清楚的人脸")
    target = faces[0].embedding
    for aid, path in paths.items():
        cap = cv2.VideoCapture(str(path))
        try:
            if not cap.isOpened():
                raise ValueError("无法读取已采用的视频")
            for seg in (s for s in segments if s["asset_id"] == aid):
                best = -1
                for ratio in (0.2, 0.5, 0.8):
                    at = seg["start"] + ratio * (seg["end"] - seg["start"])
                    cap.set(cv2.CAP_PROP_POS_MSEC, 1000 * at)
                    ok, frame = cap.read()
                    if not ok:
                        continue
                    scale = min(1., 960 / max(frame.shape[:2]))
                    if scale < 1:
                        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                    for face in evaluator.extract_faces(frame):
                        if face.embedding is None:
                            continue
                        score = evaluator.cosine_similarity(target, face.embedding)
                        if score > best:
                            best = float(score)
                            seg["match_time"] = round(at, 3)
                seg["face_similarity"] = round(best, 4) if best > -1 else None
                seg["person_match"] = best >= SFACE_SAME_PERSON_THRESHOLD
        finally:
            cap.release()
