"""Sound events must refer to the actual selected take and edit interval."""
import pytest

from storyvision.api import workbench_runtime as workbench
from storyvision.api.workbench_sound import SoundDirector, SoundProductionBody


@pytest.fixture
def selected_video(tmp_path, monkeypatch):
    monkeypatch.setattr(workbench, "project_dir", lambda pid: tmp_path / pid)
    root = tmp_path / "sound_project"
    root.mkdir()
    source = root / "selected.mp4"
    source.write_bytes(b"offline metadata fixture, never exported as production media")
    workbench.save(root / "takes.json", [{"take_id": "selected", "shot_id": "S1", "kind": "video",
        "file": source.name, "quality": {"sha256": workbench.digest(source)}}])
    workbench.save(root / "edit.json", {"clips": [{"take_id": "selected", "shot_id": "S1", "in_s": 1., "out_s": 4.}]})
    monkeypatch.setattr(workbench, "validate_video", lambda path: {"duration_s": 5.})
    return source


def event(**changes):
    return {"shot_id": "S1", "take_id": "selected", "start_s": 1.5, "end_s": 2.,
            "observation": "操作者在采用片段中观察到关门动作", "track": "foley", "recipe": "door", **changes}


def test_sound_director_maps_source_event_to_output(selected_video):
    body = SoundProductionBody(events=[event()])
    plan = SoundDirector().plan("sound_project", body)
    assert plan["total_duration_s"] == 3
    assert plan["events"][0]["output_start_s"] == .5
    assert plan["events"][0]["source_sha256"] == workbench.digest(selected_video)
    assert plan["lipsync"] == "not_applied"
    assert plan["automatic_event_understanding"] == "not_run"


@pytest.mark.parametrize("changes", [
    {"take_id": "another_project"}, {"shot_id": "S2"}, {"start_s": .5}, {"end_s": 4.5},
    {"recipe": "unknown_recipe"}, {"track": "dialogue", "text": "", "speaker_id": ""},
])
def test_sound_director_rejects_unbound_or_unobserved_events(selected_video, changes):
    with pytest.raises(ValueError):
        SoundDirector().plan("sound_project", SoundProductionBody(events=[event(**changes)]))


def test_sound_director_rejects_changed_source(selected_video):
    selected_video.write_bytes(b"changed source")
    with pytest.raises(ValueError, match="完整性"):
        SoundDirector().plan("sound_project", SoundProductionBody(events=[event()]))


def test_sound_director_rejects_previous_mix_as_music(selected_video, monkeypatch):
    from storyvision.api.workbench_sound import produce

    monkeypatch.setattr(workbench, "asset", lambda *args: ({"kind": "music", "source": "project_sound_mix"}, selected_video))
    with pytest.raises(ValueError, match="不能把已完成的声音工程"):
        produce("sound_project", SoundProductionBody(events=[event()], music_id="previous_mix"))
    assert not list(selected_video.parent.glob("sound_*"))


def test_director_voice_descriptions_resolve_to_tts_voice_ids():
    from storyvision.core.audio.sound_studio_v12 import lock_character_voices
    from storyvision.plugins.tts_edge import ZH_VOICES
    voices = lock_character_voices([
        {"character_id": "C1", "gender": "男", "voice": "低沉偏轻，语速慢"},
        {"character_id": "C2", "gender": "女", "voice": "清亮细软，话语少"},
        {"character_id": "C3", "voice": "zh-CN-liaoning-XiaobeiNeural"},
    ])
    assert voices["C1"] in ZH_VOICES.values()
    assert voices["C2"] in ZH_VOICES.values()
    assert voices["C1"] != voices["C2"]
    assert voices["C3"] == "zh-CN-liaoning-XiaobeiNeural"


