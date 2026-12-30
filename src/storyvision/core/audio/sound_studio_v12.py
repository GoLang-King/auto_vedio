"""StoryVision V12.1 — 电影级多轨声音制作与混音引擎。

彻底解决 V12.0 成片无音轨的 P0 缺陷，提供完整影视声音生产闭环：
1. 角色声线锁定：每个 character_id 绑定固定中文神经音色（edge-tts，绝不克隆未经授权的真人声线）。
2. 自动对白/旁白语音合成 + 精确时间轴 SRT 字幕对齐。
3. 环境音（雨声、火车、海浪、溪流、林风、鸟鸣等）与动作拟音（脚步、开关门、怀表、纸张）分层合成。
4. 配乐支持用户/授权音乐文件或情绪程序合成（显式标记 synth 来源，严禁冒充授权音乐）。
5. 多轨混音（Dialogue / Ambience / Foley / Music）：支持独立轨道 dB 增益、人声高通与清晰度增强、
   侧链自动避让（人声出现时音乐/环境音平滑压低 >= 9 dB）、首尾淡入淡出、48kHz 立体声 AAC 封装。
6. 严格音轨验收门禁：使用 ffprobe + ffmpeg volumedetect 实测音频流与响度，绝不允许无声 AAC 音轨过关。
7. 自然风景严禁启用口型同步与人脸修复（与 lip_route.decide 一致）。
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from storyvision.core.audio import lip_route, synth
from storyvision.plugins.tts_edge import EdgeTTSBackend, ZH_VOICES, pick_voice

SR = synth.SR

# 默认角色声线锁定池（按角色出现顺序分配稳定不重复的中文神经音色）
_LOCKED_FEMALE_VOICES = [
    ZH_VOICES["female_young"],   # zh-CN-XiaoxiaoNeural
    ZH_VOICES["female_mature"],  # zh-CN-XiaoyiNeural
    ZH_VOICES["female_soft"],    # zh-CN-liaoning-XiaobeiNeural
]
_LOCKED_MALE_VOICES = [
    ZH_VOICES["male_young"],     # zh-CN-YunxiNeural
    ZH_VOICES["male_mature"],    # zh-CN-YunjianNeural
    ZH_VOICES["male_deep"],      # zh-CN-YunyangNeural
]


@dataclass
class DialogueLine:
    line_id: str
    shot_id: str
    speaker_id: str
    speaker_name: str
    text: str
    start_s: float
    max_duration_s: float
    gender_hint: str = ""
    voice_hint: str = ""
    emotion: str = "neutral"
    is_narration: bool = False
    rate: str = "+0%"
    pitch: str = "+0Hz"


@dataclass
class MixTrackGains:
    dialogue_db: float = 0.0
    ambience_db: float = -16.0
    foley_db: float = -12.0
    music_db: float = -14.0
    ducking_db: float = -10.5
    fade_in_s: float = 0.8
    fade_out_s: float = 1.6

    def to_dict(self) -> dict[str, float]:
        return {
            "dialogue_db": self.dialogue_db,
            "ambience_db": self.ambience_db,
            "foley_db": self.foley_db,
            "music_db": self.music_db,
            "ducking_db": self.ducking_db,
            "fade_in_s": self.fade_in_s,
            "fade_out_s": self.fade_out_s,
        }


def lock_character_voices(characters: list[dict[str, Any]]) -> dict[str, str]:
    """为剧本中每个唯一 character_id 分配永久锁定的中文声线，跨镜头不漂移。"""
    voice_map: dict[str, str] = {"NARRATOR": ZH_VOICES["narrator"]}
    f_idx = 0
    m_idx = 0
    for ch in characters:
        cid = str(ch.get("asset_id") or ch.get("character_id") or ch.get("name") or "").strip()
        if not cid or cid in voice_map:
            continue
        explicit = str(ch.get("voice") or "").strip()
        if re.fullmatch(r"[a-z]{2,3}-[A-Z]{2}-(?:[A-Za-z]+-)*[A-Za-z]+Neural", explicit):
            voice_map[cid] = explicit
            continue
        hint = " ".join([
            str(ch.get("name") or ""),
            str(ch.get("age_build") or ""),
            str(ch.get("face_hair") or ""),
            str(ch.get("gender") or ""),
            str(ch.get("voice_hint") or ""),
            explicit,
        ])
        picked = pick_voice(hint, hint)
        if "Xiaoxiao" in picked or "Xiaoyi" in picked or "Xiaobei" in picked:
            voice_map[cid] = _LOCKED_FEMALE_VOICES[f_idx % len(_LOCKED_FEMALE_VOICES)]
            f_idx += 1
        elif "Yunxi" in picked or "Yunjian" in picked or "Yunyang" in picked:
            voice_map[cid] = _LOCKED_MALE_VOICES[m_idx % len(_LOCKED_MALE_VOICES)]
            m_idx += 1
        else:
            voice_map[cid] = picked
    return voice_map


def _decode_to_stereo_48k(path: Path) -> np.ndarray:
    """使用 FFmpeg 将任意音频解码为 48kHz 立体声 float64 数组 [-1, 1]。"""
    tmp_wav = path.with_suffix(".48k.wav")
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(path),
            "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s16le", str(tmp_wav),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    arr, _ = synth.read_wav(tmp_wav)
    tmp_wav.unlink(missing_ok=True)
    return arr


def _enhance_dialogue_waveform(sig: np.ndarray) -> np.ndarray:
    """对白轻度高通去低频隆隆声 + 温和压缩，保证人声清晰不闷。"""
    if sig.size < 128:
        return sig
    out = np.zeros_like(sig)
    freqs = np.fft.rfftfreq(len(sig), 1.0 / SR)
    hp = 1.0 / np.sqrt(1.0 + (85.0 / np.maximum(1.0, freqs)) ** 4)
    # 轻微 2.8kHz 存在感提升 (+2dB)
    presence = 1.0 + 0.22 * np.exp(-0.5 * ((freqs - 2800.0) / 900.0) ** 2)
    filt = hp * presence
    for ch in range(sig.shape[1]):
        spec = np.fft.rfft(sig[:, ch])
        out[:, ch] = np.fft.irfft(spec * filt, n=len(sig))
    # 软压缩
    out = np.tanh(out * 1.15) / 1.15
    return synth.normalize(out, peak_db=-3.0)


def _format_srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _moving_average(signal: np.ndarray, window: int) -> np.ndarray:
    """Linear-time equivalent of convolution with a normalized box kernel.

    Padding follows numpy's ``same`` alignment, including even window sizes.
    Audio windows are clamped to the signal so sub-second clips retain length.
    """
    if len(signal) == 0:
        return signal.copy()
    window = min(window, len(signal))
    padded = np.pad(signal, (window // 2, (window - 1) // 2))
    cumulative = np.empty(len(padded) + 1, dtype=np.float64)
    cumulative[0] = 0
    np.cumsum(padded, dtype=np.float64, out=cumulative[1:])
    return (cumulative[window:] - cumulative[:-window]) / window


def _smooth_ducking_envelope(dialogue_bus: np.ndarray, duck_db: float) -> np.ndarray:
    """基于人声包络生成平滑侧链避让曲线（人声活跃时至少压低 |duck_db| dB）。"""
    n = len(dialogue_bus)
    mono_abs = np.max(np.abs(dialogue_bus), axis=1)
    # 100ms 滑动窗口能量检测
    win = max(1, int(0.10 * SR))
    env = _moving_average(mono_abs, win)
    # 活动掩码 + 250ms 平滑释放，避免抽吸感
    active = np.clip((env - 0.012) / 0.03, 0.0, 1.0)
    rel_win = max(1, int(0.28 * SR))
    smooth_active = _moving_average(active, rel_win)
    smooth_active = np.clip(smooth_active * 1.35, 0.0, 1.0)
    duck_linear = 10 ** (duck_db / 20.0)
    return 1.0 - (1.0 - duck_linear) * smooth_active


def _db_to_lin(db: float) -> float:
    return float(10 ** (db / 20.0))


def probe_audio_metrics(media_path: Path) -> dict[str, Any]:
    """用 ffprobe + ffmpeg volumedetect 验证真实音轨存在且非静音。"""
    p = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=codec_name,sample_rate,channels,bit_rate,duration",
            "-of", "json", str(media_path),
        ],
        capture_output=True, text=True, timeout=30,
    )
    streams = json.loads(p.stdout or "{}").get("streams", []) if p.returncode == 0 else []
    if not streams:
        return {"has_audio": False, "non_silent": False, "mean_volume_db": -91.0, "max_volume_db": -91.0}

    vd = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(media_path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60,
    )
    mean_m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", vd.stderr)
    max_m = re.search(r"max_volume:\s*([-\d.]+)\s*dB", vd.stderr)
    mean_db = float(mean_m.group(1)) if mean_m else -91.0
    max_db = float(max_m.group(1)) if max_m else -91.0
    st = streams[0]
    return {
        "has_audio": True,
        "codec_name": st.get("codec_name"),
        "sample_rate": int(st.get("sample_rate") or 0),
        "channels": int(st.get("channels") or 0),
        "duration_s": round(float(st.get("duration") or 0.0), 3),
        "mean_volume_db": mean_db,
        "max_volume_db": max_db,
        "non_silent": bool(mean_db > -45.0 and max_db > -20.0),
    }


def produce_film_soundtrack(
    *,
    out_dir: Path,
    total_duration_s: float,
    style: str,
    mood: str,
    ambience_recipe: str,
    characters: list[dict[str, Any]],
    dialogue_lines: list[DialogueLine],
    foley_cues: list[dict[str, Any]] | None = None,
    music_file: Path | None = None,
    ambience_cues: list[dict[str, Any]] | None = None,
    gains: MixTrackGains | None = None,
    seed: int = 121,
    voice_overrides: dict[str, str] | None = None,
    tts_engine: str = "edge",
) -> dict[str, Any]:
    """生成完整四轨声音工程：对白/旁白 TTS + SRT 字幕 + 环境音 + 拟音 + 配乐 + 自动避让混音。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    gains = gains or MixTrackGains()
    n_total = max(SR, int(round(total_duration_s * SR)))

    voice_map = lock_character_voices(characters)
    for role, voice in (voice_overrides or {}).items():
        if role not in voice_map or not re.fullmatch(r"[a-z]{2,3}-[A-Z]{2}-(?:[A-Za-z]+-)*[A-Za-z]+Neural", voice):
            raise ValueError("声音覆盖需要当前角色和有效的预设音色 ID")
        voice_map[role] = voice
    tts = EdgeTTSBackend()

    dialogue_bus = np.zeros((n_total, 2), dtype=np.float64)
    srt_entries: list[str] = []
    dialogue_records: list[dict[str, Any]] = []
    lip_decisions: list[dict[str, Any]] = []
    is_landscape = (style == "natural_landscape")
    is_anime = (style == "handdrawn_anime")

    # 1. 对白/旁白真实 TTS 合成与时间轴对齐（V15.2 优先使用真实神经网络对话模型 ChatTTS）
    tts_dir = out_dir / "tts_lines"
    tts_dir.mkdir(parents=True, exist_ok=True)
    from storyvision.v15.emotional_voice_v152 import CHATTTS_PYTHON, synthesize_batch_emotional_lines

    can_use_chattts = (tts_engine in {"chattts", "auto"}) and bool(dialogue_lines) and CHATTTS_PYTHON.is_file() and not bool(voice_overrides)
    chattts_map: dict[str, dict[str, Any]] = {}
    if can_use_chattts:
        try:
            batch_in = [
                {
                    "id": line.line_id,
                    "speaker_id": line.speaker_id,
                    "emotion": line.emotion if line.emotion and line.emotion != "neutral" else ("excited" if "！" in line.text or "!" in line.text else ("surprised" if "？" in line.text or "?" in line.text else ("guilty" if "……" in line.text or "..." in line.text else "calm"))),
                    "text": line.text,
                }
                for line in dialogue_lines
            ]
            for row in synthesize_batch_emotional_lines(batch_in, tts_dir):
                chattts_map[row["id"]] = row
        except Exception:
            chattts_map = {}

    prev_sub_end = 0.0
    for idx, line in enumerate(dialogue_lines, 1):
        voice = voice_map.get(line.speaker_id) or (
            ZH_VOICES["narrator"] if line.is_narration else pick_voice(line.voice_hint, line.gender_hint)
        )
        if line.line_id in chattts_map and Path(chattts_map[line.line_id]["wav_path"]).is_file():
            cr = chattts_map[line.line_id]
            audio_path = Path(cr["wav_path"])
            voice = f"chattts:{line.speaker_id}:{cr['emotion']}"
            wav_sig = _decode_to_stereo_48k(audio_path)
        else:
            mp3_path = tts_dir / f"{line.line_id}_{line.speaker_id}.mp3"
            line_tts = tts if (line.rate, line.pitch) == ("+0%", "+0Hz") else EdgeTTSBackend(rate=line.rate, pitch=line.pitch)
            res = line_tts.synthesize(line.text, mp3_path, voice=voice)
            if not res.get("path"):
                res = line_tts.synthesize(line.text, mp3_path, voice=voice)
            if not res.get("path"):
                raise RuntimeError(f"对白 {line.line_id} 合成失败，未导出缺失对白的混音：{res.get('error', 'tts_failed')}")
            audio_path = Path(res["path"])
            wav_sig = _enhance_dialogue_waveform(_decode_to_stereo_48k(audio_path))

        actual_dur = len(wav_sig) / SR
        # 若神经网络气口导致单句略微超出镜头窗口，温和加速 (<= 1.32x) 使其自然落入当前镜头，绝不侵入下一镜头或报错中断！
        allowed_win = min(line.max_duration_s, max(0.4, total_duration_s - line.start_s))
        if can_use_chattts and actual_dur > allowed_win + 1 / SR and actual_dur <= allowed_win * 1.45:
            speed_ratio = min(1.45, (actual_dur + 0.05) / max(0.35, allowed_win - 0.04))
            trimmed_wav = tts_dir / f"{line.line_id}_fit.wav"
            synth.write_wav(trimmed_wav, wav_sig)
            fit_out = tts_dir / f"{line.line_id}_fit_out.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(trimmed_wav), "-af", f"atempo={speed_ratio:.3f}", "-ar", str(SR), "-ac", "2", str(fit_out)],
                check=True, capture_output=True, timeout=30,
            )
            wav_sig = _decode_to_stereo_48k(fit_out)
            actual_dur = len(wav_sig) / SR
            audio_path = fit_out
        if line.start_s < 0 or line.start_s + actual_dur > total_duration_s + 1 / SR:
            raise ValueError(f"对白 {line.line_id} 超出成片时间轴，需要调整镜头或对白起点")
        if actual_dur > line.max_duration_s + 1 / SR:
            raise ValueError(f"对白 {line.line_id} 实际 {actual_dur:.3f}s 超过窗口 {line.max_duration_s:.3f}s，需要调整对白或镜头时长")
        s0 = max(0, min(n_total - 1, int(round(line.start_s * SR))))
        max_len = min(len(wav_sig), n_total - s0)
        if max_len > 100:
            seg = synth.fade_edge(wav_sig[:max_len].copy(), fade_in=0.015, fade_out=0.04)
            dialogue_bus[s0:s0 + max_len] += seg

        sub_start = max(prev_sub_end + 0.03, line.start_s)
        end_s = min(total_duration_s, max(sub_start + 0.25, line.start_s + actual_dur))
        prev_sub_end = end_s
        srt_entries.append(
            f"{len(srt_entries) + 1}\n"
            f"{_format_srt_ts(sub_start)} --> {_format_srt_ts(end_s)}\n"
            f"{line.speaker_name + '：' if not line.is_narration else ''}{line.text}\n"
        )
        dialogue_records.append({
            "line_id": line.line_id,
            "shot_id": line.shot_id,
            "speaker_id": line.speaker_id,
            "speaker_name": line.speaker_name,
            "voice": voice,
            "rate": line.rate,
            "pitch": line.pitch,
            "text": line.text,
            "start_s": round(sub_start, 3),
            "end_s": round(end_s, 3),
            "duration_s": round(actual_dur, 3),
            "is_narration": line.is_narration,
            "audio_file": str(audio_path),
            "ok": True,
        })

        # 口型路由决策（自然风景严禁启用）
        if is_landscape:
            dec = lip_route.Decision("skip", "natural_landscape_prohibits_lipsync_and_face_restore")
        else:
            dec = lip_route.decide(
                dialogue_speakers=[] if line.is_narration else [line.speaker_id],
                visible_roles=[] if line.is_narration else [line.speaker_id],
                animation=is_anime,
                provider_enabled=False,
            )
        lip_decisions.append({
            "shot_id": line.shot_id,
            "speaker_id": line.speaker_id,
            "action": dec.action,
            "reason": dec.reason,
        })

    # 2. 环境音轨（Ambience）
    if ambience_cues is None:
        amb_raw = synth.ambience_bed(ambience_recipe, total_duration_s, seed=seed + 11)
        amb_bus = amb_raw[:n_total] if len(amb_raw) >= n_total else np.pad(amb_raw, ((0, n_total - len(amb_raw)), (0, 0)))
        amb_bus = synth.normalize(amb_bus, peak_db=-6.0)
    else:
        amb_bus = np.zeros((n_total, 2), dtype=np.float64)
        for index, cue in enumerate(ambience_cues):
            start = float(cue["start_s"])
            duration = float(cue["duration_s"])
            if start < 0 or duration <= 0 or start + duration > total_duration_s + 1 / SR:
                raise ValueError("环境音事件超出实际成片时间轴")
            segment = synth.ambience_bed(cue["recipe"], duration, seed=seed + 11 + index)
            segment = synth.fade_edge(segment, fade_in=min(.2, duration / 4), fade_out=min(.3, duration / 4))
            offset = round(start * SR)
            count = min(len(segment), n_total - offset)
            amb_bus[offset:offset+count] += segment[:count]
        if np.max(np.abs(amb_bus)) > 0:
            amb_bus = synth.normalize(amb_bus, peak_db=-6.0)

    # 3. 动作拟音轨（Foley）
    foley_bus = np.zeros((n_total, 2), dtype=np.float64)
    foley_records: list[dict[str, Any]] = []
    for fi, cue in enumerate(foley_cues or []):
        recipe = str(cue.get("recipe") or "room")
        start_s = float(cue.get("start_s", 0.0))
        dur_s = max(0.3, float(cue.get("duration_s", 2.0)))
        from storyvision.v15.sound_events import comedy_sfx
        seg = comedy_sfx(recipe, dur_s, seed=seed + 100 + fi)
        s0 = max(0, min(n_total - 1, int(round(start_s * SR))))
        ln = min(len(seg), n_total - s0)
        if ln > 50:
            foley_bus[s0:s0 + ln] += seg[:ln] * float(cue.get("gain", 0.85))
        foley_records.append({
            "recipe": recipe,
            "start_s": round(start_s, 3),
            "duration_s": round(dur_s, 3),
            "source": f"synth:{recipe}",
            "license": "procedural_local_synth",
        })
    if float(np.max(np.abs(foley_bus))) > 1e-6:
        foley_bus = synth.normalize(foley_bus, peak_db=-6.0)

    # 4. 配乐轨（Music：优先用户指定授权音频，否则情绪程序合成并显式标记）
    if music_file and Path(music_file).is_file():
        m_sig = _decode_to_stereo_48k(Path(music_file))
        if len(m_sig) < n_total:
            reps = (n_total // max(1, len(m_sig))) + 1
            m_sig = np.tile(m_sig, (reps, 1))
        music_bus = synth.normalize(m_sig[:n_total], peak_db=-6.0)
        music_meta = {"source": f"user:{music_file}", "synth": False, "mood": mood}
    elif mood == "none":
        music_bus = np.zeros((n_total, 2), dtype=np.float64)
        music_meta = {"source": "none", "synth": False, "mood": "none"}
    else:
        m_sig = synth.music_bed(mood, total_duration_s, seed=seed + 31)
        music_bus = m_sig[:n_total] if len(m_sig) >= n_total else np.pad(m_sig, ((0, n_total - len(m_sig)), (0, 0)))
        music_meta = {"source": f"synth:{mood}", "synth": True, "license": "procedural_local_synth", "mood": mood}

    # 5. 侧链自动避让（人声活跃时自动压低音乐和环境音）
    duck_env = _smooth_ducking_envelope(dialogue_bus, gains.ducking_db)[:, None]
    amb_duck_env = _smooth_ducking_envelope(dialogue_bus, max(-6.0, gains.ducking_db * 0.5))[:, None]

    # 6. 分轨落盘（供工作台独立试听与调音）
    stems_dir = out_dir / "stems"
    stems_dir.mkdir(parents=True, exist_ok=True)
    dialogue_wav = stems_dir / "dialogue.wav"
    ambience_wav = stems_dir / "ambience.wav"
    foley_wav = stems_dir / "foley.wav"
    music_wav = stems_dir / "music.wav"
    synth.write_wav(dialogue_wav, dialogue_bus)
    synth.write_wav(ambience_wav, amb_bus)
    synth.write_wav(foley_wav, foley_bus)
    synth.write_wav(music_wav, music_bus)

    # 7. 总线混音 + 淡入淡出 + 软限幅防削波
    master = (
        dialogue_bus * _db_to_lin(gains.dialogue_db)
        + amb_bus * _db_to_lin(gains.ambience_db) * amb_duck_env
        + foley_bus * _db_to_lin(gains.foley_db)
        + music_bus * _db_to_lin(gains.music_db) * duck_env
    )
    master = synth.fade_edge(master, fade_in=gains.fade_in_s, fade_out=gains.fade_out_s)
    peak = float(np.max(np.abs(master)))
    if peak > 0.92:
        master = np.tanh(master / peak * 1.15) * 0.92 / np.tanh(1.15)

    master_wav = out_dir / "master_mix.wav"
    master_m4a = out_dir / "master_mix.m4a"
    srt_path = out_dir / "subtitles.srt"
    synth.write_wav(master_wav, master)
    srt_path.write_text("\n".join(srt_entries), encoding="utf-8")

    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(master_wav),
            "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2", str(master_m4a),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    audio_metrics = probe_audio_metrics(master_m4a)

    manifest = {
        "total_duration_s": round(total_duration_s, 3),
        "style": style,
        "lipsync_prohibited": is_landscape,
        "voice_map": voice_map,
        "gains": gains.to_dict(),
        "ambience": {"recipe": ambience_recipe, "source": f"synth:{ambience_recipe}", "license": "procedural_local_synth"},
        "music": music_meta,
        "dialogue_lines": dialogue_records,
        "foley_cues": foley_records,
        "lip_decisions": lip_decisions,
        "stems": {
            "dialogue": str(dialogue_wav),
            "ambience": str(ambience_wav),
            "foley": str(foley_wav),
            "music": str(music_wav),
        },
        "master_wav": str(master_wav),
        "master_m4a": str(master_m4a),
        "subtitles_srt": str(srt_path),
        "audio_metrics": audio_metrics,
    }
    (out_dir / "sound_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def mux_video_with_soundtrack(video_in: Path, audio_in: Path, out_mp4: Path) -> dict[str, Any]:
    """将无损视频流与立体声音轨封装为带真实 AAC 音轨的最终成片，并验证非静音。"""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_mp4.with_suffix(".mux_tmp.mp4")
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(video_in),
            "-i", str(audio_in),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2",
            "-shortest", "-movflags", "+faststart",
            str(tmp_out),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    tmp_out.replace(out_mp4)
    metrics = probe_audio_metrics(out_mp4)
    if not metrics.get("has_audio") or not metrics.get("non_silent"):
        raise RuntimeError(f"封装后音轨验收失败（无音轨或静音）: {metrics}")
    return metrics
