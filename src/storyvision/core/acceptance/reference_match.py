"""Local visual duplicate screening. Not a semantic style or identity metric."""
from __future__ import annotations

from pathlib import Path
import subprocess

import numpy as np

FPS = 4
EDGE = 16
MIN_FRAMES = 5
CORRELATION = .965
MAX_SECONDS = 1800
_VERSION = "luma16-v1"


def _frames(path: Path, *, seconds: float = MAX_SECONDS) -> np.ndarray:
    cmd = [
        "ffmpeg", "-v", "error", "-nostdin", "-xerror", "-protocol_whitelist", "file,pipe",
        "-threads", "2", "-i", str(path), "-t", str(seconds), "-map", "0:V:0",
        "-an", "-sn", "-dn", "-filter_threads", "1",
        "-vf", f"fps={FPS},scale={EDGE}:{EDGE}:flags=area,format=gray",
        "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo", "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("参考重复筛查无法解码") from exc
    count = len(proc.stdout)
    if proc.returncode or count == 0 or count % (EDGE ** 2):
        raise ValueError("参考重复筛查读到不完整的视频画面")
    return np.frombuffer(proc.stdout, dtype=np.uint8).reshape(-1, EDGE, EDGE)


def load_reference(path: Path, cache: Path, source_digest: str) -> np.ndarray:
    if len(source_digest) != 64 or any(c not in "0123456789abcdef" for c in source_digest):
        raise ValueError("参考摘要无效")
    cache.mkdir(parents=True, exist_ok=True)
    item = cache / f"{_VERSION}-{source_digest}.npy"
    if item.is_file():
        try:
            frames = np.load(item, allow_pickle=False)
            if frames.ndim == 3 and frames.shape[1:] == (EDGE, EDGE) and frames.dtype == np.uint8:
                return frames
        except (ValueError, OSError):
            pass
    frames = _frames(path)
    from tempfile import NamedTemporaryFile
    with NamedTemporaryFile(mode="wb", dir=cache, suffix=".part", delete=False) as tmp:
        pending = Path(tmp.name)
        try:
            np.save(tmp, frames, allow_pickle=False)
            tmp.flush()
            pending.replace(item)
        finally:
            pending.unlink(missing_ok=True)
    return frames


def _features(frames: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    flat = frames.astype(np.float32).reshape(len(frames), EDGE * EDGE)
    flat -= flat.mean(axis=1, keepdims=True)
    norm = np.linalg.norm(flat, axis=1)
    detailed = norm >= 9 * EDGE
    return flat / np.maximum(norm[:, None], 1), detailed


def match_frames(candidate: np.ndarray, reference: np.ndarray) -> dict | None:
    """Require sequential matches at source cadence, ignoring almost-blank frames."""
    if min(len(candidate), len(reference)) < MIN_FRAMES:
        return None
    c, cq = _features(candidate)
    for flipped in (False, True):
        r, rq = _features(reference[:, :, ::-1] if flipped else reference)
        similar = (r @ c.T) >= CORRELATION
        similar &= rq[:, None]
        similar &= cq[None, :]
        # Shift both indices together. A one-frame coincidental match or a
        # similar palette cannot trigger a block; five aligned frames can.
        run = similar[:-MIN_FRAMES + 1, :-MIN_FRAMES + 1].copy()
        for offset in range(1, MIN_FRAMES):
            run &= similar[offset:offset+run.shape[0], offset:offset+run.shape[1]]
        hits = np.argwhere(run)
        if len(hits):
            ri, ci = (int(i) for i in hits[0])
            return {"reference_s": ri / FPS, "clip_s": ci / FPS,
                    "samples": MIN_FRAMES, "mirrored": flipped}
    return None


def scan_clips(clips: dict[str, Path], references: dict[str, Path], cache: Path):
    from storyvision.core.acceptance.delivery_gate import Finding
    from storyvision.core.pipeline.takes import file_sha

    indexes = []
    for ref_id, path in references.items():
        try:
            indexes.append((ref_id, load_reference(path, cache, file_sha(path))))
        except (OSError, ValueError) as exc:
            yield Finding("", "reference_scan_unavailable", f"{ref_id}: {exc}", "warn")
    if not indexes:
        return
    for sid, clip in clips.items():
        try:
            frames = _frames(clip, seconds=30)
        except ValueError as exc:
            yield Finding(sid, "reference_scan_unavailable", str(exc), "warn")
            continue
        for rid, index in indexes:
            result = match_frames(frames, index)
            if result:
                yield Finding(sid, "reference_visual_copy",
                              f"与参考 {rid} 的 {result['reference_s']:.2f}s 起连续画面高度一致"
                              f"（候选 {result['clip_s']:.2f}s，{result['samples']} 个样本），阻止作为新生成画面")
                break
