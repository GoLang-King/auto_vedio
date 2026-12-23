"""Local adapter for the pinned MIT Video Storyboard Skill."""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
import csv
from fractions import Fraction
import json
from pathlib import Path
import re
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from ._storyboard_vendor import video_storyboard as upstream

LOCAL = ["-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,matroska"]


def _run(args: list[str], limit: int = 90) -> str:
    p = subprocess.run(args, check=True, capture_output=True, encoding="utf-8", errors="replace", timeout=limit)
    return p.stdout


def _clock(video: Path) -> tuple[list[int], Fraction, Fraction]:
    probe = json.loads(_run(["ffprobe", "-v", "error", *LOCAL, "-select_streams", "v:0",
        "-show_entries", "stream=time_base,duration_ts:format=duration", "-of", "json", "-i", str(video)]))
    duration = Fraction(probe["format"]["duration"])
    if duration <= 0 or duration > 1200:
        raise ValueError("本地反向分镜只接受非空且不超过20分钟的视频")
    stream = probe["streams"][0]
    tb = Fraction(stream["time_base"])
    if stream.get("duration_ts") is not None:
        duration = int(stream["duration_ts"]) * tb
    index = json.loads(_run(["ffprobe", "-v", "error", *LOCAL, "-select_streams", "v:0",
        "-show_entries", "frame=best_effort_timestamp", "-of", "json", "-i", str(video)]))
    pts = [int(f["best_effort_timestamp"]) for f in index["frames"]]
    if not pts or any(a >= b for a,b in zip(pts, pts[1:])):
        raise ValueError("视频帧缺少唯一递增 PTS")
    return pts, tb, duration


def _selection(indices: list[int]) -> str:
    if len(indices) == 1:
        return f"eq(n,{indices[0]})"
    m = len(indices) // 2
    return f"if(lt(n,{indices[m]}),{_selection(indices[:m])},{_selection(indices[m:])})"


def _write_reviews(ff: str, video: Path, review_dir: Path, destinations: dict[int, list[Path]]) -> None:
    if not destinations:
        return
    indices = sorted(destinations)
    with TemporaryDirectory(prefix=".frames-", dir=review_dir) as tmp:
        directory = Path(tmp)
        filt = directory / "select.txt"
        filt.write_text(f"select='{_selection(indices)}',scale=480:-2", encoding="ascii")
        _run([ff,"-v","error","-y","-nostdin",*LOCAL,"-i",str(video),"-map","0:v:0",
              "-filter_script:v",str(filt),"-fps_mode","passthrough","-an","-c:v","mjpeg","-q:v","2","-threads","1",
              "-frames:v",str(len(indices)),str(directory/"%08d.jpg")], limit=90)
        frames = sorted(directory.glob("*.jpg"))
        if len(frames) != len(indices):
            raise RuntimeError("精确帧抽取数量与选中的原始帧不一致")
        for i, source in zip(indices, frames):
            for target in destinations[i]:
                copyfile(source, target)


