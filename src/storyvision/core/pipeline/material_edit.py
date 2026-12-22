"""素材制作：主题拍摄计划 → 检索、选片 → 有出处的剪辑交付。"""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import subprocess
import wave
from urllib.error import URLError

from pydantic import BaseModel, Field

from storyvision.adapters.assets.search import Asset, commons_search, local_assets, materialize
from storyvision.core.acceptance.quality import run_full_qc
from storyvision.core.audio import AudioDirector, ShotTiming
from storyvision.core.editors import assemble as ed
from storyvision.core.editors.subtitle import Cue, add_title_card, write_ass, write_srt


class Beat(BaseModel):
    query: str = Field(min_length=1, max_length=120)
    asset_id: str = Field(default="", max_length=16)
    caption: str = Field(default="", max_length=120)
    seconds: float = Field(default=4, ge=0.8, le=60)
    mood: str = "平静"
    source_file: str = Field(default="", max_length=180)
    start_s: float | None = Field(default=None, ge=0)
    end_s: float | None = Field(default=None, ge=0)


class EditBrief(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    beats: list[Beat] = Field(min_length=1, max_length=120)


def plan_edit(topic: str, *, planner: str = "template", style: dict | None = None,
              max_beats: int | None = None, available_media: list[dict] | None = None) -> EditBrief:
    if not topic.strip() or len(topic) > 100:
        raise ValueError("主题须为 1–100 字")
    topic = topic.strip()
    if max_beats is not None and max_beats < 2:
        raise ValueError("至少需要两份不同的可剪素材，或启用 Wikimedia 补充素材")
    default_lim = max(5, min(48, len(available_media))) if available_media else 5
    limit = min(60, max_beats or default_lim)
    if planner == "llm":
        from storyvision.core.models.llm import _chat, _extract_json, llm_settings
        kw = llm_settings()
        data = _chat([
            {"role": "system", "content": (
                '你是纪录片素材导演。只输出 JSON：{"title":"","beats":[{"query":"English stock media keywords","asset_id":"A01",'
                f'"caption":"中文短字幕","seconds":4,"mood":"平静"}}]}}。给出 2–{limit} 段, 开场/细节/收束，'
                '每段只找一种客观可见画面，关键词短而具体。不要编造素材来源。')},
            {"role": "user", "content": json.dumps({"topic": topic, "style": style,
                "available_media": available_media or [],
                "rule": "If available_media is nonempty, each beat must use one distinct asset_id from that list and a query grounded in that asset's visual description. Do not invent unseen events. Keep an opening, development and ending within the available count."},
                ensure_ascii=False)},
        ], **kw, max_tokens=1400)
        plan = EditBrief.model_validate(_extract_json(data))
        if len(plan.beats) > limit:
            # Keep the beginning and ending, rather than losing the closing beat.
            indices = [round(i * (len(plan.beats) - 1) / (limit - 1)) for i in range(limit)]
            plan.beats = [plan.beats[i] for i in indices]
        if available_media:
            choices = {row["id"]: row for row in available_media}
            used = set()
            for beat in plan.beats:
                if beat.asset_id not in choices or beat.asset_id in used:
                    remaining = [row for key, row in choices.items() if key not in used]
                    if not remaining:
                        raise ValueError("规划镜头数超过不同素材数")
                    query = _tokens(beat.query)
                    beat.asset_id = max(remaining, key=lambda row: len(query & _tokens(
                        row.get("title", "") + " " + row.get("keywords", ""))))["id"]
                used.add(beat.asset_id)
                source = choices[beat.asset_id]
                beat.query = (source.get("title") or source.get("keywords") or beat.query)[:120]
                if source.get("caption_zh"):
                    beat.caption = _short_caption(source["caption_zh"])
        return plan
    if planner != "template":
        raise ValueError("planner 应为 template 或 llm")
    tags = {"瀑布": "waterfall", "雨林": "rainforest", "海浪": "ocean wave", "海岸": "ocean coast",
            "灯塔": "lighthouse", "森林": "forest", "日出": "sunrise", "城市": "city skyline"}
    query = next((q for k, q in tags.items() if k in topic), topic)
    pace = ((style or {}).get("measured") or {}).get("median_shot_seconds")
    scale = min(1.35, max(.65, pace / 3.5)) if pace else 1.0
    if available_media:
        # Use all user-supplied clips (up to 48) so long edits (e.g. 3–10 min)
        # have full multi-character movie coverage instead of capping at 5.
        count = max(2, min(48, len(available_media)))
        if max_beats is not None:
            count = min(count, max_beats)
        base_pattern = (4.5, 3.2, 5.0, 3.8, 4.2, 5.5)
        seconds = tuple(base_pattern[i % len(base_pattern)] for i in range(count))
    else:
        seconds = (3.5, 2.25, 4.25)
    result = EditBrief(title=topic, beats=[
        Beat(query=query, seconds=max(2, round(sec * scale, 2)))
        for sec in seconds
    ])
    if max_beats is not None and len(result.beats) > max_beats:
        result.beats = [result.beats[0], result.beats[-1]]
    if available_media:
        for beat, asset in zip(result.beats, available_media):
            beat.asset_id = asset["id"]
            beat.query = (asset.get("title") or asset.get("keywords") or beat.query)[:120]
            if asset.get("caption_zh"):
                beat.caption = _short_caption(asset["caption_zh"])
    return result


def _template_caption(text: str) -> bool:
    return text.strip() == "看见细节" or bool(re.search(r"[·•]\s*(开场|回望|收束)\s*$", text))


def _short_caption(text: str) -> str:
    """Use one factual visual clause instead of a full VLM description."""
    clean = re.sub(r"\s+", "", text).strip("，。；;、 ")
    first = re.split(r"[，。；;]", clean, maxsplit=1)[0]
    if 6 <= len(first) <= 20:
        return first
    if len(clean) <= 20:
        return clean
    return clean[:19] + "…"


def _sound_theme(title: str) -> str:
    if re.search(r"瀑布|海浪|海岸|河流|waterfall|ocean", title, re.I):
        return "持续水声"
    if re.search(r"雨|rain", title, re.I):
        return "持续雨声"
    if re.search(r"森林|草原|forest|wind", title, re.I):
        return "微风"
    return ""


def _tokens(s: str) -> set[str]:
    en = set(re.findall(r"[a-z0-9]+", s.lower()))
    for q in re.findall(r"[\u3400-\u9fff]+", s):
        en.update(q[i:i+2] for i in range(len(q)-1))
        en.add(q)
    return en


def _rank(asset: Asset, beat: Beat, *, shape: float) -> float:
    q = _tokens(beat.query)
    match = len(q & _tokens(asset.title + " " + asset.keywords)) / max(1, len(q))
    fit = math.exp(-abs(math.log(asset.width / asset.height / shape))) if asset.width and asset.height else .5
    return round(4 * match + 2 * (asset.kind == "video") + fit + .4 * (asset.duration >= beat.seconds), 4)


def _scene_start(source: Path, *, duration: float, wanted: float) -> float:
    """首 24 秒低分辨率测切点，优先在一个连续素材镜头内取段。"""
    if duration <= wanted + 0.4:
        return 0.
    stop = min(duration, 24.)
    result = ed.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "info",
                     "-t", str(stop), "-i", str(source), "-an",
                     "-vf", "fps=4,scale=160:-2,select='gt(scene,0.32)',showinfo",
                     "-f", "null", "-"], timeout=45)
    cuts = [0., *[float(t) for t in re.findall(r"pts_time:([\d.]+)", result.stderr)], stop]
    windows = [(a, b) for a, b in zip(cuts, cuts[1:]) if b - a >= wanted + .15]
    if not windows:
        return 0.
    a, b = max(windows, key=lambda window: window[1] - window[0])
    return round(a + min(.55, (b - a - wanted) / 2), 3)


