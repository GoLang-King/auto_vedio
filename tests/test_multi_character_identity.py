"""Each visible face can substantiate only one expected character."""
from pathlib import Path

import numpy as np

from storyvision.visual_quality import identity_sface as identity


def test_face_assignment_is_one_to_one():
    scores = np.array([[.9, .8], [.85, .1]])
    assert identity.assign_character_faces(scores) == {0: 1, 1: 0}
    assert identity.assign_character_faces(np.empty((2, 0))) == {}


def test_missing_reference_does_not_use_a_video_face_as_its_identity(monkeypatch):
    monkeypatch.setattr(identity, "models_available", lambda: True)
    monkeypatch.setattr(identity, "SFaceIdentityEvaluator", lambda: object())
    result = identity.evaluate_video_character_identity(Path("unused.mp4"), Path("missing-reference.png"))
    assert result["passed"] is None
    assert result["reason"] == "reference_face_unavailable"


def test_multi_character_assignment_reports_missing_role(tmp_path, monkeypatch):
    def face(code):
        return identity.FaceEmbeddingResult(True, 1, .99, [0, 0, 10, 10], np.array([code]))
    class Evaluator:
        def extract_primary_face(self, image):
            return face(int(image[0, 0, 0]))
        def extract_faces(self, image):
            return [face(1)]
        def cosine_similarity(self, left, right):
            return .9 if left[0] == right[0] else .1
    class Capture:
        def __init__(self):
            self.count = 0
        def get(self, prop):
            return 24
        def read(self):
            self.count += 1
            return (True, np.zeros((2, 2, 3))) if self.count <= 4 else (False, None)
        def release(self):
            pass
    references = {}
    for code in (1, 2):
        path = tmp_path / f"{code}.png"
        path.write_bytes(b"offline mocked image fixture")
        references[f"C{code}"] = path
    monkeypatch.setattr(identity, "models_available", lambda: True)
    monkeypatch.setattr(identity, "SFaceIdentityEvaluator", Evaluator)
    monkeypatch.setattr(identity.cv2, "imread", lambda path: np.full((2, 2, 3), int(Path(path).stem)))
    monkeypatch.setattr(identity.cv2, "VideoCapture", lambda path: Capture())
    result = identity.evaluate_video_character_identities(tmp_path / "video.mp4", references)
    assert result["roles"]["C1"]["passed"] is True
    assert result["roles"]["C2"]["passed"] is None
    assert result["roles"]["C2"]["faces_detected_samples"] == 0
    assert result["passed"] is None
