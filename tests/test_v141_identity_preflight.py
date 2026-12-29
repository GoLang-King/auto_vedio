from types import SimpleNamespace

import numpy as np

from storyvision.visual_quality.identity_preflight import IdentityPolicy, _target, assess_samples


def test_candidate_is_foreground_not_the_highest_matching_billboard():
    small_background = SimpleNamespace(bbox=[11, 14, 55, 70])
    actor = SimpleNamespace(bbox=[111, 58, 60, 82])

    class Detector:
        def extract_faces(self, _):
            return [small_background, actor]

    result, evidence = _target(Detector(), np.zeros((200, 320, 3)), IdentityPolicy((.3, .15, .75, .83)))
    assert result is actor
    assert evidence["detections"] == 2 and evidence["foreground_qualifying"] == 1


def test_missed_or_ambiguous_samples_never_approve():
    p = IdentityPolicy((.1, .1, .9, .9))
    clean = [{"score": .7, "reason": "observed"}] * 8
    assert assess_samples(clean, p)["status"] == "PASS"
    assert assess_samples(clean[:3], p)["status"] == "REVIEW"
    assert assess_samples([*clean, {"score": None, "reason": "ambiguous_target"}], p)["status"] == "REVIEW"


def test_median_just_above_threshold_does_not_conceal_frame_failures():
    scores = [{"score":s} for s in [.2526, .27, .31, .36, .3752, .41, .42, .44, .46]]
    r = assess_samples(scores, IdentityPolicy((0, 0, 1, 1)))
    assert r["median"] >= r["threshold"]
    assert r["below_threshold"] == 4 and r["status"] == "FAIL"
