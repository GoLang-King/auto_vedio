"""Check local assembly inputs before normalization, mixing or final QC."""
from __future__ import annotations

import json
import math
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class Finding:
    shot_id: str
    code: str
    detail: str
    severity: Literal["block", "warn"] = "block"

    @property
    def needs_retake(self) -> bool:
        return self.severity == "block" and self.code in {
            "clip_missing", "clip_unreadable", "clip_not_video", "still_fallback",
            "reference_only", "frozen_clip", "reference_visual_copy",
        }


def _positive_seconds(value: object) -> float:
    try:
        number = float(str(value))
    except ValueError:
        return 0.0
    return number if math.isfinite(number) and number > 0 else 0.0


def _probe(path: Path, selector: str) -> dict:
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", selector,
             "-show_entries", "stream=width,height,duration,nb_frames,sample_rate:format=duration",
             "-of", "json", str(path.resolve())],
            capture_output=True, text=True, errors="replace", timeout=10,
        )
    except OSError as exc:
        raise RuntimeError("无法启动 ffprobe，请检查 FFmpeg 安装") from exc
    if result.returncode or result.stderr.strip():
        raise ValueError("ffprobe error")
    return json.loads(result.stdout)


def _stream(payload: dict) -> tuple[dict, float]:
    streams = payload.get("streams") or []
    if not streams:
        return {}, 0.0
    stream = streams[0]
    duration = stream.get("duration")
    if duration in (None, "N/A"):
        duration = (payload.get("format") or {}).get("duration")
    return stream, _positive_seconds(duration)


def speech_status(path: Path | None) -> Literal["ready", "unavailable", "timeout"]:
    if path is None or not path.is_file():
        return "unavailable"
    try:
        stream, seconds = _stream(_probe(path, "a:0"))
    except subprocess.TimeoutExpired:
        return "timeout"
    except ValueError:
        return "unavailable"
    return "ready" if seconds and _positive_seconds(stream.get("sample_rate")) else "unavailable"


def check_pictures(
    shot_ids: list[str], clips: dict[str, Path], sources: dict, *, require_video_origin: bool,
    reference_hashes: set[str] | None = None, strict_render: bool = False,
) -> list[Finding]:
    """Check each planned clip, including cached clips; don't infer motion from content."""
    findings: list[Finding] = []
    if not shot_ids:
        return [Finding("", "no_shots", "没有待剪辑的镜头")]
    if len(set(shot_ids)) != len(shot_ids):
        return [Finding("", "duplicate_shots", "分镜编号重复，请重新确认分镜")]

    for sid in shot_ids:
        path = clips.get(sid)
        if path is None or not path.is_file():
            findings.append(Finding(sid, "clip_missing", "缺少镜头视频"))
            continue
        if reference_hashes:
            from storyvision.core.pipeline.takes import file_sha
            if file_sha(path) in reference_hashes:
                findings.append(Finding(sid, "reference_only", "参考原件只供分析，禁止进入生成时间线"))
                continue
        try:
            stream, seconds = _stream(_probe(path, "V:0"))
        except subprocess.TimeoutExpired:
            findings.append(Finding(sid, "clip_probe_timeout", "探测超时，请检查文件后重试"))
            continue
        except ValueError:
            findings.append(Finding(sid, "clip_unreadable", "视频文件无法读取"))
            continue
        frames = stream.get("nb_frames")
        if not stream.get("width") or not stream.get("height") or not seconds or str(frames) in {"0", "1"}:
            findings.append(Finding(sid, "clip_not_video", "没有可用的连续视频流"))
            continue
        mode = (sources.get(sid) or {}).get("mode")
        if strict_render:
            if mode not in {"tela", "wan"}:
                findings.append(Finding(sid, "still_fallback", "自动制作只接受有生成来源的真实视频"))
                continue
            try:
                decode = subprocess.run(
                    ["ffmpeg", "-v", "info", "-nostdin", "-xerror", "-threads", "2",
                     "-i", str(path), "-map", "0:V:0", "-an",
                     "-vf", "freezedetect=n=-55dB:d=1.5", "-f", "null", "-"],
                    capture_output=True, text=True, timeout=60,
                )
            except (OSError, subprocess.TimeoutExpired):
                findings.append(Finding(sid, "clip_unreadable", "镜头完整解码超时或不可用"))
                continue
            if decode.returncode:
                findings.append(Finding(sid, "clip_unreadable", "镜头未能完整解码"))
                continue
            if "freeze_start:" in decode.stderr:
                findings.append(Finding(sid, "frozen_clip", "镜头存在持续冻结区间"))
                continue
        if mode == "ken_burns":
            findings.append(Finding(sid, "still_fallback", "关键帧动态化，不是图生视频",
                                    "block" if require_video_origin else "warn"))
        elif require_video_origin and mode in {None, "", "cached_unverified"}:
            findings.append(Finding(sid, "unverified_origin", "历史镜头缺少生成来源，需人工核对", "warn"))
    return findings


def verdict(path: Path, *, phase: str, shot_count: int, findings: list[Finding]) -> None:
    blocks = [f for f in findings if f.severity == "block"]
    payload = {"status": "blocked" if blocks else "ready", "phase": phase,
               "shot_count": shot_count, "findings": [asdict(f) for f in findings]}
    temp = path.with_suffix(".part")
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    if blocks:
        details = "；".join(f"{f.shot_id} {f.detail}".strip() for f in blocks[:6])
        if len(blocks) > 6:
            details += f"；其余 {len(blocks) - 6} 项见合成前校验"
        raise RuntimeError(f"合成前校验未通过：{details}")
