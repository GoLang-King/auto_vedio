"""自动剪辑：归一化 → 转场串联 → 音频混合 → 字幕烧录 → 成片。

自动模式由实际音频辅助定时；显式目标按整数帧分配。转场按镜头卡 transition 字段执行，
至少支持 cut / fade / dissolve 三种，不允许整片同一转场。
"""

from __future__ import annotations

import json
import math
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# Legacy "dissolve" is editorial crossfade, not FFmpeg's stochastic pixel dissolve.
XFADE_MAP = {"fade": "fadeblack", "dissolve": "fade", "crossfade": "fade"}
XFADE_DUR = {"cut": 0., "fade": .32, "dissolve": .4, "crossfade": .4}

_NVENC_OK: bool | None = None


def nvenc_available() -> bool:
    """Detect whether NVIDIA NVENC hardware H.264 encoder is usable."""
    global _NVENC_OK
    if os.environ.get("STORYVISION_DISABLE_NVENC", "").lower() in {"1", "true", "yes"}:
        return False
    if _NVENC_OK is not None:
        return _NVENC_OK
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi",
             "-i", "color=c=black:s=256x256:d=0.2:r=24",
             "-c:v", "h264_nvenc", "-preset", "p4", "-f", "null", "-"],
            capture_output=True, timeout=10,
        )
        _NVENC_OK = r.returncode == 0
    except Exception:
        _NVENC_OK = False
    return _NVENC_OK


def video_encode_args(*, crf: int = 18, preset: str = "fast", width: int = 0, height: int = 0) -> list[str]:
    """Return fast high-quality H.264 encode flags (NVENC on RTX GPU, fast x264 fallback)."""
    if nvenc_available() and (not width or width >= 256) and (not height or height >= 256):
        cq = max(14, min(28, int(crf) + 2))
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", str(cq), "-b:v", "0", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]


def picture_timeline(durations: list[float], transitions: list[str], fps: int) -> tuple[list[float], list[float], float]:
    """Shared frame-accurate transition boundaries for video, audio and captions."""
    if not durations or len(transitions) != len(durations) - 1 or fps < 1:
        raise ValueError("无效时间线")
    sizes = [max(2, round(d * fps)) for d in durations]
    overlaps = [min(round(XFADE_DUR.get(t, 0.) * fps), sizes[i] // 3, sizes[i+1] // 3)
                for i, t in enumerate(transitions)]
    starts = [0]
    for count, overlap in zip(sizes, overlaps):
        starts.append(starts[-1] + count - overlap)
    return [x/fps for x in starts], [x/fps for x in overlaps], (starts[-1] + sizes[-1])/fps


def fit_picture_duration(weights: list[float], speech: list[float], transitions: list[str],
                         target: float, fps: int) -> list[float]:
    """Allocate a fixed running time in integer frames, including transition overlap."""
    if fps < 1 or not weights or len(speech) != len(weights) or len(transitions) != len(weights) - 1:
        raise ValueError("无效目标时间线")
    if not math.isfinite(target) or target <= 0 or any(
        not math.isfinite(x) or x < 0 for x in weights + speech
    ):
        raise ValueError("目标时长、镜长和语音时长必须是有效数字")
    edges = [round(XFADE_DUR.get(t, 0.) * fps) for t in transitions]
    sizes = [max(2 * fps, 3 * max(before, after),
                 math.ceil((voice + .18) * fps) + after if voice else 0)
             for voice, before, after in zip(speech, [0, *edges], [*edges, 0])]
    ceiling = 12 * fps
    remaining = round(target * fps) + sum(edges) - sum(sizes)
    if remaining < 0 or max(sizes) > ceiling or remaining > sum(ceiling - n for n in sizes):
        raise ValueError(f"无法在 {target:g} 秒内安排所选镜头、完整语音和转场；请缩短台词或调整镜头数量")

    # Distribute remaining frames with capped weighted quotas. When all
    # remaining quotas round down, give one frame to the largest quota.
    while remaining:
        active = [i for i, n in enumerate(sizes) if n < ceiling]
        total_weight = sum(max(1., weights[i]) for i in active)
        quotas = {i: remaining * max(1., weights[i]) / total_weight for i in active}
        added = 0
        for i, quota in quotas.items():
            count = min(ceiling - sizes[i], int(quota), remaining - added)
            sizes[i] += count
            added += count
        if not added:
            sizes[max(quotas, key=quotas.__getitem__)] += 1
            added = 1
        remaining -= added
    return [n / fps for n in sizes]


def speech_origins(starts: list[float], regions: list[tuple[float, float] | None],
                   eligible: list[bool]) -> list[float]:
    """Pull off-screen narration slightly ahead of a cut only into available silence,
    and strictly prevent any speech track from overlapping the previous shot's voice."""
    result = starts.copy()
    last_end = 0.
    for i, region in enumerate(regions):
        if region is None:
            continue
        first, last = region
        if i and eligible[i]:
            result[i] = min(starts[i], max(0., starts[i] - .42, last_end + .14 - first))
        # Strict non-overlap guard: if previous speech spilled past starts[i] (e.g. across a crossfade),
        # push this clip's audio origin forward so two voices never talk over each other!
        if i and result[i] + first < last_end + 0.08:
            result[i] = round(last_end + 0.08 - first, 3)
        last_end = result[i] + last
    return result



def dialogue_safe_timeline(durations: list[float], transitions: list[str], fps: int,
                           regions: list[tuple[float, float] | None],
                           narration_only: list[bool], *, fixed_duration: bool = False):
    """Prefer a hard cut to moving a visible speaker's dialogue after picture lock."""
    if len(regions) != len(durations) or len(narration_only) != len(durations):
        raise ValueError("音画时间线镜头数量不一致")
    resolved = transitions.copy()
    for _ in range(len(resolved) + 1):
        starts, overlaps, total = picture_timeline(durations, resolved, fps)
        origins = speech_origins(starts, regions, narration_only)
        unsafe = [i for i, r in enumerate(regions) if r is not None and not narration_only[i]
                  and (abs(origins[i] - starts[i]) > .001
                       or r[1] > round(durations[i] * fps) / fps + .001)]
        if not unsafe:
            return resolved, starts, overlaps, total, origins
        edges = {j for i in unsafe for j in range(i) if overlaps[j] > 0}
        if not edges or fixed_duration:
            raise ValueError(f"对白不能在所属镜头原位完整播放（镜头序号 {unsafe[0] + 1}）；请延长镜头或调整转场")
        resolved[max(edges)] = "cut"
    raise RuntimeError("无法安排对白时间线")

def run(cmd: list[str], *, timeout: int = 1800) -> subprocess.CompletedProcess:
    """执行 ffmpeg/ffprobe，失败时带上 stderr 抛错。"""
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"命令失败({p.returncode}): {' '.join(cmd[:6])}...\n{p.stderr[-1500:]}")
    return p