def _content_hash(path: Path) -> str:
    out = sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            out.update(chunk)
    return out.hexdigest()



def _has_audio_stream(path: Path) -> bool:
    try:
        return any(s.get("codec_type") == "audio" for s in ed.probe_streams(path))
    except Exception:
        return False


def _silence_wav(out: Path, seconds: float) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-t", f"{max(0.05, seconds):.3f}", "-c:a", "pcm_s16le", str(out),
    ], check=True, capture_output=True)


def _segment_audio(src: Path, kind: str, start: float, seconds: float, out: Path) -> None:
    """Extract one clip's original audio, padded/cropped to its timeline duration with micro-fades."""
    if kind == "image" or not _has_audio_stream(src):
        _silence_wav(out, seconds)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    fade_d = 0.04 if seconds >= 0.25 else 0.0
    af = f"apad=whole_dur={seconds:.3f},atrim=0:{seconds:.3f}"
    if fade_d > 0:
        fade_out_st = max(0.0, seconds - fade_d)
        af += f",afade=t=in:st=0:d={fade_d:.3f},afade=t=out:st={fade_out_st:.3f}:d={fade_d:.3f}"
    proc = subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, start):.3f}", "-i", str(src),
        "-vn", "-af", af,
        "-t", f"{seconds:.3f}", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(out),
    ], capture_output=True, text=True, errors="replace")
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size < 100:
        _silence_wav(out, seconds)


