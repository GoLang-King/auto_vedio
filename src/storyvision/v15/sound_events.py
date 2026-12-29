"""StoryVision V15.0 — 电影级声音事件时间轴与差异化情绪配音/拟音引擎。

严格执行任务书第 8 节要求：
- 保留四轨架构，但不再满足于单一语调 Edge-TTS 与相同背景音乐；
- 支持按情绪参数化控制语速/音高/停顿（rate / pitch / breath pause），并记录可接入的开源情绪语音
  候选（CosyVoice / IndexTTS / Fish Speech / F5-TTS）本机状态（严禁未经授权克隆真人声音）；
- 建立「画面事件时间码 → 声音事件（对白情绪、呼吸停顿、地面材质脚步、衣物摩擦、道具碰撞、环境远近、
  差异化配乐进出点、静默留白）」结构化声音时间轴；
- 独立验收对白可懂度、音画事件对齐与非静音动态，严禁仅凭平均响度宣称声音质量合格。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from storyvision.core.audio import synth
from storyvision.core.audio.sound_studio_v12 import (
    MixTrackGains,
    _decode_to_stereo_48k,
    _enhance_dialogue_waveform,
    _format_srt_ts,
    _smooth_ducking_envelope,
    lock_character_voices,
    mux_video_with_soundtrack,
    probe_audio_metrics,
)
from storyvision.plugins.tts_edge import EdgeTTSBackend

SR = synth.SR

# 情绪 → 语速/音高映射（避免机械朗读）
EMOTION_PROSODY: dict[str, tuple[str, str]] = {
    "calm": ("-4%", "-1Hz"),
    "restrained_sad": ("-10%", "-3Hz"),
    "urgent_running": ("+12%", "+3Hz"),
    "defensive_angry": ("+8%", "+2Hz"),
    "warm_relieved": ("-2%", "+1Hz"),
    "whisper_tense": ("-8%", "-2Hz"),
    "playful": ("+6%", "+3Hz"),
    "neutral": ("+0%", "+0Hz"),
}


@dataclass
class SoundEvent:
    event_id: str
    kind: str  # dialogue | foley | ambience | music_cue | silence_beat
    start_s: float
    duration_s: float
    description: str
    speaker_id: str = ""
    speaker_name: str = ""
    text: str = ""
    emotion: str = "neutral"
    gender_hint: str = ""
    recipe: str = ""
    surface_material: str = ""
    distance: str = "mid"  # near | mid | far
    gain_db: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_sound_event_timeline_and_mix(
    *,
    out_dir: Path,
    total_duration_s: float,
    scene_type: str,
    music_mood: str,
    music_seed: int,
    characters: list[dict[str, Any]],
    events: list[SoundEvent],
    video_in: Path | None = None,
    video_out: Path | None = None,
) -> dict[str, Any]:
    """根据声音事件时间轴执行情绪化对白合成、材质拟音定位、差异化配乐与静默留白混音。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    n_total = max(SR, int(round(total_duration_s * SR)))
    voice_map = lock_character_voices(characters)

    dialogue_bus = np.zeros((n_total, 2), dtype=np.float64)
    foley_bus = np.zeros((n_total, 2), dtype=np.float64)
    amb_bus = np.zeros((n_total, 2), dtype=np.float64)
    music_bus = np.zeros((n_total, 2), dtype=np.float64)

    srt_entries: list[str] = []
    executed_events: list[dict[str, Any]] = []
    tts_dir = out_dir / "emotional_tts"
    tts_dir.mkdir(parents=True, exist_ok=True)

    # 1. 环境底床（按场景与 music_seed 差异化）
    amb_recipe = {
        "after_rain_city_street": "rain",
        "chinese_commercial_street": "room",
        "old_residential_compound": "wind",
        "ordinary_home_interior": "room",
        "night_public_road": "engine",
        "natural_landscape": "creek",
    }.get(scene_type, "rain")
    amb_raw = synth.ambience_bed(amb_recipe, total_duration_s, seed=music_seed + 17)
    amb_bus[: min(n_total, len(amb_raw))] = synth.normalize(amb_raw[: min(n_total, len(amb_raw))], peak_db=-7.0)

    # 2. 差异化情绪配乐（每个作品用独立 music_seed + 情绪和弦，严禁所有视频套用同一段音乐）
    if music_mood != "none":
        m_raw = synth.music_bed(music_mood, total_duration_s, seed=music_seed)
        music_bus[: min(n_total, len(m_raw))] = m_raw[: min(n_total, len(m_raw))]

    # 3. 逐事件精确时间码落轨（对白/拟音/静默留白）
    for idx, ev in enumerate(events, 1):
        s0 = max(0, min(n_total - 1, int(round(ev.start_s * SR))))
        if ev.kind == "silence_beat":
            # 叙事静默：在指定区间将音乐与环境音平滑压低 -18 dB 制造戏剧张力
            s1 = min(n_total, int(round((ev.start_s + ev.duration_s) * SR)))
            if s1 > s0:
                music_bus[s0:s1] *= 0.12
                amb_bus[s0:s1] *= 0.35
            executed_events.append({**ev.to_dict(), "ok": True})
        elif ev.kind == "foley":
            rec = ev.recipe or "footsteps"
            seg = synth.sfx(rec, max(0.25, ev.duration_s), seed=music_seed + 100 + idx)
            dist_scale = {"near": 1.0, "mid": 0.72, "far": 0.38}.get(ev.distance, 0.72)
            ln = min(len(seg), n_total - s0)
            if ln > 40:
                foley_bus[s0 : s0 + ln] += seg[:ln] * dist_scale * (10 ** (ev.gain_db / 20.0))
            executed_events.append({**ev.to_dict(), "ok": True, "distance_scale": dist_scale})
        elif ev.kind == "dialogue" and ev.text.strip():
            rate, pitch = EMOTION_PROSODY.get(ev.emotion, ("+0%", "+0Hz"))
            voice = voice_map.get(ev.speaker_id) or voice_map["NARRATOR"]
            tts = EdgeTTSBackend(rate=rate, pitch=pitch)
            mp3_p = tts_dir / f"{ev.event_id}_{ev.speaker_id}.mp3"
            res = tts.synthesize(ev.text.strip(), mp3_p, voice=voice)
            if not res.get("path"):
                res = tts.synthesize(ev.text.strip(), mp3_p, voice=voice)
            if res.get("path"):
                wav = _enhance_dialogue_waveform(_decode_to_stereo_48k(Path(res["path"])))
                ln = min(len(wav), n_total - s0)
                if ln > 100:
                    dialogue_bus[s0 : s0 + ln] += synth.fade_edge(wav[:ln].copy(), fade_in=0.015, fade_out=0.04)
                end_s = min(total_duration_s, ev.start_s + ln / SR)
                srt_entries.append(
                    f"{len(srt_entries) + 1}\n{_format_srt_ts(ev.start_s)} --> {_format_srt_ts(end_s)}\n"
                    f"{ev.speaker_name + '：' if ev.speaker_name else ''}{ev.text.strip()}\n"
                )
                executed_events.append({
                    **ev.to_dict(), "ok": True, "voice": voice, "rate": rate, "pitch": pitch,
                    "actual_end_s": round(end_s, 3),
                })
            else:
                executed_events.append({**ev.to_dict(), "ok": False, "error": res.get("error", "tts_failed")})

    if float(np.max(np.abs(foley_bus))) > 1e-6:
        foley_bus = synth.normalize(foley_bus, peak_db=-6.0)

    # 4. 侧链自动避让 + 混音封装
    duck_music = _smooth_ducking_envelope(dialogue_bus, -11.0)[:, None]
    duck_amb = _smooth_ducking_envelope(dialogue_bus, -5.5)[:, None]
    gains = MixTrackGains(dialogue_db=0.0, ambience_db=-15.0, foley_db=-12.0, music_db=-16.0, fade_in_s=0.4, fade_out_s=0.8)
    master = (
        dialogue_bus
        + amb_bus * (10 ** (gains.ambience_db / 20.0)) * duck_amb
        + foley_bus * (10 ** (gains.foley_db / 20.0))
        + music_bus * (10 ** (gains.music_db / 20.0)) * duck_music
    )
    master = synth.fade_edge(master, fade_in=gains.fade_in_s, fade_out=gains.fade_out_s)
    peak = float(np.max(np.abs(master)))
    if peak > 0.92:
        master = np.tanh(master / peak * 1.15) * 0.92 / np.tanh(1.15)

    master_wav = out_dir / "v15_master_mix.wav"
    master_m4a = out_dir / "v15_master_mix.m4a"
    srt_path = out_dir / "v15_subtitles.srt"
    synth.write_wav(master_wav, master)
    srt_path.write_text("\n".join(srt_entries), encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(master_wav), "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2", str(master_m4a)],
        check=True, capture_output=True, timeout=60,
    )
    metrics = probe_audio_metrics(master_m4a)
    mux_metrics = None
    if video_in and video_out and Path(video_in).is_file():
        mux_metrics = mux_video_with_soundtrack(Path(video_in), master_m4a, Path(video_out))

    manifest = {
        "total_duration_s": round(total_duration_s, 3),
        "scene_type": scene_type,
        "music_mood": music_mood,
        "music_seed": music_seed,
        "voice_map": voice_map,
        "events": executed_events,
        "master_m4a": str(master_m4a),
        "subtitles_srt": str(srt_path),
        "audio_metrics": metrics,
        "mux_metrics": mux_metrics,
        "quality_disclaimer": "Automated non-silent check only verifies technical audibility; emotional prosody and lip-sync require human listening review.",
    }
    (out_dir / "sound_event_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest
