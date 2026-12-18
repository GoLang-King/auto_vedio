"""素材剪辑的字幕与停顿片段索引（借鉴 AutoClip / video-use）。

不强制绑定外部云 ASR：
1. 优先读取随素材上传或粘贴的 SRT/VTT 字幕（自动解析时间戳与说话人前缀）；
2. 其次提取视频内嵌字幕轨；
3. 无字幕时用真实 FFmpeg ``silencedetect`` 按说话/声音停顿边界自动切片，
   让用户按语义与停顿挑选片段并手调入出点，同一长视频可拆出多段独立镜头。
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

from storyvision.adapters.assets.search import VIDEO
from storyvision.core.editors import assemble as ed

_TS = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})"
)
_SPEAKER = re.compile(r"^(?:\[([^\]]{1,24})\]|([A-Za-z0-9\u4e00-\u9fff]{1,14})[：:])\s*(.+)$")
_TAG = re.compile(r"<[^>]+>|\{\\[^}]+\}")


def _to_seconds(h: str | None, m: str, s: str, ms: str) -> float:
    frac = int(ms.ljust(3, "0")[:3]) / 1000.0
    return round((int(h or 0) * 3600) + int(m) * 60 + int(s) + frac, 3)


def parse_subtitles(raw: str) -> list[dict]:
    """解析 SRT / VTT 文本为带起止秒数与说话人的候选片段。"""
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n{2,}", text.strip())
    rows: list[dict] = []
    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines or lines[0].upper().startswith(("WEBVTT", "NOTE", "STYLE")):
            continue
        ts_idx = next((i for i, line in enumerate(lines) if _TS.search(line)), None)
        if ts_idx is None:
            continue
        match = _TS.search(lines[ts_idx])
        assert match is not None
        start = _to_seconds(match.group(1), match.group(2), match.group(3), match.group(4))
        end = _to_seconds(match.group(5), match.group(6), match.group(7), match.group(8))
        if end <= start + 0.15:
            continue
        body = " ".join(_TAG.sub("", x).strip() for x in lines[ts_idx + 1:] if x.strip()).strip()
        if not body:
            continue
        speaker = ""
        sp = _SPEAKER.match(body)
        if sp:
            speaker = (sp.group(1) or sp.group(2) or "").strip()
            body = sp.group(3).strip()
        rows.append({
            "start": start,
            "end": end,
            "duration": round(end - start, 3),
            "speaker": speaker,
            "text": body[:160],
        })
    return rows


def extract_embedded_subtitles(video: Path) -> list[dict]:
    """若视频包含文本字幕轨（SRT/ASS/MOV_TEXT 等），用 FFmpeg 提取为候选片段。"""
    try:
        streams = ed.probe_streams(video)
    except Exception:
        return []
    sub_streams = [
        s for s in streams
        if s.get("codec_type") == "subtitle"
        and str(s.get("codec_name", "")).lower() not in {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle"}
    ]
    if not sub_streams:
        return []
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-i", str(video),
         "-map", "0:s:0", "-f", "srt", "-"],
        capture_output=True, text=True, errors="replace", timeout=30,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    return parse_subtitles(proc.stdout)


def detect_speech_segments(
    video: Path, *, duration: float, noise_db: float = -34.0, min_silence: float = 0.45,
    min_segment: float = 1.2, max_segments: int = 24,
) -> tuple[str, list[dict]]:
    """用 FFmpeg silencedetect 按真实声音停顿边界切分候选片段。"""
    if duration <= 0.2:
        return "window", []
    has_audio = False
    try:
        has_audio = any(s.get("codec_type") == "audio" for s in ed.probe_streams(video))
    except Exception:
        has_audio = False
    if has_audio:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-i", str(video),
             "-vn", "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}",
             "-f", "null", "-"],
            capture_output=True, text=True, errors="replace", timeout=45,
        )
        silences: list[tuple[float, float]] = []
        pending_start: float | None = None
        for line in proc.stderr.splitlines():
            m_start = re.search(r"silence_start:\s*([\d.]+)", line)
            if m_start:
                pending_start = float(m_start.group(1))
                continue
            m_end = re.search(r"silence_end:\s*([\d.]+)", line)
            if m_end:
                end_t = float(m_end.group(1))
                silences.append((pending_start if pending_start is not None else 0.0, end_t))
                pending_start = None
        if pending_start is not None:
            silences.append((pending_start, duration))

        active: list[tuple[float, float]] = []
        cursor = 0.0
        for s_start, s_end in sorted(silences):
            if s_start - cursor >= min_segment:
                active.append((cursor, min(s_start, duration)))
            cursor = max(cursor, min(s_end, duration))
        if duration - cursor >= min_segment:
            active.append((cursor, duration))

        # 若整段都有连续语音（无明显静音停顿），按合理窗口细分便于选段。
        if len(active) > 1 or (len(active) == 1 and (active[0][0] > 0.3 or active[0][1] < duration - 0.3)):
            rows = []
            for idx, (a, b) in enumerate(active[:max_segments], 1):
                a, b = round(max(0.0, a), 2), round(min(duration, b), 2)
                if b - a < 0.8:
                    continue
                rows.append({
                    "start": a,
                    "end": b,
                    "duration": round(b - a, 2),
                    "speaker": "",
                    "text": f"语音/声音段落 {idx}（{a:.1f}s–{b:.1f}s）",
                })
            if rows:
                return "silence", rows

    # 兜底：无停顿或无音轨时按均匀时间窗切分，仍允许用户勾选与手调入出点
    step = 4.0 if duration <= 20 else 6.0
    rows = []
    cur = 0.0
    idx = 1
    while cur < duration - 0.6 and len(rows) < max_segments:
        end = min(duration, round(cur + step, 2))
        rows.append({
            "start": round(cur, 2),
            "end": round(end, 2),
            "duration": round(end - cur, 2),
            "speaker": "",
            "text": f"时间片段 {idx}（{cur:.1f}s–{end:.1f}s）",
        })
        cur = end
        idx += 1
    return "window", rows


def index_media_segments(media_dir: Path, *, subtitle_text: str = "") -> list[dict]:
    """为素材目录中的全部视频生成可勾选、可手调入出点的片段索引。"""
    root = media_dir.resolve()
    pasted = parse_subtitles(subtitle_text) if subtitle_text.strip() else []
    subs_by_stem: dict[str, Path] = {}
    for p in sorted(root.iterdir()):
        if p.is_file() and p.suffix.lower() in {".srt", ".vtt"}:
            # 兼容 media_bin 添加的 8 位随机前缀（如 a1b2c3d4-clip.srt）
            clean_stem = re.sub(r"^[a-f0-9]{8}-", "", p.stem)
            subs_by_stem[p.stem] = p
            subs_by_stem[clean_stem] = p

    out: list[dict] = []
    videos = [p for p in sorted(root.iterdir()) if p.is_file() and p.suffix.lower() in VIDEO]
    for vid in videos:
        try:
            dur = round(ed.probe_duration(vid), 3)
        except Exception:
            continue
        if dur < 0.8:
            continue
        clean_name = re.sub(r"^[a-f0-9]{8}-", "", vid.name)
        clean_stem = Path(clean_name).stem
        source = "window"
        segs: list[dict] = []

        if pasted and len(videos) == 1:
            source, segs = "srt", [dict(x) for x in pasted]
        elif (sub_file := subs_by_stem.get(vid.stem) or subs_by_stem.get(clean_stem)):
            segs = parse_subtitles(sub_file.read_text("utf-8", errors="replace"))
            if segs:
                source = "srt"
        if not segs and pasted:
            source, segs = "srt", [dict(x) for x in pasted]
        if not segs:
            segs = extract_embedded_subtitles(vid)
            if segs:
                source = "embedded"
        if not segs:
            source, segs = detect_speech_segments(vid, duration=dur)

        # 裁剪超出视频实际时长的字幕时间戳
        clamped: list[dict] = []
        for i, seg in enumerate(segs[:40], 1):
            st = max(0.0, min(float(seg["start"]), max(0.0, dur - 0.5)))
            en = max(st + 0.5, min(float(seg["end"]), dur))
            if en - st < 0.5:
                continue
            clamped.append({
                "id": f"{vid.name}#{i}",
                "file": vid.name,
                "start": round(st, 2),
                "end": round(en, 2),
                "duration": round(en - st, 2),
                "speaker": seg.get("speaker", ""),
                "text": seg.get("text", ""),
            })
        out.append({
            "file": vid.name,
            "title": clean_name,
            "duration": dur,
            "source": source,
            "segments": clamped,
        })
    return out