def _concat_wavs(parts: list[Path], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as dst:
        dst.setnchannels(2)
        dst.setsampwidth(2)
        dst.setframerate(48000)
        for part in parts:
            with wave.open(str(part), "rb") as src:
                dst.writeframes(src.readframes(src.getnframes()))


def _build_original_audio(rows: list[dict], workdir: Path, out: Path, voice_path: Path | None = None) -> Path:
    """No-BGM mode: keep each clip's native sound and concatenate it on the picture timeline."""
    audio_dir = workdir / "audio" / "original"
    audio_dir.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    for index, row in enumerate(rows, 1):
        part = audio_dir / f"{index:02}.wav"
        _segment_audio(Path(row["path"]), str(row["kind"]), float(row["start"]), float(row["seconds"]), part)
        parts.append(part)
    raw = audio_dir / "original_raw.wav"
    _concat_wavs(parts, raw)
    if voice_path and voice_path.is_file() and voice_path.stat().st_size > 100:
        mixed = audio_dir / "original_with_voice.wav"
        proc = subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", str(raw), "-i", str(voice_path),
            "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:normalize=0[a]",
            "-map", "[a]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(mixed),
        ], capture_output=True, text=True, errors="replace")
        if proc.returncode == 0 and mixed.is_file():
            mixed.replace(out)
            return out
    raw.replace(out)
    return out


