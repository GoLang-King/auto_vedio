"""Local hard-cut proposals; semantic cue intervals never define visual cuts."""
from __future__ import annotations

import math
from pathlib import Path
import re
import subprocess


def detect_cuts(path: Path, duration: float) -> list[float]:
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("无可用的视频时长")
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-xerror",
             "-protocol_whitelist", "file,pipe", "-threads", "2", "-i", str(path),
             "-map", "0:V:0", "-an", "-sn", "-dn", "-filter_threads", "1",
             "-vf", "scale=160:-2,select='gt(scene,0.35)',showinfo", "-f", "null", "-"],
            capture_output=True, text=True, errors="replace",
            timeout=min(420, 30 + math.ceil(duration / 2)),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("镜头边界检测超时，未用固定时窗代替完整镜头") from exc
    if proc.returncode != 0:
        raise ValueError("画面无法完整解码，未生成镜头范围")
    points = []
    for item in re.findall(r"pts_time:([0-9.]+)", proc.stderr):
        value = float(item)
        if .5 <= value <= duration - .5 and (not points or value - points[-1] >= .5):
            points.append(value)
    return points


def _matches(cue: dict, topic: str) -> bool:
    label = f"{cue.get('speaker', '')} {cue.get('text', '')}".casefold()
    words = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", topic.casefold())
    # Chinese topic may be a sentence, e.g. 查找阿兰的镜头. Match meaningful
    # contiguous substrings, not independent widely shared characters.
    common = {"镜头", "查找", "原片", "哪里", "片段", "相关", "画面"}
    for w in words:
        if w in label and len(w) >= 2 and w not in common:
            return True
        if re.fullmatch(r"[\u3400-\u9fff]+", w):
            for i in range(len(w) - 1):
                pair = w[i:i + 2]
                if pair not in common and pair in label:
                    return True
    return False


def shot_segments(cuts: list[float], duration: float, cues: list[dict], topic: str) -> list[dict]:
    """Expand cues to enclosing shots; union shots joined by a spanning utterance."""
    boundaries = [0., *sorted({x for x in cuts if 0 < x < duration}), duration]
    matched = [c for c in cues if topic.strip() and _matches(c, topic)]
    # A matched utterance crossing a hard cut needs both sides of the cut.
    # Merge such boundaries also for other subtitle cues when there are no hits.
    keep = [x for x in boundaries[1:-1] if not any(
        c["start"] + .06 < x < c["end"] - .06 for c in (matched or cues)
    )]
    boundaries = [0., *keep, duration]
    result = []
    for start, end in zip(boundaries, boundaries[1:]):
        around = [c for c in cues if min(c["end"], end) - max(c["start"], start) > .06]
        if matched and not any(c in matched for c in around):
            continue
        text = " / ".join(c["text"] for c in around)[:120]
        speakers = {c.get("speaker") for c in around if c.get("speaker")}
        result.append({"start": start, "end": end, "text": "", "preview_text": text,
                       "speaker": next(iter(speakers)) if len(speakers) == 1 else "",
                       "anchors": len(around)})
    return result
