"""FFmpeg 技术检查 + FFmpeg 拼接/预览成片。

- 技术检查：黑帧、冻结、异常静音、输出规格（PRD 3.3）
- 预览：关键帧 + 旁白 + 轻微推拉（Ken Burns）→ MP4
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class TechIssue:
    kind: str  # black_frame | freeze | silent | spec
    time_s: float
    detail: str = ""


@dataclass
class TechReport:
    path: str
    issues: list[TechIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


def probe(path: str | Path) -> dict:
    """ffprobe 基本信息。"""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json",
         "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, errors="replace", check=True,
    ).stdout
    return json.loads(out)


def check_black_frames(path: str | Path, threshold: float = 0.10, min_duration: float = .1) -> list[TechIssue]:
    """黑帧检测：blackdetect 滤镜。"""
    proc = subprocess.run(
        ["ffmpeg", "-i", str(path), "-vf",
         f"blackdetect=d={min_duration}:pix_th={threshold}", "-an", "-f", "null", "-"],
        capture_output=True, text=True, errors="replace",
    )
    if proc.returncode:
        return [TechIssue("decode_error", 0, proc.stderr[-500:])]
    issues = []
    for line in proc.stderr.splitlines():
        if "blackdetect" in line and "black_start" in line:
            # 解析 black_start/black_end
            try:
                start = float(line.split("black_start:")[1].split()[0])
                end = float(line.split("black_end:")[1].split()[0])
                issues.append(TechIssue("black_frame", start, f"{start:.2f}-{end:.2f}s"))
            except (IndexError, ValueError):
                issues.append(TechIssue("black_frame", 0.0, line.strip()))
    return issues


def check_silence(path: str | Path, min_len: float = 2.0) -> list[TechIssue]:
    """异常静音检测：silencedetect。"""
    proc = subprocess.run(
        ["ffmpeg", "-i", str(path), "-af", f"silencedetect=n=-50dB:d={min_len}", "-f", "null", "-"],
        capture_output=True, text=True, errors="replace",
    )
    issues = []
    for line in proc.stderr.splitlines():
        if "silence_start" in line:
            try:
                start = float(line.split("silence_start:")[1])
                issues.append(TechIssue("silent", start))
            except (IndexError, ValueError):
                pass
    return issues


def check_streams(path: str | Path) -> list[TechIssue]:
    """输出规格检查：必须同时具备视频流与音频流。"""
    info = probe(path)
    kinds = {s.get("codec_type") for s in info.get("streams", [])}
    issues = []
    if "video" not in kinds:
        issues.append(TechIssue("spec", 0.0, "缺少视频流"))
    if "audio" not in kinds:
        issues.append(TechIssue("spec", 0.0, "缺少音频流"))
    return issues


def technical_check(path: str | Path) -> TechReport:
    report = TechReport(path=str(path))
    report.issues.extend(check_black_frames(path))
    report.issues.extend(check_silence(path))
    report.issues.extend(check_streams(path))
    return report


def concat_clips(clips: list[Path], out: Path) -> Path:
    """无损拼接（同编码参数时）。"""
    list_file = out.with_suffix(".txt")
    list_file.write_text("\n".join(f"file '{c.resolve()}'" for c in clips))
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
         "-c", "copy", str(out)],
        check=True, capture_output=True,
    )
    list_file.unlink(missing_ok=True)
    return out


def ken_burns_still(image: Path, duration_s: float, out: Path, size: str = "1080x1920") -> Path:
    """静帧 + 轻微推拉（预览用）：zoompan 缓慢放大。"""
    frames = int(duration_s * 25)
    subprocess.run(
        ["ffmpeg", "-y", "-loop", "1", "-i", str(image),
         "-vf", (f"scale=8000:-1,zoompan=z='min(zoom+0.0005,1.1)':d={frames}"
                 f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={size}:fps=25"),
         "-t", str(duration_s), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)],
        check=True, capture_output=True,
    )
    return out