def _build_mixed_audio(
    rows: list[dict],
    workdir: Path,
    bgm_path: str | Path,
    out: Path,
    *,
    total_dur: float,
    voice_path: Path | None = None,
    bgm_rms_db: float = -21.0,
    orig_target_rms_db: float = -18.0,
    duck_db: float = -6.5,
) -> dict:
    """Keep clip-native movie audio AND layer selected BGM with speech-band sidechain ducking."""
    import numpy as np
    from storyvision.core.audio import director as adir
    from storyvision.core.audio import synth

    sr = adir.SR
    n = max(1, int(round(total_dur * sr)))
    audio_dir = workdir / "audio" / "mix"
    audio_dir.mkdir(parents=True, exist_ok=True)

    # 1) Concatenate sample-aligned original audio from every clip
    orig_raw = audio_dir / "original_raw.wav"
    _build_original_audio(rows, workdir, orig_raw, voice_path=None)

    # 2) Gently condition movie audio (clean sub-60Hz rumble + mild dialogue compression)
    orig_cond = audio_dir / "original_cond.wav"
    proc_cond = subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", str(orig_raw),
        "-af", "highpass=f=60,acompressor=threshold=-24dB:ratio=2.8:attack=15:release=180:makeup=4dB",
        "-ac", "2", "-ar", str(sr), "-c:a", "pcm_s16le", str(orig_cond),
    ], capture_output=True, text=True, errors="replace")
    cond_src = orig_cond if (proc_cond.returncode == 0 and orig_cond.is_file()) else orig_raw

    # Speech-band sidechain detector (250–3400 Hz) so room rumble doesn't constantly pump BGM
    speech_band = audio_dir / "original_speech_band.wav"
    proc_sb = subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", str(cond_src),
        "-af", "highpass=f=250,lowpass=f=3400",
        "-ac", "2", "-ar", str(sr), "-c:a", "pcm_s16le", str(speech_band),
    ], capture_output=True, text=True, errors="replace")

    orig_a, orig_sr = synth.read_wav(cond_src)
    orig_a = adir._to_stereo(adir._resample(orig_a, orig_sr), n)
    if proc_sb.returncode == 0 and speech_band.is_file():
        sb_a, sb_sr = synth.read_wav(speech_band)
        sb_a = adir._to_stereo(adir._resample(sb_a, sb_sr), n)
    else:
        sb_a = orig_a.copy()

    # Bounded makeup gain based on active movie energy (50ms blocks above -36 dB)
    blk = max(1, sr // 20)
    n_blk = n // blk
    orig_gain_db = 0.0
    if n_blk > 0:
        mono_blk = np.mean(orig_a[: n_blk * blk], axis=1).reshape(n_blk, blk)
        blk_rms = np.sqrt(np.mean(np.square(mono_blk), axis=1))
        active_blks = blk_rms[blk_rms > 10 ** (-36.0 / 20.0)]
        if active_blks.size > 0:
            active_rms_db = adir._db(float(np.sqrt(np.mean(np.square(active_blks)))))
            orig_gain_db = float(np.clip(orig_target_rms_db - active_rms_db, 0.0, 8.0))
    orig_gain = 10 ** (orig_gain_db / 20.0)
    orig_a = orig_a * orig_gain
    sb_a = sb_a * orig_gain
    # Soft-protect peaks above -2.0 dBFS so dialogue dynamics remain natural without clipping
    orig_peak = float(np.max(np.abs(orig_a))) if orig_a.size else 0.0
    peak_cap = 10 ** (-2.0 / 20.0)
    if orig_peak > peak_cap:
        orig_a = np.tanh(orig_a / peak_cap) * peak_cap

    # 3) Optional narration track
    if voice_path and Path(voice_path).is_file() and Path(voice_path).stat().st_size > 100:
        voice_a, voice_sr = synth.read_wav(Path(voice_path))
        voice_a = adir._to_stereo(adir._resample(voice_a, voice_sr), n)
    else:
        voice_a = np.zeros((n, 2))

    # 4) Load & normalize selected BGM
    bgm_file = Path(bgm_path)
    bgm_raw, bgm_sr = adir._read_any(bgm_file)
    bgm_raw = adir._resample(bgm_raw, bgm_sr)
    if len(bgm_raw) >= n:
        bgm_a = bgm_raw[:n]
    else:
        reps = int(np.ceil(n / max(1, len(bgm_raw))))
        bgm_a = np.tile(bgm_raw, (reps, 1))[:n]
    bgm_a = adir._to_stereo(bgm_a, n)
    bgm_a = synth.fade_edge(bgm_a, fade_in=1.2, fade_out=min(2.2, max(0.4, total_dur * 0.08)))
    bgm_a = adir._to_rms(bgm_a, bgm_rms_db)

    # 5) Dialogue-aware sidechain ducking driven by speech-band original audio (+ narration)
    detector = sb_a + voice_a
    step = max(1, sr // 1000)
    frames = (n + step - 1) // step
    mono_det = np.mean(np.abs(detector), axis=1)
    mono_det = np.pad(mono_det, (0, frames * step - n))
    det_level = np.sqrt(np.mean(np.square(mono_det.reshape(frames, step)), axis=1))
    thr_lo = 10 ** (-30.0 / 20.0)
    thr_hi = 10 ** (-16.0 / 20.0)
    act = np.clip((det_level - thr_lo) / max(1e-7, thr_hi - thr_lo), 0.0, 1.0)
    att = 1.0 - math.exp(-1.0 / 35.0)
    rel = 1.0 - math.exp(-1.0 / 420.0)
    env = np.empty(frames)
    cur = 0.0
    for i in range(frames):
        t = act[i]
        cur += (att if t > cur else rel) * (t - cur)
        env[i] = cur
    depth = 10 ** (duck_db / 20.0)
    gain_grid = 1.0 - (1.0 - depth) * env
    idx = np.arange(n) / step
    lo = np.minimum(frames - 1, idx.astype(np.int64))
    hi = np.minimum(frames - 1, lo + 1)
    frac = np.clip(idx - lo, 0.0, 1.0)
    duck_gain = gain_grid[lo] * (1.0 - frac) + gain_grid[hi] * frac

    bgm_ducked = bgm_a * duck_gain[:, None]
    mix = orig_a + bgm_ducked + voice_a

    # Final peak protection (-1.5 dBFS)
    mix_peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    mix_cap = 10 ** (-1.5 / 20.0)
    if mix_peak > mix_cap:
        mix *= mix_cap / mix_peak

    synth.write_wav(audio_dir / "original_leveled.wav", orig_a)
    synth.write_wav(audio_dir / "bgm_ducked.wav", bgm_ducked)
    out.parent.mkdir(parents=True, exist_ok=True)
    synth.write_wav(out, mix)

    over = int(np.sum(np.abs(mix) >= 0.999))
    active_ratio = float(np.mean(env > 0.15)) if env.size else 0.0
    return {
        "output": str(out),
        "duration": round(total_dur, 3),
        "sample_rate": sr,
        "audio_mode": "mix",
        "bgm_filename": bgm_file.name,
        "native_audio_policy": "mixed_with_bgm",
        "stems": {
            "original": {
                "rms_db": round(adir._db(adir._rms(orig_a)), 2),
                "peak_db": round(adir._peak_db(orig_a), 2),
                "makeup_gain_db": round(orig_gain_db, 2),
            },
            "music": {
                "rms_db": round(adir._db(adir._rms(bgm_ducked)), 2),
                "peak_db": round(adir._peak_db(bgm_ducked), 2),
                "base_rms_db": bgm_rms_db,
            },
            "voice": {
                "rms_db": round(adir._db(adir._rms(voice_a)), 2),
                "peak_db": round(adir._peak_db(voice_a), 2),
            },
            "mix": {
                "rms_db": round(adir._db(adir._rms(mix)), 2),
                "peak_db": round(adir._peak_db(mix), 2),
            },
        },
        "ducking": {
            "depth_db": duck_db,
            "min_gain_db": round(adir._db(float(np.min(duck_gain))), 2),
            "mean_gain_db": round(adir._db(float(np.mean(duck_gain))), 2),
            "active_ratio": round(active_ratio, 3),
        },
        "clipping_samples": over,
        "music": [
            {
                "index": 0,
                "start": 0.0,
                "end": round(total_dur, 3),
                "source": f"user:{bgm_file}",
                "synth": False,
                "gain_db": 0.0,
            }
        ],
        "notes": [
            "同时保留电影原声与所选配乐；原声经低切与轻度人声压缩电平均衡，配乐按人声频段自动侧链闪避"
        ],
    }

def edit_material(brief: EditBrief, workdir: Path, *, local: Path | None = None,
                  own: bool = False, commons: bool = True, width: int = 480, height: int = 864,
                  voice: bool = False, reference_style: dict | None = None,
                  extra_assets: list[Asset] | None = None,
                  audio_mode: str = "auto", bgm_path: str = "",
                  dewatermark: bool = True, progress_cb=None) -> dict:
    audio_mode = (audio_mode or "auto").strip().lower()
    if audio_mode not in {"auto", "track", "original", "mix"}:
        raise ValueError("audio_mode 应为 auto / track / original / mix")
    local_files = local_assets(local, own=own) if local else []
    extras = list(extra_assets or [])
    if not commons and not local_files and not extras:
        raise ValueError("需选择本地素材、已下载片段或 Wikimedia")
    workdir = workdir.resolve()
    if local and workdir.is_relative_to(local.resolve()):
        raise ValueError("输出目录应放在素材库之外")
    media = workdir / "segments"
    media.mkdir(parents=True, exist_ok=True)
    (workdir / "brief.json").write_text(brief.model_dump_json(indent=2), "utf-8")
    files = local_files + extras
    named_files = {f"A{i:02}": asset for i, asset in enumerate(local_files, 1)}
    named_files.update({f"X{i:02}": asset for i, asset in enumerate(extras, 1)})
    playlist, selected, cues, timings, issues = [], [], [], [], []
    audio_sources: list[dict] = []
    queries: dict[tuple[str, str], list[Asset]] = {}
    seen = set()
    cursor = 0.
    for n, beat in enumerate(brief.beats, 1):
        if callable(progress_cb):
            try:
                pct = 15 + int((n - 1) / max(1, len(brief.beats)) * 55)
                progress_cb(pct, f"正在去水印、参考调色与归一化第 {n}/{len(brief.beats)} 段…")
            except Exception:
                pass
        contenders = []
        for kind in ("video", "image"):
            pool = [a for a in files if a.kind == kind]
            if beat.source_file:
                pool = [a for a in pool if a.path and a.path.name == beat.source_file]
            elif beat.asset_id:
                assigned = named_files.get(beat.asset_id)
                pool = [assigned] if assigned and assigned.kind == kind else []
            key = (beat.query, kind)
            if commons and not beat.source_file and key not in queries:
                try:
                    queries[key] = commons_search(beat.query, kind=kind)
                except (ValueError, OSError, URLError) as e:
                    queries[key] = []
                    issues.append(f"{beat.query}: {e}")
            if not beat.source_file:
                pool += queries.get(key, [])
            if beat.source_file:
                distinct = list(pool)
            else:
                distinct = [a for a in pool if str(a.path or a.url) not in seen]
            ordered = sorted(distinct, key=lambda a: _rank(a, beat, shape=width/height), reverse=True)
            contenders.extend({"title": a.title, "rank": _rank(a, beat, shape=width/height),
                               "source": a.page or str(a.path), "license": a.license}
                              for a in ordered[:8])
            accepted = False
            for asset in ordered[:8]:
                try:
                    path = materialize(asset, workdir / "media_cache")
                    if not any(s.get("codec_type") == "video" and s.get("width", 0) >= 120
                               and s.get("height", 0) >= 120 for s in ed.probe_streams(path)):
                        raise ValueError("不可解码或分辨率过低")
                    dur = ed.probe_duration(path)
                    if kind == "video" and (not math.isfinite(dur) or dur < 0.8):
                        raise ValueError("视频过短")
                    if kind == "video" and beat.start_s is not None:
                        start = max(0.0, min(float(beat.start_s), max(0.0, dur - 0.5)))
                        end_req = float(beat.end_s) if beat.end_s is not None else (start + beat.seconds)
                        used = max(0.5, min(dur - start, max(0.5, end_req - start)))
                    else:
                        used = min(dur, beat.seconds) if kind == "video" else beat.seconds
                        start = _scene_start(path, duration=dur, wanted=used) if kind == "video" else 0.
                        if kind == "video":
                            # Never overshoot source clip end -> eliminates tpad tail freeze frames!
                            used = max(0.8, min(used, max(0.8, dur - start - 0.08)))
                    src_for_norm = path
                    dw_report = {"applied": False, "regions": [], "edge_crop": False, "reason": "skipped"}
                    # 所有搜到/获取的外部视频素材必须先去水印再使用；开启 dewatermark 时本地视频亦自动检测静态角标水印
                    is_external_source = asset.provider != "local"
                    if kind == "video" and (dewatermark or is_external_source):
                        from storyvision.core.editors.dewatermark import dewatermark_video
                        dw_cache = workdir / "dewatermarked" / f"{n:02}_{path.stem[:32]}.mp4"
                        dw_report = dewatermark_video(
                            path, dw_cache,
                            platform=f"{asset.provider} {asset.page or ''}",
                            force_edge_clean=is_external_source,
                        )
                        if dw_cache.is_file():
                            src_for_norm = dw_cache
                    segment = media / f"{n:02}.mp4"
                    ed.normalize_clip(src_for_norm, segment, duration=used, width=width, height=height,
                                      fps=24, is_image=kind == "image", start=start, grade="documentary",
                                      reference_style=reference_style)
                    seconds = ed.probe_duration(segment)
                    row = asdict(asset)
                    row.pop("path")
                    dw_prefix = "已去水印/" if dw_report.get("applied") else ""
                    row.update(index=n, query=beat.query, asset_id=beat.asset_id,
                               source_sha256=_content_hash(path),
                               dewatermark=dw_report,
                               start_in_source=round(start, 3), end_in_source=round(start + used, 3),
                               timeline_in=round(cursor, 3), timeline_out=round(cursor + seconds, 3),
                               transform=dw_prefix + ("手调入出点/重构/重编码/" if beat.start_s is not None else "裁切/重构/重编码/") + (
                                   "保留原声" if audio_mode == "original" else (
                                       "保留原声+混音配乐" if audio_mode == "mix" else "替换原声")),
                               candidates=contenders,
                               local_name=asset.path.name if asset.path else None)
                    selected.append(row)
                    if not beat.source_file:
                        seen.add(str(asset.path or asset.url))
                    playlist.append(segment)
                    audio_sources.append({"path": path, "kind": kind, "start": start, "seconds": seconds})
                    if beat.caption.strip() and not _template_caption(beat.caption):
                        cues.append(Cue(cursor + .05, cursor + seconds - .05, beat.caption))
                    timings.append(ShotTiming(shot_id=f"M{n:02}", start=cursor, dur=seconds,
                                              emotion=beat.mood, audio_text=_sound_theme(brief.title),
                                              transition_in="cut", ambience_group="material"))
                    cursor += seconds
                    accepted = True
                    break
                except (RuntimeError, ValueError, OSError, URLError) as e:
                    issues.append(f"{asset.title}: {e}")
            if accepted:
                break
        if not accepted:
            raise RuntimeError(f"第 {n} 段「{beat.query}」没有足够的不重复可用素材：{'; '.join(issues[-4:])}")
    # 保留逐镜候选与署名；所有素材均通过白名单或用户自有声明。
    def dump(name: str, data: dict) -> None:
        (workdir / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")

    dump("edl.json", {"title": brief.title, "timeline": selected, "search_notes": issues,
                      "reference_style": reference_style,
                      "audio": {"mode": audio_mode, "bgm": Path(bgm_path).name if bgm_path else ""}})
    credits = ["素材署名 · 已剪辑" + (
        "（保留视频原声，不配乐）" if audio_mode == "original" else (
            "（保留电影原声 + 混音配乐）" if audio_mode == "mix" else "并重新配乐")), ""]
    for a in selected:
        credits += [f"{a['index']}. {a['title']} — {a['author'] or '未提供署名'}",
                    f"   {a['license']} {a['license_url']}".rstrip(),
                    f"   {a['page']}".rstrip()]
    (workdir / "credits.txt").write_text("\n".join(credits) + "\n", "utf-8")
    if callable(progress_cb):
        try:
            progress_cb(75, f"正在拼接 {len(playlist)} 段画面与混音配乐…")
        except Exception:
            pass
    from storyvision.core.acceptance.technical import concat_clips
    video = concat_clips(playlist, workdir / "picture.mp4")
    voice_tracks = []
    if voice:
        from storyvision.plugins.tts_edge import EdgeTTSBackend
        for n, cue in enumerate(cues, 1):
            audio = EdgeTTSBackend().synthesize(cue.text, media / f"{n:02}.mp3", voice_hint="旁白")
            if not audio.get("path"):
                raise RuntimeError(f"第 {n} 镜配音失败：{audio.get('error')}")
            if ed.probe_duration(audio["path"]) > cue.end - cue.start + .1:
                raise RuntimeError(f"第 {n} 镜配音超出显示区间，请增加该镜时长或缩短字幕")
            voice_tracks.append((Path(audio["path"]), cue.start))
    narration = ed.place_audio_tracks(voice_tracks, workdir / "voice.wav", total_dur=cursor)
    audio = workdir / "mix.wav"
    loudnorm = True
    if audio_mode == "original":
        # No BGM: keep the selected clips' own audio (and optional narration) sample-aligned.
        _build_original_audio(audio_sources, workdir, audio, narration if voice else None)
        mix = {"mode": "original", "source": "clip-native-audio", "output": str(audio)}
        dump("mix.json", mix)
        loudnorm = False
    elif audio_mode == "mix":
        if not (bgm_path and Path(bgm_path).is_file()):
            raise ValueError("所选配乐文件不存在，请重新搜索并选用")
        mix = _build_mixed_audio(
            audio_sources, workdir, bgm_path, audio,
            total_dur=cursor,
            voice_path=narration if voice else None,
            bgm_rms_db=-21.0 if not voice else -23.0,
        )
        dump("mix.json", mix)
    elif audio_mode == "track":
        if not (bgm_path and Path(bgm_path).is_file()):
            raise ValueError("所选配乐文件不存在，请重新搜索并选用")
        audio_dir = AudioDirector(workdir, bgm_path=bgm_path, allow_synth_music=False,
                                  music_rms_db=-15.0 if not voice else -18.0,
                                  ambience_rms_db=-48.0, sfx_peak_db=-26.0)
        plan = audio_dir.plan(timings)
        plan.clamp(cursor)
        mix = audio_dir.render(plan, narration, audio)
        mix.update(audio_mode="track", bgm_filename=Path(bgm_path).name)
        dump("mix.json", mix)
    else:
        audio_dir = AudioDirector(workdir, allow_synth_music=False, ambience_rms_db=-23.)
        plan = audio_dir.plan(timings)
        plan.clamp(cursor)
        mix = audio_dir.render(plan, narration, audio)
        mix["audio_mode"] = "auto"
        dump("mix.json", mix)
    title_only = not cues
    ass = write_ass(cues, workdir / "subtitle.ass", width=width, height=height)
    if title_only:
        sec = min(1.9, cursor - .3)
        add_title_card(ass, brief.title, width=width, height=height, dur=sec)
        cues = [Cue(.22, .22+sec, brief.title)]
    write_srt(cues, workdir / "subtitle.srt")
    if callable(progress_cb):
        try:
            progress_cb(88, "正在封装成片、烧录字幕与技术质检…")
        except Exception:
            pass
    final = ed.mux_final(video, audio, ass, workdir / "material-edit.mp4", loudnorm=loudnorm)
    qc = run_full_qc(final, ass=ass)
    qc.write(workdir / "qc.json", workdir / "qc.md")
    rep = {"title": brief.title, "final": str(final), "qc": "PASS" if qc.ok else "FAIL",
           "shots": len(selected), "duration_s": ed.probe_duration(final),
           "edl": "edl.json", "credits": "credits.txt", "subtitle": "subtitle.srt",
           "audio_mode": audio_mode,
           "bm": Path(bgm_path).name if (audio_mode in {"track", "mix"} and bgm_path) else "",
           "publish_ready": qc.ok, "content_review": "needs_review", "published": False}
    dump("report.json", rep)
    dump("manifest.json", {"files": {key: _content_hash(workdir / key) for key in (
        final.name, "subtitle.srt", "edl.json", "credits.txt", "qc.json", "report.json")}})
    return rep
