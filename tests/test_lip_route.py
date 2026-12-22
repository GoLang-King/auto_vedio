from storyvision.core.audio.lip_route import Evidence, REQUIRED, decide


def test_separates_offscreen_archival_and_animated_routes():
    assert decide(dialogue_speakers=[], visible_roles=["a"]).action == "skip"
    assert decide(dialogue_speakers=["a"], visible_roles=["b"]).reason == "offscreen_dialogue"
    assert decide(dialogue_speakers=["a"], visible_roles=["a"], source_has_synced_dialogue=True).action == "preserve"
    assert decide(dialogue_speakers=["a"], visible_roles=["a"], animation=True, provider_enabled=True).reason == "requires_validated_animation_provider"


def test_native_and_repair_require_role_level_evidence_and_no_regression():
    args = dict(dialogue_speakers=["a"], visible_roles=["a", "b"], provider_enabled=True)
    good = Evidence(REQUIRED, True, frozenset({"a"}))
    wrong = Evidence(REQUIRED, True, frozenset({"b"}))
    assert decide(**args, native=good).reason == "verified_native"
    assert decide(**args, native=wrong).reason == "speaker_tracks_not_isolated"
    assert decide(**args, isolated_tracks=True).action == "try_repair"
    assert decide(**args, isolated_tracks=True, repair=wrong).action == "rollback"
    assert decide(**args, isolated_tracks=True, repair=good, repair_worse=True).action == "rollback"
    assert decide(**args, isolated_tracks=True, repair=good).action == "use_repair"
