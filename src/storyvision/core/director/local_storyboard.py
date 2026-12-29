"""Local adapter for the pinned MIT Video Storyboard Skill (V11.4 Hardened).

V11.4 修复与增强：
1. 取消固定 90 秒超时，改为按视频时长、分辨率（含 4K）与抽帧数量动态计算超时；
2. 兼容 VFR 可变帧率与重复/异常 PTS，记录 pts_warnings 并单调化对齐，不再直接崩溃；
3. 安全处理视频首帧（pts[0]）与尾帧边界切点；
4. 对前后 0.1s 复核帧计算真实像素直方图/帧差，自动区分 hard_cut / transition / fast_motion / false_positive；
5. 支持临时目录自动清理、CSV/MD/XLSX/JSON 导出；
6. 提供 storyboard_to_director_conditions() 打通「参考视频 -> 反向分镜 -> 导演系统 -> PromptEngine -> 视频生成」闭环。
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
import csv
from fractions import Fraction
import json
from pathlib import Path
import re
from shutil import copyfile, rmtree
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from ._storyboard_vendor import video_storyboard as upstream

LOCAL = ["-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,matroska"]


def _compute_timeout(duration_s: float, width: int = 1920, height: int = 1080, target_frames: int = 16) -> int:
    """按视频时长、分辨率像素倍率和抽帧数量动态计算 FFmpeg 超时（秒）。"""
    pixels = max(1, width * height)
    res_factor = max(1.0, pixels / (1920.0 * 1080.0))
    est = 90.0 + duration_s * 1.5 * res_factor + target_frames * 0.6 * res_factor
    return int(max(90, min(600, round(est))))


def _run(args: list[str], limit: int = 120) -> str:
    p = subprocess.run(args, check=True, capture_output=True, encoding="utf-8", errors="replace", timeout=limit)
    return p.stdout


def _probe_clock_and_meta(video: Path) -> tuple[list[int], Fraction, Fraction, dict[str, Any]]:
    probe = json.loads(_run([
        "ffprobe", "-v", "error", *LOCAL, "-select_streams", "v:0",
        "-show_entries", "stream=time_base,duration_ts,width,height,r_frame_rate,avg_frame_rate:format=duration",
        "-of", "json", "-i", str(video),
    ], limit=90))
    duration = Fraction(probe["format"]["duration"])
    if duration <= 0 or duration > 1200:
        raise ValueError("本地反向分镜只接受非空且不超过20分钟的视频")
    stream = probe["streams"][0]
    tb = Fraction(stream["time_base"])
    width = int(stream.get("width") or 1920)
    height = int(stream.get("height") or 1080)
    is_vfr = str(stream.get("r_frame_rate") or "") != str(stream.get("avg_frame_rate") or "")
    if stream.get("duration_ts") is not None:
        duration = int(stream["duration_ts"]) * tb

    probe_timeout = _compute_timeout(float(duration), width, height, target_frames=16)
    index = json.loads(_run([
        "ffprobe", "-v", "error", *LOCAL, "-select_streams", "v:0",
        "-show_entries", "frame=best_effort_timestamp,pkt_dts",
        "-of", "json", "-i", str(video),
    ], limit=probe_timeout))

    raw_frames = index.get("frames") or []
    if not raw_frames:
        raise ValueError("视频帧缺少唯一递增 PTS")

    pts_warnings: list[str] = []
    pts: list[int] = []
    prev: int | None = None
    for idx, f in enumerate(raw_frames):
        val = f.get("best_effort_timestamp")
        if val is None:
            val = f.get("pkt_dts")
        if val is None:
            pts_warnings.append(f"frame {idx} missing PTS, synthesized monotonically")
            cur = (prev + 1) if prev is not None else 0
        else:
            cur = int(val)
            if prev is not None and cur <= prev:
                pts_warnings.append(f"non-monotonic/duplicate PTS at frame {idx}: {cur} <= {prev}")
                cur = prev + 1
        pts.append(cur)
        prev = cur

    meta = {
        "width": width,
        "height": height,
        "is_vfr": is_vfr,
        "r_frame_rate": stream.get("r_frame_rate"),
        "avg_frame_rate": stream.get("avg_frame_rate"),
        "pts_warnings": pts_warnings[:50],
        "pts_warning_count": len(pts_warnings),
    }
    return pts, tb, duration, meta


def _clock(video: Path) -> tuple[list[int], Fraction, Fraction]:
    pts, tb, duration, _ = _probe_clock_and_meta(video)
    return pts, tb, duration


def _selection(indices: list[int]) -> str:
    if len(indices) == 1:
        return f"eq(n,{indices[0]})"
    m = len(indices) // 2
    return f"if(lt(n,{indices[m]}),{_selection(indices[:m])},{_selection(indices[m:])})"


def _write_reviews(
    ff: str,
    video: Path,
    review_dir: Path,
    destinations: dict[int, list[Path]],
    *,
    timeout_s: int = 120,
) -> None:
    if not destinations:
        return
    indices = sorted(destinations)
    with TemporaryDirectory(prefix=".frames-", dir=review_dir) as tmp:
        directory = Path(tmp)
        filt = directory / "select.txt"
        filt.write_text(f"select='{_selection(indices)}',scale=480:-2", encoding="ascii")
        _run([
            ff, "-v", "error", "-y", "-nostdin", *LOCAL, "-i", str(video), "-map", "0:v:0",
            "-filter_script:v", str(filt), "-fps_mode", "passthrough", "-an",
            "-c:v", "mjpeg", "-q:v", "2", "-threads", "1",
            "-frames:v", str(len(indices)), str(directory / "%08d.jpg"),
        ], limit=timeout_s)
        frames = sorted(directory.glob("*.jpg"))
        if len(frames) != len(indices):
            raise RuntimeError(f"精确帧抽取数量与选中的原始帧不一致: got={len(frames)} expected={len(indices)}")
        for i, source in zip(indices, frames):
            for target in destinations[i]:
                copyfile(source, target)


def _classify_review_triplet(prev_path: Path, cur_path: Path, next_path: Path) -> dict[str, Any]:
    """根据前后 0.1s 复核帧的真实像素与直方图差异，区分硬切、转场、快速运动与误检。"""
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore

        a = cv2.imread(str(prev_path))
        b = cv2.imread(str(cur_path))
        c = cv2.imread(str(next_path))
        if a is None or b is None or c is None:
            return {"cut_type": "unclassified", "confidence": 0.0}
        a = cv2.resize(a, (160, 90))
        b = cv2.resize(b, (160, 90))
        c = cv2.resize(c, (160, 90))

        def _hist_diff(x: Any, y: Any) -> float:
            hx = cv2.calcHist([x], [0, 1, 2], None, [8, 8, 8], [0, 256, 0, 256, 0, 256])
            hy = cv2.calcHist([y], [0, 1, 2], None, [8, 8, 8], [0, 256, 0, 256, 0, 256])
            cv2.normalize(hx, hx)
            cv2.normalize(hy, hy)
            corr = float(cv2.compareHist(hx, hy, cv2.HISTCMP_CORREL))
            return max(0.0, min(1.0, 1.0 - corr))

        d_ab = _hist_diff(a, b)
        d_bc = _hist_diff(b, c)
        d_ac = _hist_diff(a, c)
        mad_ab = float(np.mean(np.abs(a.astype(np.float32) - b.astype(np.float32))) / 255.0)
        mad_bc = float(np.mean(np.abs(b.astype(np.float32) - c.astype(np.float32))) / 255.0)

        if d_ab >= 0.35 and d_bc < 0.22:
            cut_type, conf = "hard_cut", min(0.99, 0.65 + d_ab * 0.5)
        elif d_ab >= 0.16 and d_bc >= 0.16 and d_ac >= 0.28:
            cut_type, conf = "transition", min(0.95, 0.55 + d_ac * 0.4)
        elif mad_ab >= 0.12 and d_ab < 0.25:
            cut_type, conf = "fast_motion", min(0.9, 0.5 + mad_ab)
        elif d_ab < 0.12 and mad_ab < 0.08:
            cut_type, conf = "false_positive", min(0.95, 0.85 - d_ab)
        else:
            cut_type, conf = "hard_cut" if d_ab >= d_bc else "transition", 0.6

        return {
            "cut_type": cut_type,
            "confidence": round(conf, 3),
            "hist_diff_prev_cur": round(d_ab, 4),
            "hist_diff_cur_next": round(d_bc, 4),
            "pixel_mad_prev_cur": round(mad_ab, 4),
            "pixel_mad_cur_next": round(mad_bc, 4),
        }
    except Exception:
        return {"cut_type": "unclassified", "confidence": 0.0}


def build_generation_conditions(result: dict[str, Any], *, style_hint: str = "auto") -> dict[str, Any]:
    """将反向分镜分析结果转化为导演系统与 PromptEngine 可直接消费的结构化视觉规范与镜头规划。"""
    duration = float(Fraction(result["duration_exact"]))
    confirmed_cuts = [
        c for c in result.get("candidates", [])
        if (c.get("visual_classification") or {}).get("cut_type") in {"hard_cut", "transition", "unclassified"}
    ]
    boundaries = [0.0] + [float(Fraction(c["exact_seconds"])) for c in confirmed_cuts] + [duration]
    boundaries = sorted(set(round(b, 3) for b in boundaries if 0.0 <= b <= duration))
    if not boundaries or boundaries[0] > 0.0:
        boundaries.insert(0, 0.0)
    if boundaries[-1] < duration:
        boundaries.append(round(duration, 3))

    shots_plan: list[dict[str, Any]] = []
    for idx, (s0, s1) in enumerate(zip(boundaries, boundaries[1:]), 1):
        dur = round(max(0.2, s1 - s0), 2)
        shots_plan.append({
            "shot_id": f"REF_S{idx:02d}",
            "start_s": s0,
            "end_s": s1,
            "duration_s": dur,
            "pacing_role": "fast_cut" if dur < 2.0 else ("medium_beat" if dur <= 4.5 else "long_take"),
            "description": f"参考节奏镜头 {idx} ({s0:.1f}s-{s1:.1f}s)",
            "camera": "match reference camera rhythm",
            "shot_size": "medium wide",
        })

    avg_shot_s = round(duration / max(1, len(shots_plan)), 2)
    rhythm = "fast" if avg_shot_s < 2.2 else ("moderate" if avg_shot_s <= 4.5 else "contemplative")
    return {
        "source_name": result.get("source_name"),
        "style_hint": style_hint,
        "shot_count": len(shots_plan),
        "avg_shot_duration_s": avg_shot_s,
        "editing_rhythm": rhythm,
        "director_shots": shots_plan,
        "reference_only": True,
    }


def _probe_is_supported_video(video: Path) -> bool:
    """结合扩展名与真实 ffprobe 容器格式识别视频，不因扩展名改写（如 source.video）误拒合法文件。"""
    if video.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm", ".m4v"}:
        return True
    try:
        out = _run([
            "ffprobe", "-v", "error", "-show_entries", "format=format_name:stream=codec_type",
            "-of", "json", "-i", str(video),
        ], limit=15)
        info = json.loads(out)
        fmt = str((info.get("format") or {}).get("format_name") or "").lower()
        has_video = any(s.get("codec_type") == "video" for s in (info.get("streams") or []))
        supported = any(tok in fmt for tok in ("mp4", "mov", "matroska", "webm", "m4v", "avi"))
        return bool(has_video and supported)
    except Exception:
        return False


def analyze(
    video: Path,
    out: Path,
    level: str = "medium",
    reviewed: Path | None = None,
    max_frames: int = 48,
    *,
    cleanup_review_frames: bool = False,
) -> dict:
    video = video.resolve(strict=True)
    if not video.is_file() or not _probe_is_supported_video(video):
        raise ValueError("只接受本地 MP4/MOV/MKV/WebM 视频（已检查真实容器格式）")
    out.mkdir(parents=True, exist_ok=True)
    pts, tb, duration, meta = _probe_clock_and_meta(video)
    dyn_timeout = _compute_timeout(float(duration), meta["width"], meta["height"], target_frames=max_frames * 3)

    rc = upstream.main(["analyze", str(video), "--level", level, "--out", str(out), "--max-frames", str(max_frames)])
    if rc:
        raise RuntimeError(f"上游 analyze exit={rc}")
    cuts = json.loads((out / "cuts.json").read_text("utf-8"))
    ff = upstream.find_ffmpeg()
    vf = f"select='gt(scene,{cuts['threshold']:.2f})',showinfo"
    scan = subprocess.run(
        [ff, "-v", "info", "-nostats", "-nostdin", *LOCAL, "-copyts", "-i", str(video), "-map", "0:v:0", "-an", "-vf", vf, "-f", "null", "-"],
        capture_output=True, text=True, timeout=dyn_timeout, check=True,
    )
    cut_pts = sorted(set(int(p) for p in re.findall(r"\bn:\s*\d+\s+pts:\s*(-?\d+)", scan.stderr)))
    times = [(p - pts[0]) * tb for p in pts]
    clock = dict(zip(pts, range(len(pts))))
    review_dir = out / "cut-review"
    review_dir.mkdir(exist_ok=True)
    candidates: list[dict[str, Any]] = []
    destinations: dict[int, list[Path]] = defaultdict(list)
    ticks: dict[str, list] = defaultdict(list)
    boundary_skipped_pts: list[int] = []

    for raw in cut_pts:
        # 首帧与尾帧边界安全跳过，不再导致整片分析失败
        if raw == pts[0] or raw == pts[-1]:
            boundary_skipped_pts.append(raw)
            continue
        if raw in clock:
            idx = clock[raw]
        else:
            # VFR 或异常 PTS 情况下映射到最近的真实帧索引
            pos = bisect_left(pts, raw)
            if pos <= 0 or pos >= len(pts):
                boundary_skipped_pts.append(raw)
                continue
            idx = pos if abs(pts[pos] - raw) < abs(pts[pos - 1] - raw) else (pos - 1)
            if idx == 0 or idx >= len(pts) - 1:
                boundary_skipped_pts.append(raw)
                continue
        center = times[idx]
        row: dict[str, Any] = {
            "frame_index": idx,
            "pts": pts[idx],
            "exact_seconds": str(center),
            "timecode": upstream.fmt_tc(float(center)),
            "review_frames": [],
        }
        for delta in (Fraction(-1, 10), Fraction(0), Fraction(1, 10)):
            j = max(0, min(bisect_left(times, center + delta), len(times) - 1))
            f = review_dir / f"cut-{idx:06d}-{str(delta).replace('/', '_')}.jpg"
            destinations[j].append(f)
            row["review_frames"].append({
                "offset": str(delta),
                "frame_index": j,
                "pts": pts[j],
                "image": f.relative_to(out).as_posix(),
            })
        candidates.append(row)
        ticks[row["timecode"]].append((idx, center))

    extract_timeout = _compute_timeout(float(duration), meta["width"], meta["height"], target_frames=len(destinations))
    _write_reviews(ff, video, review_dir, destinations, timeout_s=extract_timeout)

    # 真实视觉复核分类（hard_cut / transition / fast_motion / false_positive）
    for row in candidates:
        rfs = row["review_frames"]
        if len(rfs) == 3:
            row["visual_classification"] = _classify_review_triplet(
                out / rfs[0]["image"], out / rfs[1]["image"], out / rfs[2]["image"]
            )

    first = upstream.fmt_tc(0)
    last = upstream.fmt_tc(float(duration))
    reviewed_rows = []
    rejected = []
    if reviewed is not None:
        with reviewed.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        errors, _, _ = upstream.validate_rows(rows, level, float(duration))
        if errors or rows[0]["start"] != first or rows[-1]["end"] != last:
            raise ValueError("审核 CSV 未闭合: " + "; ".join(errors))
        edges = [(0, Fraction(0))]
        for a, b in zip(rows, rows[1:]):
            if a["end"] != b["start"] or len(ticks[b["start"]]) != 1:
                raise ValueError("审核边界须映射到唯一精确候选帧")
            edges.append(ticks[b["start"]][0])
        edges.append((len(pts), duration))
        if any(b[0] <= a[0] or b[1] <= a[1] for a, b in zip(edges, edges[1:])):
            raise ValueError("审核镜头未按时间排序或切点未落在媒体区间")
        rejected = [c["frame_index"] for c in candidates if c["frame_index"] not in {e[0] for e in edges}]
        for line, a, b in zip(rows, edges, edges[1:]):
            reviewed_rows.append({
                **line,
                "start_frame": a[0],
                "end_frame_exclusive": b[0],
                "start_pts": pts[a[0]],
                "end_pts_exclusive": pts[b[0]] if b[0] < len(pts) else None,
                "start_seconds_exact": str(a[1]),
                "end_seconds_exact": str(b[1]),
            })
        upstream.write_csv(str(out / "storyboard.csv"), rows)
        for extension in ("md", "xlsx"):
            rc = upstream.main(["export", str(out / "storyboard.csv"), "--format", extension, "--out", str(out / f"storyboard.{extension}")])
            if rc:
                raise RuntimeError(f"{extension} export exit={rc}")

    result: dict[str, Any] = {
        "schema_version": 2,
        "source_name": video.name,
        "analysis_level": level,
        "review_state": "reviewed_csv" if reviewed is not None else "auto_classified",
        "time_base": str(tb),
        "duration_exact": str(duration),
        "frame_count": len(pts),
        "video_meta": meta,
        "dynamic_timeout_s": dyn_timeout,
        "boundary_skipped_pts": boundary_skipped_pts,
        "candidates": candidates,
        "excluded_candidate_frames": rejected,
        "shots": reviewed_rows,
    }
    result["generation_conditions"] = build_generation_conditions(result)
    (out / "storyboard.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", "utf-8")

    if cleanup_review_frames and review_dir.exists():
        rmtree(review_dir, ignore_errors=True)
    return result