def probe_duration(path: str | Path) -> float:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, timeout=60, errors="replace",
    )
    try:
        return float(p.stdout.strip())
    except ValueError:
        return 0.0


def probe_streams(path: str | Path) -> list[dict]:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=60, errors="replace",
    )
    try:
        return json.loads(p.stdout).get("streams", [])
    except json.JSONDecodeError:
        return []


def anchor_time_scale(src_seconds: float, seconds: float, fps: int) -> float | None:
    """Resample a small native frame-count overshoot without trimming the endpoints."""
    src_frames, dst_frames = round(src_seconds * fps), round(seconds * fps)
    if dst_frames < 2 or src_frames <= dst_frames or (src_frames - dst_frames) / dst_frames > .08:
        return None
    return (dst_frames - 1) / (src_frames - 1)


def normalize_clip(
    src: str | Path,
    dst: Path,
    *,
    width: int,
    height: int,
    fps: int,
    duration: float,
    is_image: bool = False,
    motion: str = "zoom_in",
    start: float = 0.,
    grade: str = "",
    reference_style: dict | None = None,
    preserve_anchors: bool = False,
) -> Path:
    """把任意素材归一成统一分辨率/帧率/时长的片段。

    静帧走 zoompan 做缓推/缓拉，让画面有运动感而不是死画面。
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    frames = max(2, int(round(duration * fps)))
    vf_base = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},setsar=1"
    )
    if grade not in {"", "subtle", "documentary"}:
        raise ValueError("未知调色预设")
    finish = {"": "", "subtle": ",eq=saturation=0.94:contrast=1.025",
              "documentary": ",eq=saturation=0.88:contrast=1.015"}[grade]
    if reference_style:
        from storyvision.core.director.reference import finish_filter
        if matched := finish_filter(reference_style):
            finish = "," + matched
    if is_image:
        # 2.5D ComfyUI-inspired cinematic camera motion on an oversampled canvas
        # (smooth zoom / pan / vertical drift + subtle vignette to eliminate static feel)
        big_w, big_h = width * 2, height * 2
        dur_frames = max(1, frames - 1)
        zexpr = {
            "zoom_in": f"1.0+0.12*on/{dur_frames}",
            "zoom_out": f"1.12-0.12*on/{dur_frames}",
            "pan_left": "1.10",
            "pan_right": "1.10",
            "drift": f"1.04+0.05*sin(on*PI/{dur_frames})",
            "hold": f"1.0+0.04*on/{dur_frames}",
        }.get(motion, f"1.0+0.08*on/{dur_frames}")
        xexpr = {
            "pan_left": f"(iw-iw/zoom)*(1-on/{dur_frames})",
            "pan_right": f"(iw-iw/zoom)*(on/{dur_frames})",
            "drift": f"(iw-iw/zoom)*0.5+sin(on*PI/{dur_frames})*14",
        }.get(motion, "iw/2-(iw/zoom/2)")
        yexpr = {
            "drift": f"(ih-ih/zoom)*0.5+cos(on*PI/{dur_frames})*10",
        }.get(motion, "ih/2-(ih/zoom/2)")
        vf = (
            f"scale={big_w}:{big_h}:force_original_aspect_ratio=increase,"
            f"crop={big_w}:{big_h},"
            f"zoompan=z='{zexpr}':x='{xexpr}':y='{yexpr}':d={frames}:s={width}x{height}:fps={fps},"
            f"vignette=PI/6,setsar=1,format=yuv420p"
        )
        vargs = video_encode_args(crf=18, preset="fast", width=width, height=height)
        cmd = [
            "ffmpeg", "-y", "-loop", "1", "-i", str(src),
            "-vf", vf + finish, "-t", f"{duration:.3f}", "-r", str(fps),
            *vargs, "-an", str(dst),
        ]
    else:
        # 避免把 4.8s 的真动态镜头尾部 2.3s 冻成死图：若源视频略短于目标时长（1.0–1.8×），
        # 用平滑慢放 setpts 让画面自然运动铺满全镜，仅在极端不足时做极短尾帧缓冲。
        src_dur = max(0.0, probe_duration(src) - start)
        anchor_scale = anchor_time_scale(src_dur, duration, fps) if preserve_anchors and start == 0 else None
        if anchor_scale is not None:
            vf = (f"{vf_base},setpts={anchor_scale:.10f}*(PTS-STARTPTS),"
                  f"fps={fps}:start_time=0:round=near,tpad=stop_mode=clone:stop=-1,format=yuv420p")
        elif 0.5 < src_dur < duration - 0.08 and (duration / src_dur) <= 1.85:
            slow_ratio = min(1.85, (duration + 0.04) / src_dur)
            vf = f"{vf_base},setpts={slow_ratio:.5f}*PTS,fps={fps},tpad=stop_mode=clone:stop=-1,format=yuv420p"
        else:
            vf = f"{vf_base},fps={fps},tpad=stop_mode=clone:stop=-1,format=yuv420p"
        vargs = video_encode_args(crf=18, preset="fast", width=width, height=height)
        cmd = [
            "ffmpeg", "-y", "-ss", f"{start:.3f}", "-i", str(src),
            "-vf", vf + finish,
            *(["-frames:v", str(frames)] if anchor_scale is not None else ["-t", f"{duration:.3f}"]),
            "-r", str(fps), *vargs, "-an", str(dst),
        ]
    try:
        run(cmd)
    except RuntimeError:
        if "h264_nvenc" in cmd:
            fallback = [x for x in cmd if x not in {"-rc", "vbr", "-cq", "-b:v", "0"}]
            # Clean CPU x264 retry
            idx = cmd.index("-c:v")
            cmd_cpu = cmd[:idx] + ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-an", str(dst)]
            run(cmd_cpu)
        else:
            raise
    return dst


def _concat_single_pass(
    clips: list[Path],
    transitions: list[str],
    out: Path,
    *,
    fps: int,
    crf: int = 18,
) -> Path:
    starts, overlaps, total = picture_timeline([probe_duration(c) for c in clips], transitions, fps)
    parts = [f"[{i}:v]fps={fps},format=yuv444p,settb=1/{fps},setpts=N[v{i}]" for i in range(len(clips))]
    cur = "v0"
    for k, td in enumerate(overlaps):
        name = f"x{k}"
        edge = f"[{cur}][v{k+1}]"
        if td:
            filt = f"xfade=transition={XFADE_MAP[transitions[k]]}:duration={td:.6f}:offset={starts[k+1]:.6f}"
        else:
            filt = "concat=n=2:v=1:a=0"
        parts.append(f"{edge}{filt},settb=1/{fps},setpts=N[{name}]")
        cur = name
    inputs = [arg for c in clips for arg in ("-i", str(c))]
    vargs = video_encode_args(crf=crf, preset="fast")
    cmd = ["ffmpeg", "-y", "-filter_complex_threads", "2", *inputs,
           "-filter_complex", ";".join(parts), "-map", f"[{cur}]",
           "-frames:v", str(round(total*fps)), *vargs, "-an", str(out)]
    try:
        run(cmd)
    except RuntimeError:
        if "h264_nvenc" in cmd:
            run(["ffmpeg", "-y", "-filter_complex_threads", "2", *inputs,
                 "-filter_complex", ";".join(parts), "-map", f"[{cur}]",
                 "-frames:v", str(round(total*fps)), "-pix_fmt", "yuv420p", "-c:v", "libx264",
                 "-preset", "fast", "-crf", str(crf), "-an", str(out)])
        else:
            raise
    return out


def concat_with_transitions(
    clips: list[Path],
    transitions: list[str],
    out: Path,
    *,
    fps: int,
    crf: int = 18,
) -> Path:
    """Join normalized picture-only clips with genuine cuts or crossfades.

    For long-form timelines (>16 clips, e.g. 10-15 min films with 100+ shots),
    uses chunked hierarchical concatenation to keep FFmpeg memory & file-descriptor
    usage bounded while preserving exact transition frames across chunk boundaries.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    if len(clips) == 1 and not transitions:
        run(["ffmpeg", "-y", "-i", str(clips[0]), "-map", "0:v:0", "-c:v", "copy", "-an", str(out)])
        return out
    chunk_size = 14
    if len(clips) <= chunk_size + 2:
        return _concat_single_pass(clips, transitions, out, fps=fps, crf=crf)

    chunk_dir = out.parent / f"_concat_chunks_{out.stem}"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunk_paths: list[Path] = []
    chunk_transitions: list[str] = []
    idx = 0
    batch_no = 0
    while idx < len(clips):
        end = min(len(clips), idx + chunk_size)
        sub_clips = clips[idx:end]
        sub_trans = transitions[idx:end - 1]
        c_out = chunk_dir / f"chunk_{batch_no:03d}.mp4"
        if len(sub_clips) == 1:
            chunk_paths.append(sub_clips[0])
        else:
            _concat_single_pass(sub_clips, sub_trans, c_out, fps=fps, crf=max(15, crf - 1))
            chunk_paths.append(c_out)
        if end < len(clips):
            chunk_transitions.append(transitions[end - 1])
        idx = end
        batch_no += 1
    try:
        return concat_with_transitions(chunk_paths, chunk_transitions, out, fps=fps, crf=crf)
    finally:
        import shutil
        shutil.rmtree(chunk_dir, ignore_errors=True)


