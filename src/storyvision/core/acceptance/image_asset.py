"""Minimum decoded-image gate; never presented as an art-quality score."""
from pathlib import Path
import subprocess

import numpy as np


def inspect_image(path: Path) -> dict:
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-protocol_whitelist", "file,pipe",
         "-threads", "2", "-i", str(path), "-frames:v", "1",
         "-vf", "scale=96:54,format=gray", "-threads:v", "1", "-f", "rawvideo", "pipe:1"],
        capture_output=True, timeout=20,
    )
    if proc.returncode or len(proc.stdout) != 96 * 54:
        return {"status": "fail", "detail": "画面未完整解码"}
    gray = np.frombuffer(proc.stdout, dtype=np.uint8)
    spread = float(np.percentile(gray, 95) - np.percentile(gray, 5))
    return {"status": "pass" if spread >= 7 else "fail",
            "detail": "完整解码、非近纯色" if spread >= 7 else "近纯色，可能是未渲染的占位图",
            "luma_spread": round(spread, 2)}
