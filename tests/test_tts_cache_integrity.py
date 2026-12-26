"""Changed dialogue and voices must invalidate a reused TTS output path."""
import json
from pathlib import Path

import edge_tts
import pytest

from storyvision.core.audio import sound_studio_v12 as sound
from storyvision.plugins import tts_edge


def test_tts_cache_tracks_text_voice_and_file_hash(tmp_path, monkeypatch):
    calls = []
    class Communicate:
        def __init__(self, text, voice, **kwargs):
            calls.append((text, voice, kwargs))
        async def save(self, destination):
            Path(destination).write_bytes(bytes([len(calls)]) * 3000)
    monkeypatch.setattr(edge_tts, "Communicate", Communicate)
    monkeypatch.setattr(tts_edge, "probe_duration", lambda path: 1.)
    backend = tts_edge.EdgeTTSBackend()
    target = tmp_path / "line.mp3"
    assert backend.synthesize("原对白", target, voice="voice-a")["path"]
    assert backend.synthesize("原对白", target, voice="voice-a")["cached"]
    assert len(calls) == 1
    assert backend.synthesize("新对白", target, voice="voice-a")["path"]
    assert len(calls) == 2
    assert backend.synthesize("新对白", target, voice="voice-b")["path"]
    target.write_bytes(b"tampered" * 500)
    assert backend.synthesize("新对白", target, voice="voice-b")["path"]
    assert len(calls) == 4
    assert json.loads(target.with_suffix(".tts.json").read_text())["request"]["text"] == "新对白"


@pytest.mark.parametrize("failure", ["tts", "window", "timeline"])
def test_soundtrack_fails_when_dialogue_is_missing_or_would_be_cut(tmp_path, monkeypatch, failure):
    import numpy as np
    monkeypatch.setattr(sound.EdgeTTSBackend, "synthesize", lambda *a, **k: {"path": None} if failure == "tts" else {"path": "unit.mp3"})
    monkeypatch.setattr(sound, "_decode_to_stereo_48k", lambda path: np.ones((sound.SR * 2, 2)) * .05)
    line = sound.DialogueLine("L1", "S1", "C1", "角色", "测试对白", 0, 1 if failure == "window" else 3)
    with pytest.raises((RuntimeError, ValueError)):
        sound.produce_film_soundtrack(out_dir=tmp_path, total_duration_s=1 if failure == "timeline" else 4,
            style="realistic_cinema", mood="hope", ambience_recipe="room", characters=[], dialogue_lines=[line])
    assert not (tmp_path / "master_mix.m4a").exists()
