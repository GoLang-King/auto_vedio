"""Local motion measurements and bounded, event-aware reference sampling."""
from __future__ import annotations

import json
import subprocess
import time
import urllib.request
from itertools import pairwise
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np

from storyvision.core.resources import check_cancelled


def scan_motion(source: Path, duration: float, cuts: list[float], demux: str) -> dict:
    """Measure frame changes at 6 Hz. Scores carry no semantic action labels."""
    command = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "2",
               "-protocol_whitelist", "file,pipe", "-f", demux, "-i", str(source),
               "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", "fps=6,scale=96:54,format=gray",
               "-filter_threads", "1", "-threads", "1", "-t", str(duration), "-f", "rawvideo", "pipe:1"]
    # At most 56 MiB for the supported 30-minute reference. This avoids loading
    # full-resolution frames or initializing Torch alongside the model server.
    check_cancelled()
    result = subprocess.run(command, check=False, capture_output=True, timeout=90 + duration / 2)
    check_cancelled()
    if result.returncode:
        raise ValueError(f"动作采样解码失败，exit={result.returncode}")
    raw = np.frombuffer(result.stdout, dtype=np.uint8)
    if not raw.size or raw.size % (96 * 54):
        raise ValueError("动作采样返回不完整帧")
    images = raw.reshape(-1, 96 * 54)
    # Convert one pair at a time, keeping peak memory independent of frame count.
    scores = [float(np.abs(b.astype(np.int16) - a).mean() / 255) for a, b in pairwise(images)]
    threshold = max(.025, float(np.percentile(scores, 85))) if scores else .025
    peaks = []
    for index, score in enumerate(scores, 1):
        stamp = index / 6
        if score < threshold or any(abs(stamp - cut) < .35 for cut in cuts):
            continue
        if peaks and stamp - peaks[-1]["seconds"] < .5:
            if score > peaks[-1]["frame_difference"]:
                peaks[-1] = {"seconds": round(stamp, 3), "frame_difference": round(score, 5)}
        else:
            peaks.append({"seconds": round(stamp, 3), "frame_difference": round(score, 5)})
    return {"method": "6Hz grayscale mean absolute frame difference", "scan_hz": 6,
            "decoded_frames": len(images), "threshold": threshold, "motion_candidates": peaks,
            "interpretation": "frame change candidates, subject and camera motion are unresolved",
            "command": command, "exit_code": result.returncode, "stderr": result.stderr.decode("utf-8", "replace")}


def sampling_plan(duration: float, cuts: list[float], motion: dict, max_frames: int = 240) -> dict:
    macro = [round(duration * (i + .5) / 12, 3) for i in range(12)]
    boundaries = [0., *cuts, duration]
    shot_groups = [[round(a + (b-a) * phase, 3) for phase in (.1, .5, .9)]
                   for a, b in pairwise(boundaries)]
    action_groups = [[round(candidate["seconds"] + delta, 3) for delta in (-1/6, 0, 1/6)]
                     for candidate in sorted(motion.get("motion_candidates", []), key=lambda r: r["frame_difference"], reverse=True)]
    # Uniform macro coverage plus round-robin shot phases, followed by the most
    # active measured windows. No global truncation to the first ten frames.
    proposed = list(macro)
    if cuts:
        proposed.extend(stamp for phase in range(3) for group in shot_groups for stamp in group[phase:phase+1])
    proposed.extend(stamp for group in action_groups for stamp in group)
    proposed.extend(round(cut + delta, 3) for cut in cuts for delta in (-.15, .15))
    valid = list(dict.fromkeys(stamp for stamp in proposed if .001 <= stamp < duration - .001))
    chosen = sorted(valid[:max_frames])
    omitted = sorted(set(valid) - set(chosen))
    return {"times_s": chosen, "omitted_times_s": omitted, "max_frames": max_frames,
            "shot_windows": [{"start_s": a, "end_s": b} for a, b in pairwise(boundaries)],
            "strategy": "macro + shot phases + high-change triplets + cut boundaries",
            "complete_candidate_coverage": not omitted}


def media_endpoint(base_url: str) -> dict:
    """Expose the known local relay's upstream before sending private images."""
    parsed = urlsplit(base_url)
    endpoint = {"base_url": base_url, "upstream": None, "remote": parsed.hostname not in {"127.0.0.1", "localhost", "::1"}}
    if not endpoint["remote"] and parsed.port == 8899:
        health_url = f"{parsed.scheme}://{parsed.netloc}/health"
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(health_url, timeout=3) as response:
                upstream = json.loads(response.read()).get("upstream")
            endpoint["upstream"] = upstream
            endpoint["remote"] = bool(upstream and urlsplit(upstream).hostname not in {"127.0.0.1", "localhost", "::1"})
        except (OSError, ValueError) as exc:
            raise ValueError("无法核验 8899 relay 的媒体去向") from exc
    endpoint["checked_at"] = time.time()
    check_cancelled()
    return endpoint
