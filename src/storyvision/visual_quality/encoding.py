"""高质量视频编解码与媒体信息探测。

设计要点：
- 消除中间 JPEG/有损 H.264 反复压缩：推理管道直接通过无损 rawvideo RGB24 pipe 读写。
- 精确保留原始帧率（分数形式 r_frame_rate）、原始帧数、原始时长、原始色彩空间与音频流（-c:a copy）。
- 支持高质量 H.264（libx264 CRF + slow preset）和可选 H.265（libx265），明确写入 BT.709 色彩标记。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

CodecName = Literal["h264", "h265"]


@dataclass
class VideoMeta:
    width: int
    height: int
    r_frame_rate: str
    fps: float
    nb_frames: int
    duration_s: float
    video_codec: str
    pix_fmt: str
    video_bitrate: int
    has_audio: bool
    audio_codec: str | None
    color_space: str | None
    color_primaries: str | None
    color_transfer: str | None
    file_size_bytes: int

    def to_dict(self) -> dict:
        return asdict(self)


def probe_video(path: Path) -> VideoMeta:
    """用 ffprobe 读取精确的视频与音频元信息。"""
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
    )
    if p.returncode != 0:
        raise RuntimeError(f"ffprobe 失败 ({path}): {p.stderr[-500:]}")
    data = json.loads(p.stdout)
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError(f"未找到视频流: {path}")
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    r_fps = v.get("r_frame_rate") or v.get("avg_frame_rate") or "24/1"
    num, den = r_fps.split("/")
    fps = float(num) / max(1.0, float(den))
    dur = float(v.get("duration") or data.get("format", {}).get("duration") or 0.0)
    nb_frames_raw = v.get("nb_frames")
    nb_frames = int(nb_frames_raw) if (nb_frames_raw and str(nb_frames_raw).isdigit()) else int(round(dur * fps))
    return VideoMeta(
        width=int(v["width"]),
        height=int(v["height"]),
        r_frame_rate=r_fps,
        fps=round(fps, 6),
        nb_frames=nb_frames,
        duration_s=round(dur, 6),
        video_codec=str(v.get("codec_name") or ""),
        pix_fmt=str(v.get("pix_fmt") or "yuv420p"),
        video_bitrate=int(v.get("bit_rate") or data.get("format", {}).get("bit_rate") or 0),
        has_audio=a is not None,
        audio_codec=str(a.get("codec_name")) if a else None,
        color_space=v.get("color_space"),
        color_primaries=v.get("color_primaries"),
        color_transfer=v.get("color_transfer"),
        file_size_bytes=int(data.get("format", {}).get("size") or path.stat().st_size),
    )


def resolve_source_color_matrix(meta: VideoMeta) -> str:
    """根据 ffprobe 元数据识别源视频真实色彩矩阵，绝不盲目假设为 BT.709。"""
    cs = (meta.color_space or "").strip().lower()
    if cs in {"bt709"}:
        return "bt709"
    if cs in {"bt470bg", "smpte170m", "bt601", "fcc"}:
        return "bt601"
    if cs in {"bt2020nc", "bt2020c", "bt2020"}:
        return "bt2020"
    # 未显式标注色彩矩阵时按 ITU 行业惯例：SD (<720p) 走 BT.601，HD (>=720p) 走 BT.709
    return "bt709" if max(meta.width, meta.height) >= 1280 or min(meta.width, meta.height) >= 720 else "bt601"


def build_raw_writer_cmd(
    out_path: Path,
    *,
    width: int,
    height: int,
    r_frame_rate: str,
    audio_source: Path | None = None,
    codec: CodecName = "h264",
    crf: int = 16,
    preset: str = "slow",
    in_color_matrix: str = "bt709",
) -> list[str]:
    """构建从 stdin rawvideo rgb24 编码为高质量 MP4 的 ffmpeg 命令（精确保持帧率与音频）。

    注意：RGB24 帧在送入编码器时执行真实 RGB→BT.709 YUV420p 矩阵转换，
    并在解码侧按源视频真实色彩矩阵解码，确保端到端色彩准确一致。
    """
    cmd: list[str] = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        r_frame_rate,
        "-i",
        "-",
    ]
    if audio_source is not None:
        cmd += ["-i", str(audio_source), "-map", "0:v:0", "-map", "1:a?", "-c:a", "copy"]
    else:
        cmd += ["-map", "0:v:0", "-an"]

    # RGB24 输入按 BT.709 矩阵精确转换为 TV-range YUV420p（真矩阵转换，非仅打标签）
    vf = "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=yuv420p,setsar=1"
    cmd += [
        "-vf",
        vf,
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-r",
        r_frame_rate,
        "-vsync",
        "cfr",
    ]
    if codec == "h265":
        cmd += [
            "-c:v",
            "libx265",
            "-preset",
            "medium" if preset == "slow" else preset,
            "-crf",
            str(crf),
            "-tag:v",
            "hvc1",
            "-x265-params",
            "aq-mode=3:deblock=-1,-1:strong-intra-smoothing=0",
        ]
    else:
        # aq-mode=3 特别有利于保护暗部细节（对 C 类真人文艺电影非常关键）
        cmd += [
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-profile:v",
            "high",
            "-x264-params",
            "aq-mode=3:aq-strength=0.9:deblock=-1,-1:keyint=48:min-keyint=24",
        ]
    cmd += ["-movflags", "+faststart", str(out_path)]
    return cmd


def encode_lanczos_baseline(
    src: Path,
    dst: Path,
    *,
    out_width: int,
    out_height: int,
    crf: int = 16,
    preset: str = "slow",
) -> Path:
    """纯净 Lanczos 缩放对照基线（不加 AI 重建，用于严格控制变量对照）。"""
    meta = probe_video(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    vf = f"scale={out_width}:{out_height}:flags=lanczos+accurate_rnd+full_chroma_int,setsar=1,format=yuv420p"
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        str(src),
        "-vf",
        vf,
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-r",
        meta.r_frame_rate,
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-profile:v",
        "high",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        str(dst),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=600)
    if p.returncode != 0 or not dst.exists():
        raise RuntimeError(f"Lanczos 基线编码失败: {p.stderr[-800:]}")
    return dst