@dataclass
class AudioItem:
    path: Path
    start: float = 0.0        # 在本镜内相对起点
    gain_db: float = 0.0
    label: str = ""


@dataclass
class ShotAudio:
    """一个镜头的全部音频元素。"""

    items: list[AudioItem] = field(default_factory=list)

    def total(self) -> float:
        return max((i.start + probe_duration(i.path) for i in self.items), default=0.)


def mix_shot_audio(shot: ShotAudio, out: Path, *, total_dur: float,
                   tempo: float = 1.0) -> Path:
    """把一镜的旁白/对白/环境音混成单轨 wav。

    tempo > 1 时整体加速（atempo），用于音频略长于镜头时长时保持同步。
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    valid = [i for i in shot.items if Path(i.path).exists()]
    if not valid:
        run([
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"anullsrc=r=48000:cl=stereo:d={total_dur:.3f}",
            "-c:a", "pcm_s16le", str(out),
        ])
        return out

    inputs: list[str] = []
    chains: list[str] = []
    for idx, it in enumerate(valid):
        inputs += ["-i", str(it.path)]
        # 起点也按 tempo 缩放，保持内部相对时序
        ms = int(it.start / tempo * 1000)
        chains.append(
            f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
            f"atempo={tempo:.4f},volume={it.gain_db}dB,adelay={ms}|{ms}[a{idx}]"
        )
    silence_idx = len(valid)
    inputs += ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={total_dur:.3f}"]
    mix_in = "".join(f"[a{i}]" for i in range(len(valid))) + f"[{silence_idx}:a]"
    # duration=longest：铺满整镜，不能取首轨长度否则会截断后续台词
    chains.append(f"{mix_in}amix=inputs={len(valid) + 1}:normalize=0:duration=longest[out]")
    cmd = [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", ";".join(chains),
        "-map", "[out]", "-t", f"{total_dur:.3f}",
        "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out),
    ]
    run(cmd)
    return out


def place_audio_tracks(tracks: list[tuple[Path, float]], out: Path, *, total_dur: float) -> Path:
    """把每镜混好的音轨按全局起点拼成完整音轨（长片 >20 镜时自动分批混音避免爆句柄）。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    if not tracks:
        run([
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"anullsrc=r=48000:cl=stereo:d={total_dur:.3f}",
            "-c:a", "pcm_s16le", str(out),
        ])
        return out

    batch_size = 20
    if len(tracks) > batch_size:
        batch_dir = out.parent / f"_audio_batches_{out.stem}"
        batch_dir.mkdir(parents=True, exist_ok=True)
        merged_batches: list[tuple[Path, float]] = []
        try:
            for bi in range(0, len(tracks), batch_size):
                sub = tracks[bi:bi + batch_size]
                b_out = batch_dir / f"batch_{bi:03d}.wav"
                place_audio_tracks(sub, b_out, total_dur=total_dur)
                merged_batches.append((b_out, 0.0))
            return place_audio_tracks(merged_batches, out, total_dur=total_dur)
        finally:
            import shutil
            shutil.rmtree(batch_dir, ignore_errors=True)

    inputs: list[str] = []
    chains: list[str] = []
    for idx, (path, start) in enumerate(tracks):
        inputs += ["-i", str(path)]
        ms = max(0, int(start * 1000))
        chains.append(
            f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
            f"adelay={ms}|{ms}[t{idx}]"
        )
    sidx = len(tracks)
    inputs += ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={total_dur:.3f}"]
    mix_in = "".join(f"[t{i}]" for i in range(len(tracks))) + f"[{sidx}:a]"
    # duration=longest：取最长输入，配合 -t 精确截到成片时长
    chains.append(f"{mix_in}amix=inputs={len(tracks) + 1}:normalize=0:duration=longest[out]")
    run([
        "ffmpeg", "-y", *inputs,
        "-filter_complex", ";".join(chains),
        "-map", "[out]", "-t", f"{total_dur:.3f}",
        "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out),
    ])
    return out


