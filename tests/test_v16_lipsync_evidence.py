import numpy as np

from storyvision.v16.clock_lipsync import _match_mouth_transitions


def test_same_mouth_event_cannot_count_for_two_audio_events():
    audio = np.array([0, 1, 0, 1, 1, 0, 0, 0, 0])
    mouth = np.array([0, 0, 0, 1, 1, 0, 0, 0, 0])
    assert _match_mouth_transitions(audio, mouth, 0, len(audio)) == [
        (1, 1, None), (2, 0, None), (3, 1, 3), (5, 0, 5),
    ]


def test_transition_in_next_shot_does_not_heal_missed_event():
    audio = np.array([0, 0, 0, 1, 1, 1, 1])
    mouth = np.array([0, 0, 0, 0, 1, 1, 1])
    assert _match_mouth_transitions(audio, mouth, 0, 4) == [(3, 1, None)]
    assert _match_mouth_transitions(audio, mouth, 4, 7) == []


def test_signed_lag_is_preserved_without_moving_the_audio():
    audio = np.array([0, 0, 1, 1, 1, 0, 0, 0, 0])
    mouth = np.array([0, 0, 0, 1, 1, 1, 0, 0, 0])
    assert _match_mouth_transitions(audio, mouth, 0, len(audio)) == [(2, 1, 3), (5, 0, 6)]


def test_reverse_angle_focuses_visible_speaker_even_with_opposite_label():
    from storyvision.v16.domain import ShotCausalSpec
    from storyvision.v16.xiaren_2d_v16 import _over_shoulder_target

    shot = ShotCausalSpec(shot_id="S02", shot_type="over_shoulder_a", dialogue="轮到我了。",
                         speaker_id="AQIANG", visible_characters=["XIAREN", "AQIANG"])
    assert _over_shoulder_target(shot, "XIAREN", "AQIANG") == "AQIANG"
    shot.dialogue = ""
    assert _over_shoulder_target(shot, "XIAREN", "AQIANG") == "XIAREN"
