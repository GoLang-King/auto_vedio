"""Build non-pictorial visual conditioning from local reference measurements."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile

import numpy as np


def make_palette_board(context: dict | None, folder: Path) -> Path | None:
    palette = ((context or {}).get("measured") or {}).get("palette") or {}
    colors = [palette.get(key, "") for key in ("shadows", "midtones", "highlights")]
    if not all(isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in colors):
        return None
    # Only three measured colors enter. A fixed pattern prevents copying the
    # reference composition, legible text, people, or any source pixel grid.
    h, w = 320, 480
    values = np.array([list(bytes.fromhex(c[1:])) for c in colors])
    y, x = np.mgrid[:h, :w]
    f = .58 * x / (w - 1) + .42 * y / (h - 1)
    band = np.minimum(1, (2 * f).astype(int))
    mix = (2 * f - band)[..., None]
    shade = np.rint(4 * ((x + 11 * y) % 17 - 8) / 8)[..., None]
    rgb = (np.rint(values[band] + (values[band + 1] - values[band]) * mix) + shade)
    raw = np.clip(rgb, 0, 255).astype(np.uint8).tobytes()
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / ("palette-" + sha256(raw).hexdigest()[:18] + ".png")
    if out.is_file():
        return out
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-f", "rawvideo", "-pixel_format", "rgb24",
           "-video_size", f"{w}x{h}", "-i", "pipe:0", "-frames:v", "1",
           "-threads:v", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1"]
    result = subprocess.run(cmd, input=raw, capture_output=True, timeout=15)
    if result.returncode or not result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("不能编码视觉色板")
    with NamedTemporaryFile(dir=folder, suffix=".part", delete=False) as fd:
        pending = Path(fd.name)
        try:
            fd.write(result.stdout)
            fd.flush()
            pending.replace(out)
        finally:
            pending.unlink(missing_ok=True)
    return out
