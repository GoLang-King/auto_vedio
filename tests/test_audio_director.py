"""Audio Director：情绪配乐分段、拟音映射、侧链压混、人声清晰度。"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from storyvision.core.audio import AudioDirector, ShotTiming, write_report
from storyvision.core.audio import synth


def _speech_like(path: Path, *, total: float, spans: list[tuple[float, float]]) -> Path:
    """造一条带静音段的"人声"，用于验证 ducking 与电平比。"""
    n = int(total * synth.SR)
    v = np.zeros((n, 2))
    for start, dur in spans:
        ln = int(dur * synth.SR)
        st = np.arange(ln) / synth.SR
        seg = (np.sin(2 * np.pi * 180 * st) * 0.5 + np.sin(2 * np.pi * 360 * st) * 0.2)
        seg *= 0.5 + 0.5 * np.sin(2 * np.pi * 3 * st)
        s0 = int(start * synth.SR)
        v[s0:s0 + ln, 0] += seg * 0.4
        v[s0:s0 + ln, 1] += seg * 0.4
    return synth.write_wav(path, v)


def test_mood_mapping_and_sfx_classification():
    assert synth.mood_for("紧张").root == synth.MOODS["tense"].root
    assert synth.mood_for("温暖").root == synth.MOODS["warm"].root
    assert synth.mood_for("完全没见过的词").root == synth.MOODS["neutral"].root
    hits = synth.classify_sfx("雨声，脚步声，远处的雷")
    assert "rain" in hits and "footsteps" in hits and "thunder" in hits


def test_music_segments_follow_emotion_curve(tmp_path):
    t = [
        ShotTiming("S01", 0.0, 3.0, "紧张"),
        ShotTiming("S02", 3.0, 3.0, "紧张"),
        ShotTiming("S03", 6.0, 3.0, "温情"),
        ShotTiming("S04", 9.0, 3.0, "悲伤"),
    ]
    d = AudioDirector(tmp_path)
    plan = d.plan(t)
    # 相邻同情绪合并 → 3 段，而不是 4 段
    assert [m.mood for m in plan.music] == ["tense", "warm", "sad"]
    assert plan.music[0].start == 0.0 and plan.music[0].end == 6.0
    # 没有素材时必须标 synth，且给出声明
    assert all(m.synth for m in plan.music)
    assert any("程序合成" in n for n in plan.notes)


def test_render_ducking_and_levels(tmp_path):
    (tmp_path / "audio").mkdir(parents=True, exist_ok=True)
    voice = _speech_like(tmp_path / "audio" / "voice.wav", total=9.0,
                         spans=[(0.5, 1.5), (3.5, 1.5), (6.5, 1.5)])
    d = AudioDirector(tmp_path)
    plan = d.plan([
        ShotTiming("S01", 0.0, 3.0, "紧张", "雨声，脚步"),
        ShotTiming("S02", 3.0, 3.0, "紧张", "关门声"),
        ShotTiming("S03", 6.0, 3.0, "温情", "钟声"),
    ])
    rep = d.render(plan, voice, tmp_path / "audio" / "final_mix.wav")
    write_report(rep, tmp_path / "audio" / "mix.json", tmp_path / "audio" / "mix.md")

    # 人声活跃段必须明显高于伴奏
    assert rep["voice_to_bed_active_db"] >= 6.0
    assert rep["clipping_samples"] == 0
    assert rep["stems"]["music"]["rms_db"] != "" and rep["stems"]["sfx"]["rms_db"] != ""
    assert (tmp_path / "audio" / "final_mix.wav").stat().st_size > 100_000

    with wave.open(str(tmp_path / "audio" / "final_mix.wav")) as w:
        assert w.getnchannels() == 2
        assert w.getframerate() == synth.SR
        dur = w.getnframes() / w.getframerate()
    assert abs(dur - 9.0) < 0.2
    assert "程序合成" in (tmp_path / "audio" / "mix.md").read_text()


def test_user_bgm_is_used_and_marked(tmp_path):
    (tmp_path / "audio").mkdir(parents=True, exist_ok=True)
    bgm = synth.write_wav(tmp_path / "user_bgm.wav", synth.music_bed("warm", 6.0))
    voice = _speech_like(tmp_path / "audio" / "voice.wav", total=6.0, spans=[(0.5, 1.0)])
    d = AudioDirector(tmp_path, bgm_path=bgm)
    plan = d.plan([ShotTiming("S01", 0.0, 3.0, "温情"), ShotTiming("S02", 3.0, 3.0, "温情")])
    assert all(not m.synth for m in plan.music)
    assert plan.music[0].source.startswith("user:")
    rep = d.render(plan, voice, tmp_path / "audio" / "mix.wav")
    assert rep["user_music_segments"] == len(plan.music)
    assert rep["synth_music_segments"] == 0


def test_ambience_from_clip_native_audio(tmp_path):
    """有片段原生音轨时，环境音必须用原生，而不是合成。"""
    import subprocess

    (tmp_path / "audio" / "ambience").mkdir(parents=True, exist_ok=True)
    clip = tmp_path / "c.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "color=c=gray:s=64x64:d=2", "-f", "lavfi", "-i",
         "anoisesrc=color=brown:amplitude=0.3:d=2", "-shortest",
         "-c:v", "libx264", "-c:a", "aac", str(clip)],
        check=True, capture_output=True,
    )
    d = AudioDirector(tmp_path, allow_native_audio=True)
    t = [ShotTiming("S01", 0.0, 2.0, "紧张", "静", clip=clip)]
    native = d.prepare_ambience(t)
    assert "S01" in native
    plan = d.plan(t)
    assert plan.ambience[0].source.startswith("h3_native:")
    assert plan.ambience[0].synth is False
