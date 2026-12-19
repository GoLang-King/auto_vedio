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
    seconds: float = Field(default=4, ge=0.8, le=30)
    mood: str = "平静"
    source_file: str = Field(default="", max_length=180)
    start_s: float | None = Field(default=None, ge=0)
    end_s: float | None = Field(default=None, ge=0)


class EditBrief(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    beats: list[Beat] = Field(min_length=1, max_length=12)


def plan_edit(topic: str, *, planner: str = "template", style: dict | None = None,
              max_beats: int | None = None, available_media: list[dict] | None = None) -> EditBrief:
    if not topic.strip() or len(topic) > 100:
        raise ValueError("主题须为 1–100 字")
    topic = topic.strip()
    if max_beats is not None and max_beats < 2:
        raise ValueError("至少需要两份不同的可剪素材，或启用 Wikimedia 补充素材")
    limit = min(5, max_beats or 5)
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
        # One beat per user-supplied clip, up to five, so downloaded movie clips
        # and local libraries are actually used instead of a fixed three-beat plan.
        count = max(2, min(5, len(available_media)))
        if max_beats is not None:
            count = min(count, max_beats)
        seconds_by_count = {
            1: (3.5,), 2: (3.5, 4.0), 3: (3.5, 2.25, 4.25),
            4: (3.5, 2.25, 3.0, 4.25), 5: (3.5, 2.25, 2.5, 3.0, 4.25),
        }
        seconds = seconds_by_count.get(count, (3.5, 2.25, 4.25))[:count]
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
    """Extract one clip's original audio, padded/cropped to its timeline duration."""
    if kind == "image" or not _has_audio_stream(src):
        _silence_wav(out, seconds)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, start):.3f}", "-i", str(src),
        "-vn", "-af", f"apad=whole_dur={seconds:.3f},atrim=0:{seconds:.3f}",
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

def edit_material(brief: EditBrief, workdir: Path, *, local: Path | None = None,
                  own: bool = False, commons: bool = True, width: int = 480, height: int = 864,
                  voice: bool = False, reference_style: dict | None = None,
                  extra_assets: list[Asset] | None = None,
                  audio_mode: str = "auto", bgm_path: str = "",
                  dewatermark: bool = True) -> dict:
    audio_mode = (audio_mode or "auto").strip().lower()
    if audio_mode not in {"auto", "track", "original"}:
        raise ValueError("audio_mode 应为 auto / track / original")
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
                                   "保留原声" if audio_mode == "original" else "替换原声"),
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
    credits = ["素材署名 · 已剪辑" + ("（保留视频原声，不配乐）" if audio_mode == "original" else "并重新配乐"), ""]
    for a in selected:
        credits += [f"{a['index']}. {a['title']} — {a['author'] or '未提供署名'}",
                    f"   {a['license']} {a['license_url']}".rstrip(),
                    f"   {a['page']}".rstrip()]
    (workdir / "credits.txt").write_text("\n".join(credits) + "\n", "utf-8")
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
    elif audio_mode == "track":
        if not (bgm_path and Path(bgm_path).is_file()):
            raise ValueError("所选配乐文件不存在，请重新搜索并选用")
        audio_dir = AudioDirector(workdir, bgm_path=bgm_path, allow_synth_music=False,
                                  music_rms_db=-18.0, ambience_rms_db=-42.0, sfx_peak_db=-22.0)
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
    final = ed.mux_final(video, audio, ass, workdir / "material-edit.mp4", loudnorm=loudnorm)
    qc = run_full_qc(final, ass=ass)
    qc.write(workdir / "qc.json", workdir / "qc.md")
    rep = {"title": brief.title, "final": str(final), "qc": "PASS" if qc.ok else "FAIL",
           "shots": len(selected), "duration_s": ed.probe_duration(final),
           "edl": "edl.json", "credits": "credits.txt", "subtitle": "subtitle.srt",
           "audio_mode": audio_mode,
           "bm": Path(bgm_path).name if (audio_mode == "track" and bgm_path) else "",
           "publish_ready": qc.ok, "content_review": "needs_review", "published": False}
    dump("report.json", rep)
    dump("manifest.json", {"files": {key: _content_hash(workdir / key) for key in (
        final.name, "subtitle.srt", "edl.json", "credits.txt", "qc.json", "report.json")}})
    return rep