def test_sound_stems_reject_modified_or_outside_files(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from storyvision.api import workbench_sound
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "private.wav"
    outside.write_bytes(b"outside project")
    monkeypatch.setattr(workbench, "project_dir", lambda pid: root)
    monkeypatch.setattr(workbench_sound, "read_sound", lambda pid: {"production": {"sound_files": {
        "dialogue": {"file": "../private.wav", "sha256": workbench.digest(outside)},
    }}})
    with pytest.raises(HTTPException) as rejected:
        workbench_sound.sound_stem("project", "dialogue")
    assert rejected.value.status_code == 409


@pytest.fixture
def export_project(selected_video, monkeypatch):
    from types import SimpleNamespace

    root = selected_video.parent
    history = workbench.read(root / "takes.json")
    history[0].update(provider="tela_http")
    history[0]["quality"].update(decode="PASS", duration_s=5.)
    workbench.save(root / "takes.json", history)
    monkeypatch.setattr(workbench, "get_prompt_engine", lambda: SimpleNamespace(
        get_timeline=lambda pid: {"state": {"shots": [{"shot_id": "S1", "duration_s": 3.}]}}))
    submitted = []
    monkeypatch.setattr(workbench, "new_job", lambda *args: submitted.append(args) or {"status": "queued"})
    return root, submitted


def test_export_keeps_full_mix_out_of_saved_background_music(export_project):
    root, submitted = export_project
    clips = workbench.read(root / "edit.json")["clips"]
    workbench.save(root / "sound-selection.json", {"asset_id": "mix1", "edit_clips": clips})
    workbench.enqueue_export("sound_project", workbench.ExportBody(clips=clips, sound_mix_id="selected"))
    assert submitted[0][4].music_id == "mix1"
    assert submitted[0][4].original_gain == 0
    saved = workbench.read(root / "edit.json")
    assert saved["music_id"] == ""
    assert saved["sound_mix_id"] == "selected"


def test_explicit_export_settings_override_saved_defaults(export_project):
    root, submitted = export_project
    saved = workbench.read(root / "edit.json")
    workbench.save(root / "edit.json", {**saved, "profile": "preview"})
    workbench.enqueue_export("sound_project", workbench.ExportBody(profile="1080p"))
    assert submitted[0][4].profile == "1080p"
    assert len(submitted[0][4].clips) == 1


def test_export_copies_verified_complete_mix_packets(selected_video, monkeypatch):
    root = selected_video.parent
    music = root / "final-mix.m4a"
    music.write_bytes(b"offline sound fixture")
    item = {"id": "mix1", "source": "project_sound_mix", "sha256": workbench.digest(music)}
    workbench.save(root / "sound-selection.json", {"asset_id": "mix1", "sha256": item["sha256"]})
    monkeypatch.setattr(workbench, "asset", lambda *args: (item, music))
    monkeypatch.setattr(workbench, "probe", lambda path: {"streams": [{
        "codec_type": "audio", "codec_name": "aac", "sample_rate": "48000",
        "channels": 2, "start_time": "0.000000", "duration": "3.000000",
    }]})
    monkeypatch.setattr(workbench, "validate_video", lambda path, *args: {
        "duration_s": 5. if path == selected_video else 3., "has_audio": True,
        "width": 864, "height": 480, "sha256": workbench.digest(path),
    })
    calls = []

    def command(argv, **kwargs):
        calls.append(argv)
        from pathlib import Path
        Path(argv[-1]).write_bytes(b"offline output fixture")

    monkeypatch.setattr(workbench, "command", command)
    body = workbench.ExportBody(profile="preview", music_id="mix1", sound_mix_id="selected", original_gain=0.)
    edit = workbench.ClipEdit(shot_id="S1", take_id="selected", in_s=1., out_s=4.)
    clips = [(edit, {"take_id": "selected"}, selected_video)]
    result = workbench.export_clips("sound_project", body, clips)
    assert "-an" in calls[0]
    assert str(music) in calls[-1]
    assert calls[-1][calls[-1].index("-c:a") + 1] == "copy"
    assert result["quality"]["mix"]["method"] == "project_mix_aac_stream_copy"

    music.write_bytes(b"modified offline sound fixture")
    with pytest.raises(ValueError, match="完整性校验失败"):
        workbench.export_clips("sound_project", body, clips)