def mux_final(
    video: Path,
    audio: Path,
    ass: Path | None,
    out: Path,
    *,
    crf: int = 18,
    loudnorm: bool = True,
) -> Path:
    """合成最终成片：视频 + 音频 + 烧录字幕。

    loudnorm 把整体响度拉到 -16 LUFS（网络视频通行标准），
    避免 TTS 音量偏低导致成片整体过轻。
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-i", str(video), "-i", str(audio)]
    if ass and Path(ass).exists():
        # ass 过滤器路径需转义冒号与反斜杠
        esc = str(ass).replace("\\", "/").replace(":", r"\:")
        cmd += ["-vf", f"ass='{esc}'"]
        cmd += video_encode_args(crf=crf, preset="fast")
    else:
        cmd += ["-c:v", "copy"]
    af = "loudnorm=I=-16:TP=-1.5:LRA=11" if loudnorm else "anull"
    cmd += [
        "-af", af,
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-shortest", "-movflags", "+faststart", str(out),
    ]
    try:
        run(cmd)
    except RuntimeError:
        if "h264_nvenc" in cmd:
            cmd_cpu = ["ffmpeg", "-y", "-i", str(video), "-i", str(audio)]
            if ass and Path(ass).exists():
                esc = str(ass).replace("\\", "/").replace(":", r"\:")
                cmd_cpu += ["-vf", f"ass='{esc}'", "-c:v", "libx264", "-preset", "fast", "-crf", str(crf), "-pix_fmt", "yuv420p"]
            else:
                cmd_cpu += ["-c:v", "copy"]
            cmd_cpu += ["-af", af, "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-shortest", "-movflags", "+faststart", str(out)]
            run(cmd_cpu)
        else:
            raise
    return out


def burn_subtitles(video: Path, ass: Path, out: Path, *, crf: int = 17) -> Path:
    """在已定分辨率的视频上烧录字幕（用于超分后再上字幕，避免字被放大糊掉）。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    esc = str(ass).replace("\\", "/").replace(":", r"\:")
    vargs = video_encode_args(crf=crf, preset="fast")
    cmd = [
        "ffmpeg", "-y", "-i", str(video),
        "-vf", f"ass='{esc}'",
        *vargs, "-c:a", "copy",
        "-movflags", "+faststart", str(out),
    ]
    try:
        run(cmd)
    except RuntimeError:
        if "h264_nvenc" in cmd:
            run([
                "ffmpeg", "-y", "-i", str(video),
                "-vf", f"ass='{esc}'",
                "-c:v", "libx264", "-preset", "fast", "-crf", str(crf),
                "-pix_fmt", "yuv420p", "-c:a", "copy",
                "-movflags", "+faststart", str(out),
            ])
        else:
            raise
    return out