def analyze(video: Path, out: Path, level: str = "medium", reviewed: Path | None = None,
            max_frames: int = 48) -> dict:
    video = video.resolve(strict=True)
    if not video.is_file() or video.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm", ".m4v"}:
        raise ValueError("只接受本地 MP4/MOV/MKV/WebM 视频")
    pts, tb, duration = _clock(video)
    rc = upstream.main(["analyze", str(video), "--level", level, "--out", str(out),
                        "--max-frames", str(max_frames)])
    if rc:
        raise RuntimeError(f"上游 analyze exit={rc}")
    cuts = json.loads((out / "cuts.json").read_text("utf-8"))
    ff = upstream.find_ffmpeg()
    vf = f"select='gt(scene,{cuts['threshold']:.2f})',showinfo"
    scan = subprocess.run([ff, "-v", "info", "-nostats", "-nostdin", *LOCAL,
        "-copyts", "-i", str(video), "-map", "0:v:0", "-an", "-vf", vf, "-f", "null", "-"],
        capture_output=True, text=True, timeout=90, check=True)
    cut_pts = sorted(set(int(p) for p in re.findall(r"\bn:\s*\d+\s+pts:\s*(-?\d+)", scan.stderr)))
    time = [(p-pts[0])*tb for p in pts]
    clock = dict(zip(pts, range(len(pts))))
    review_dir = out / "cut-review"
    review_dir.mkdir(exist_ok=True)
    candidates = []
    destinations: dict[int, list[Path]] = defaultdict(list)
    ticks: dict[str, list] = defaultdict(list)
    for raw in cut_pts:
        if raw not in clock or raw == pts[0]:
            raise ValueError("FFmpeg 切点与 FFprobe 帧索引不能对齐")
        idx = clock[raw]
        center = time[idx]
        row = {"frame_index":idx, "pts": raw, "exact_seconds": str(center),
               "timecode":upstream.fmt_tc(float(center)), "review_frames":[]}
        for delta in (Fraction(-1,10), Fraction(0), Fraction(1,10)):
            j = min(bisect_left(time, center+delta),len(time)-1)
            f = review_dir/f"cut-{idx:06d}-{str(delta).replace('/','_')}.jpg"
            destinations[j].append(f)
            row["review_frames"].append({"offset": str(delta), "frame_index":j,"pts":pts[j],
                                        "image":f.relative_to(out).as_posix()})
        candidates.append(row)
        ticks[row["timecode"]].append((idx,center))
    _write_reviews(ff, video, review_dir, destinations)
    first = upstream.fmt_tc(0)
    last = upstream.fmt_tc(float(duration))
    reviewed_rows = []
    rejected = []
    if reviewed is not None:
        with reviewed.open(encoding="utf-8-sig",newline="") as handle:
            rows = list(csv.DictReader(handle))
        errors, _, _ = upstream.validate_rows(rows,level,float(duration))
        if errors or rows[0]["start"] != first or rows[-1]["end"] != last:
            raise ValueError("审核 CSV 未闭合: "+ "; ".join(errors))
        edges = [(0,Fraction(0))]
        for a,b in zip(rows,rows[1:]):
            if a["end"] != b["start"] or len(ticks[b["start"]]) != 1:
                raise ValueError("审核边界须映射到唯一精确候选帧")
            edges.append(ticks[b["start"]][0])
        edges.append((len(pts),duration))
        if any(b[0]<=a[0] or b[1]<=a[1] for a,b in zip(edges,edges[1:])):
            raise ValueError("审核镜头未按时间排序或切点未落在媒体区间")
        rejected = [c["frame_index"] for c in candidates if c["frame_index"] not in {e[0] for e in edges}]
        for line,a,b in zip(rows,edges,edges[1:]):
            reviewed_rows.append({**line,"start_frame":a[0],"end_frame_exclusive":b[0],
                "start_pts":pts[a[0]],"end_pts_exclusive":pts[b[0]] if b[0]<len(pts) else None,
                "start_seconds_exact":str(a[1]),"end_seconds_exact":str(b[1])})
        upstream.write_csv(str(out/"storyboard.csv"),rows)
        for extension in ("md","xlsx"):
            rc=upstream.main(["export",str(out/"storyboard.csv"),"--format",extension,
                               "--out",str(out/f"storyboard.{extension}")])
            if rc:
                raise RuntimeError(f"{extension} export exit={rc}")
    result = {"schema_version":1,"source_name":video.name,"analysis_level":level,
              "review_state":"reviewed_csv" if reviewed is not None else "unreviewed",
              "time_base":str(tb),"duration_exact":str(duration),"frame_count":len(pts),
              "candidates":candidates,"excluded_candidate_frames":rejected,"shots":reviewed_rows,
              "generation_conditions":None}
    (out/"storyboard.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n","utf-8")
    return result