def ambient_bed(out: Path, *, duration: float, level_db: float = -31.0) -> Path:
    """合成低噪声环境底噪（棕噪声 + 低通），填补无 BGM 时的死寂感。

    不是伪造音乐：这是真实的物理噪声信号，作用等同于片场房间底噪。
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    fade_out = max(0.5, duration - 2.0)
    af = (
        f"lowpass=f=260,highpass=f=45,"
        f"volume={level_db}dB,"
        f"afade=t=in:st=0:d=1.2,"
        f"afade=t=out:st={fade_out:.2f}:d=2.0"
    )
    run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"anoisesrc=color=brown:amplitude=0.35:d={duration:.3f}:seed=7",
        "-af", af, "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out),
    ])
    return out


def mix_bgm(voice_track: Path, bgm: Path, out: Path, *, duration: float,
            bgm_db: float = -18.0) -> Path:
    """人声轨 + 背景音乐，BGM 循环到成片长度并压低。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    run([
        "ffmpeg", "-y",
        "-i", str(voice_track),
        "-stream_loop", "-1", "-i", str(bgm),
        "-filter_complex",
        f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,"
        f"volume={bgm_db}dB,atrim=0:{duration:.3f}[b];"
        f"[0:a][b]amix=inputs=2:normalize=0:duration=first[out]",
        "-map", "[out]", "-t", f"{duration:.3f}",
        "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out),
    ])
    return out


def make_cover(keyframe: Path, title: str, out: Path, *, width: int, height: int) -> Path:
    """封面：关键帧 + 底部渐变 + 标题。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    safe_title = title.replace("'", "").replace(":", "：").replace("\\", "")
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"drawbox=x=0:y=ih*0.62:w=iw:h=ih*0.38:color=black@0.55:t=fill,"
        f"drawtext=text='{safe_title}':fontfile=/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc:"
        f"fontsize={int(height * 0.075)}:fontcolor=white:"
        f"x=(w-text_w)/2:y=h*0.70:line_spacing=12"
    )
    run([
        "ffmpeg", "-y", "-i", str(keyframe), "-vf", vf,
        "-frames:v", "1", "-q:v", "2", str(out),
    ])
    return out


def contact_sheet(images: list[Path], out: Path, *, cols: int = 4, thumb_w: int = 320) -> Path:
    """关键帧总览图，便于一眼检查画面质量。"""
    if not images:
        raise ValueError("无图片")
    out.parent.mkdir(parents=True, exist_ok=True)
    args: list[str] = []
    for p in images:
        args += ["-i", str(p)]
    n = len(images)
    rows = (n + cols - 1) // cols
    filt = "".join(
        f"[{i}:v]scale={thumb_w}:-1,setsar=1,pad={thumb_w}:ih+8:0:4:color=white[v{i}];"
        for i in range(n)
    )
    # xstack 需要固定网格；不足的格子补黑
    layout = []
    for i in range(rows * cols):
        r, c = divmod(i, cols)
        layout.append(f"{c * thumb_w}_{r}0")
    stack = "".join(f"[v{i}]" if i < n else "" for i in range(rows * cols))
    if n < rows * cols:
        # 简化：不足时用 xstack 只拼实际数量
        layout = layout[:n]
        stack = "".join(f"[v{i}]" for i in range(n))
        filt += f"{stack}xstack=inputs={n}:layout={'|'.join(layout)}:fill=white[out]"
    else:
        filt += f"{stack}xstack=inputs={n}:layout={'|'.join(layout)}:fill=white[out]"
    run([
        "ffmpeg", "-y", *args,
        "-filter_complex", filt, "-map", "[out]", "-frames:v", "1", str(out),
    ])
    return out
