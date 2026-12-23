#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
video_storyboard.py — 0.1s-precision storyboard helper for sample videos.

Subcommands:
  analyze   Extract metadata, detect candidate cuts, sample frames, build contact
            sheets and a draft CSV for a chosen detail level (low / medium / high).
  frame     Extract one frame at an exact timestamp (for boundary checks).
  validate  Validate a storyboard CSV: 0.1s timecodes, continuity, required fields.
  export    Convert a storyboard CSV to Markdown or XLSX.

Requires: Python 3.9+, ffmpeg, Pillow. XLSX export additionally needs openpyxl.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VERSION = "1.0.0"

LEVELS = {
    "low": {
        "label": "低",
        "sample_fps": 0.5,
        "merge_min": 8.0,
        "threshold": 0.35,
        "recommended_per_min": (2, 8),
        "note": "章节/段落级；只保留关键镜头，合并连续小切；目标单镜 8–20s。",
    },
    "medium": {
        "label": "中",
        "sample_fps": 1.0,
        "merge_min": 3.0,
        "threshold": 0.30,
        "recommended_per_min": (8, 20),
        "note": "默认；保留主要镜头，合并 0.5s 以下碎片/闪切；目标单镜 3–8s。",
    },
    "high": {
        "label": "高",
        "sample_fps": 2.0,
        "merge_min": 0.4,
        "threshold": 0.25,
        "recommended_per_min": (20, 50),
        "note": "逐镜头；每个硬切和重要动作节点都保留，最短约 0.3–0.5s 的插入镜头也保留。",
    },
}

CSV_COLUMNS = [
    "shot_id", "start", "end", "duration", "shot_size", "camera_move",
    "visual_action", "audio_dialogue", "transition", "notes",
]
REQUIRED_COLUMNS = ["shot_id", "start", "end", "duration", "shot_size",
                    "camera_move", "visual_action", "audio_dialogue", "transition", "notes"]


# ------------------------------------------------------------------ utils ----
def find_ffmpeg(explicit: str | None = None) -> str:
    candidates = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("FFMPEG_PATH"):
        candidates.append(os.environ["FFMPEG_PATH"])
    candidates.append(shutil.which("ffmpeg") or "")
    try:
        import imageio_ffmpeg  # type: ignore
        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    raise SystemExit(
        "找不到 ffmpeg。请安装 ffmpeg 并加入 PATH，或用 --ffmpeg 指定路径，"
        "或 pip install imageio-ffmpeg。"
    )


def run(cmd: list[str], check: bool = False) -> subprocess.CompletedProcess:
    if "-i" in cmd:
        idx = cmd.index("-i")
        cmd = [*cmd[:idx], "-nostdin", "-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,matroska", *cmd[idx:]]
    return subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", check=check,
    )


def fmt_tc(seconds: float) -> str:
    """Format as HH:MM:SS.s (always one decimal place)."""
    seconds = max(0.0, round(float(seconds) + 1e-9, 1))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds - h * 3600 - m * 60
    return f"{h:02d}:{m:02d}:{s:04.1f}"


def parse_tc(value: str):
    """Return (seconds, decimals_in_input). Accepts HH:MM:SS.s, MM:SS.s or seconds."""
    s = str(value).strip()
    if not s:
        raise ValueError("empty timecode")
    if ":" in s:
        parts = s.split(":")
        if len(parts) == 3:
            h, m, sec = parts
            hours = int(h)
            minutes = int(m)
            seconds = float(sec)
            total = hours * 3600 + minutes * 60 + seconds
            decimals = len(sec.split(".")[1]) if "." in sec else 0
        elif len(parts) == 2:
            m, sec = parts
            total = int(m) * 60 + float(sec)
            decimals = len(sec.split(".")[1]) if "." in sec else 0
        else:
            raise ValueError(f"bad timecode: {value}")
        return round(total, 3), decimals
    decimals = len(s.split(".")[1]) if "." in s else 0
    return round(float(s), 3), decimals


def load_csv(path: str) -> list[dict]:
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise SystemExit(f"空 CSV: {path}")
        missing = [c for c in REQUIRED_COLUMNS if c not in reader.fieldnames]
        if missing:
            raise SystemExit(f"CSV 缺少列: {', '.join(missing)}")
        rows = [dict(r) for r in reader if any((v or "").strip() for v in r.values())]
    return rows


def write_csv(path: str, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in CSV_COLUMNS})


# ------------------------------------------------------------------ probe ----
def probe_video(ffmpeg: str, video: str) -> dict:
    p = run([ffmpeg, "-hide_banner", "-i", video])
    log = p.stderr or ""
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", log)
    if not m:
        raise SystemExit(f"无法读取视频时长（文件可能损坏或不是视频）:\n{log[-1200:]}")
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    vm = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", log)
    width = int(vm.group(1)) if vm else 0
    height = int(vm.group(2)) if vm else 0
    fm = re.search(r"([\d.]+)\s+fps", log)
    fps = float(fm.group(1)) if fm else 30.0
    return {"duration": round(duration, 2), "width": width, "height": height, "fps": fps}


def detect_cuts(ffmpeg: str, video: str, threshold: float, duration: float) -> list[float]:
    """Hard-cut candidates from ffmpeg scene filter/showinfo. Rounded to 0.1s."""
    vf = f"select='gt(scene,{threshold:.2f})',showinfo"
    p = run([ffmpeg, "-hide_banner", "-nostats", "-i", video, "-an", "-vf", vf,
             "-f", "null", "-"])
    log = p.stderr or ""
    found = []
    for m in re.finditer(r"pts_time:([0-9]+(?:\.[0-9]+)?)", log):
        t = float(m.group(1))
        if 0.25 < t < duration - 0.25:
            found.append(round(t + 1e-9, 1))
    found = sorted(set(found))
    # collapse candidates that round/map to the same 0.1s tick or sit 0.1s apart
    cleaned = []
    for t in found:
        if not cleaned or t - cleaned[-1] >= 0.2:
            cleaned.append(t)
    return cleaned


# ------------------------------------------------------------ contact sheet --
def get_font(size: int):
    from PIL import ImageFont
    candidates = []
    win = os.environ.get("WINDIR")
    if win:
        candidates += [os.path.join(win, "Fonts", "arialbd.ttf"),
                       os.path.join(win, "Fonts", "arial.ttf")]
    candidates += [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def extract_one(ffmpeg: str, video: str, t: float, out: str, width: int = 480) -> bool:
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
           "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1", "-q:v", "3",
           "-vf", f"scale={width}:-2", out]
    p = run(cmd)
    return p.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 500


def make_sheets(samples: list[tuple[float, str]], out_dir: str, cols: int = 4, rows: int = 4) -> list[str]:
    from PIL import Image, ImageDraw
    tw, th = 480, 270
    font = get_font(20)
    os.makedirs(out_dir, exist_ok=True)
    sheets = []
    per = cols * rows
    for si in range(0, len(samples), per):
        batch = samples[si:si + per]
        sheet = Image.new("RGB", (cols * tw, rows * th), (18, 18, 18))
        d = ImageDraw.Draw(sheet)
        for k, (t, img_path) in enumerate(batch):
            try:
                im = Image.open(img_path).convert("RGB")
                im.thumbnail((tw, th), Image.LANCZOS)
            except Exception:
                im = Image.new("RGB", (tw, th), (35, 35, 35))
            x = (k % cols) * tw
            y = (k // cols) * th
            sheet.paste(im, (x + (tw - im.width) // 2, y + (th - im.height) // 2))
            label = fmt_tc(t)
            box = d.textbbox((0, 0), label, font=font)
            bw = box[2] - box[0]
            d.rectangle([x + 6, y + 6, x + 18 + bw, y + 34], fill=(0, 0, 0))
            d.text((x + 12, y + 8), label, font=font, fill=(255, 235, 59))
        p = os.path.join(out_dir, f"sheet_{len(sheets) + 1:02d}.jpg")
        sheet.save(p, quality=86)
        sheets.append(p)
    return sheets


# ----------------------------------------------------------------- analyze ---
def segments_from_cuts(cuts: list[float], duration: float, min_len: float) -> list[tuple[float, float]]:
    """Greedy grouping of cut boundaries into at least min_len segments."""
    duration = round(duration + 1e-9, 1)
    cuts = [c for c in cuts if 0.05 < c < duration - 0.05]
    boundaries = [0.0] + cuts + [duration]
    segs = []
    start = 0.0
    for b in boundaries[1:]:
        if b - start < min_len - 1e-9 and b < duration - 1e-9:
            continue
        segs.append((round(start, 1), round(b, 1)))
        start = b
    if not segs or abs(segs[-1][1] - duration) > 0.05:
        if segs and start < duration:
            segs[-1] = (segs[-1][0], duration)
        else:
            segs.append((0.0, duration))
    return segs


def cmd_analyze(args) -> int:
    ffmpeg = find_ffmpeg(args.ffmpeg)
    video = str(Path(args.video).resolve())
    if not Path(video).exists():
        raise SystemExit(f"视频不存在: {video}")
    meta = probe_video(ffmpeg, video)
    level = args.level
    cfg = LEVELS[level]
    threshold = args.threshold if args.threshold is not None else cfg["threshold"]
    out_dir = Path(args.out).resolve()
    frames_dir = out_dir / "frames"
    sheets_dir = out_dir / "sheets"
    out_dir.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(exist_ok=True)
    sheets_dir.mkdir(exist_ok=True)

    print(f"视频: {meta['duration']:.1f}s | {meta['width']}x{meta['height']} | {meta['fps']:.2f} fps")
    print(f"详细度: {level} — {cfg['note']}")
    print(f"检测硬切候选 (scene>{threshold:.2f}) ...")
    cuts = detect_cuts(ffmpeg, video, threshold, meta["duration"])
    print(f"候选切点: {len(cuts)}")

    # sample frames for contact sheets
    step = 1.0 / cfg["sample_fps"]
    n = int(max(0, (meta["duration"] - 0.05) * cfg["sample_fps"])) + 1
    times = [round(i * step, 3) for i in range(n) if i * step < meta["duration"] - 0.02]
    if len(times) > args.max_frames:
        # keep evenly spaced samples when the video is long
        stride = math.ceil(len(times) / args.max_frames)
        times = times[::stride]
        print(f"采样帧过多，已等间隔抽样为 {len(times)} 帧（上限 {args.max_frames}）")

    def job(item):
        i, t = item
        path = str(frames_dir / f"f_{i:05d}_{t:08.2f}.jpg")
        ok = extract_one(ffmpeg, video, t, path, width=480)
        return (t, path) if ok else None

    samples = []
    with ThreadPoolExecutor(max_workers=min(4, (os.cpu_count() or 2))) as ex:
        for res in ex.map(job, enumerate(times)):
            if res:
                samples.append(res)
    samples.sort(key=lambda x: x[0])
    sheets = make_sheets(samples, str(sheets_dir))
    print(f"采样帧: {len(samples)} | 联系表: {len(sheets)} 张 ({sheets_dir})")

    # draft CSV from greedy grouping of candidate cuts
    segs = segments_from_cuts(cuts, meta["duration"], cfg["merge_min"])
    draft = []
    for i, (a, b) in enumerate(segs, start=1):
        draft.append({
            "shot_id": f"{i:02d}",
            "start": fmt_tc(a), "end": fmt_tc(b), "duration": f"{b - a:.1f}",
            "shot_size": "", "camera_move": "", "visual_action": "",
            "audio_dialogue": "", "transition": "", "notes": "",
        })
    draft_path = out_dir / "draft.csv"
    write_csv(str(draft_path), draft)

    # outputs
    meta_out = dict(meta, level=level, scene_threshold=threshold,
                    sample_fps=cfg["sample_fps"], frames=len(samples),
                    sheets=len(sheets), candidate_cuts=len(cuts),
                    draft_shots=len(draft), version=VERSION)
    (out_dir / "meta.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "cuts.json").write_text(json.dumps({
        "video": video, "duration": meta["duration"], "level": level,
        "threshold": threshold, "cuts": cuts,
        "draft_segments": [{"start": fmt_tc(a), "end": fmt_tc(b)} for a, b in segs],
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Storyboard analysis report",
        "",
        f"- Video: `{Path(video).name}`",
        f"- Duration: {fmt_tc(meta['duration'])} ({meta['duration']:.1f}s) | {meta['width']}x{meta['height']} | {meta['fps']:.2f} fps",
        f"- Detail level: **{level}** ({cfg['label']}) — {cfg['note']}",
        f"- Scene-cut threshold: {threshold:.2f} | candidates: {len(cuts)}",
        f"- Sample rate: {cfg['sample_fps']} fps | frames: {len(samples)} | contact sheets: {len(sheets)}",
        f"- Auto draft: {len(draft)} shots (greedy merge min {cfg['merge_min']}s). **This is only a draft.**",
        "",
        "## Candidate cuts (rounded to 0.1s)",
        "",
        ", ".join(fmt_tc(t) for t in cuts) if cuts else "(none detected — verify manually)",
        "",
        "## Contact sheets",
        "",
        *[f"- `{Path(p).name}`" for p in sheets],
        "",
        "## Next steps",
        "",
        "1. Inspect the contact sheets and confirm every cut with `frame` at t-0.1 / t / t+0.1.",
        "2. Fill `draft.csv` or build a new CSV from verified shots; see SKILL.md.",
        "3. Run `validate` and then `export --format md` (or `xlsx`).",
    ]
    report = out_dir / "report.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"草稿: {draft_path} ({len(draft)} 镜) | 报告: {report}")
    print(f"联系表: {sheets_dir}")
    print("下一步: 人工/视觉核对候选切点，再填写 draft.csv，最后 validate。")
    return 0


# ------------------------------------------------------------------- frame ---
def cmd_frame(args) -> int:
    ffmpeg = find_ffmpeg(args.ffmpeg)
    t, _ = parse_tc(args.time)
    out = str(Path(args.out).resolve())
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    ok = extract_one(ffmpeg, str(Path(args.video).resolve()), t, out, width=args.width)
    if not ok:
        raise SystemExit(f"提取失败: t={t}")
    print(f"{fmt_tc(t)} -> {out}")
    return 0


# ---------------------------------------------------------------- validation -
def validate_rows(rows: list[dict], level: str | None = None, duration: float | None = None):
    errors, warnings = [], []
    seen = set()
    parsed = []
    for i, row in enumerate(rows, start=2):  # header line is 1
        sid = (row.get("shot_id") or "").strip()
        if not sid:
            errors.append(f"第 {i} 行: shot_id 为空")
            continue
        if sid in seen:
            errors.append(f"第 {i} 行: shot_id 重复 ({sid})")
        seen.add(sid)
        try:
            start, ds = parse_tc(row.get("start", ""))
            end, de = parse_tc(row.get("end", ""))
        except Exception as e:
            errors.append(f"第 {i} 行: 时间码格式错误 ({e})")
            continue
        if ds > 1 or de > 1:
            errors.append(f"第 {i} 行: 时间码超过 0.1s 精度 ({row.get('start')} → {row.get('end')})")
        if ds == 0 or de == 0:
            warnings.append(f"第 {i} 行: 时间码没有 1 位小数")
        if end <= start:
            errors.append(f"第 {i} 行: end <= start ({start} → {end})")
        try:
            dur = float(str(row.get("duration", "")).strip())
        except Exception:
            errors.append(f"第 {i} 行: duration 不是数字")
            dur = end - start
        if abs(dur - (end - start)) > 0.06:
            errors.append(f"第 {i} 行: duration {dur:.1f} 与 end-start {end - start:.1f} 不一致")
        for field, label in (("shot_size", "景别"), ("camera_move", "运镜"), ("visual_action", "画面/动作")):
            if not (row.get(field) or "").strip():
                errors.append(f"第 {i} 行: {label} ({field}) 为空")
        if not (row.get("audio_dialogue") or "").strip():
            warnings.append(f"第 {i} 行: audio_dialogue 为空（无对白/音乐可写“—”或“无”）")
        parsed.append((start, end, dur, sid))
    if not parsed:
        errors.append("没有任何镜头行")
        return errors, warnings, {}
    parsed.sort(key=lambda x: (x[0], x[1]))
    if abs(parsed[0][0] - 0.0) > 0.05:
        errors.append(f"第一镜起点不是 0.0s（当前 {parsed[0][0]:.1f}s）")
    for j in range(1, len(parsed)):
        prev_end = parsed[j - 1][1]
        cur_start = parsed[j][0]
        if abs(cur_start - prev_end) > 0.05:
            kind = "空隙" if cur_start > prev_end else "重叠"
            errors.append(f"{kind}: {fmt_tc(prev_end)} → {fmt_tc(cur_start)} 不连续")
    last_end = max(p[1] for p in parsed)
    if duration is not None:
        if abs(last_end - duration) > 0.15:
            errors.append(f"最后一镜结束 {last_end:.1f}s 与视频时长 {duration:.1f}s 不一致")
    total = last_end - parsed[0][0]
    per_min = len(parsed) / (total / 60.0) if total > 0 else 0
    stats = {
        "shots": len(parsed), "start": parsed[0][0], "end": last_end, "total": total,
        "per_min": per_min, "avg": total / len(parsed), "min": min(p[2] for p in parsed),
        "max": max(p[2] for p in parsed),
    }
    if level and level in LEVELS:
        lo, hi = LEVELS[level]["recommended_per_min"]
        if not (lo <= per_min <= hi):
            warnings.append(f"镜头密度 {per_min:.1f} 镜/分钟 不在 {level} 建议区间 {lo}–{hi} 内（可接受，仅提示）")
    return errors, warnings, stats


def cmd_validate(args) -> int:
    rows = load_csv(args.csv)
    duration = float(args.duration) if args.duration is not None else None
    errors, warnings, stats = validate_rows(rows, args.level, duration)
    print(f"镜头: {stats.get('shots', 0)} | 时长: {stats.get('total', 0):.1f}s | {stats.get('per_min', 0):.1f} 镜/分钟 "
          f"| 平均 {stats.get('avg', 0):.1f}s | 最短 {stats.get('min', 0):.1f}s | 最长 {stats.get('max', 0):.1f}s")
    for w in warnings:
        print("WARN:", w)
    for e in errors:
        print("ERROR:", e)
    if errors:
        print(f"FAILED: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"OK: 0 error(s), {len(warnings)} warning(s)")
    return 0


# ------------------------------------------------------------------- export --
def md_escape(text: str) -> str:
    return (str(text or "").replace("|", "\\|").replace("\n", "<br>").strip() or "—")


def cmd_export(args) -> int:
    rows = load_csv(args.csv)
    errors, warnings, stats = validate_rows(rows)
    if errors:
        print("导出前校验失败:", file=sys.stderr)
        for e in errors:
            print("ERROR:", e, file=sys.stderr)
        return 1
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    title = args.title or "分镜脚本"
    if args.format == "md":
        lines = [f"# {title}", "",
                 f"共 {stats['shots']} 镜 ｜ 时长 {stats['total']:.1f}s ｜ 平均 {stats['avg']:.1f}s/镜",
                 "", "| 镜号 | 入点 | 出点 | 时长 | 景别 | 运镜 | 画面 / 动作 | 声音 / 台词 | 转场 | 备注 |",
                 "|---|---|---|---:|---|---|---|---|---|---|"]
        for r in rows:
            lines.append("| " + " | ".join([
                md_escape(r.get("shot_id")), md_escape(r.get("start")), md_escape(r.get("end")),
                md_escape(r.get("duration")), md_escape(r.get("shot_size")), md_escape(r.get("camera_move")),
                md_escape(r.get("visual_action")), md_escape(r.get("audio_dialogue")),
                md_escape(r.get("transition")), md_escape(r.get("notes")),
            ]) + " |")
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif args.format == "xlsx":
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Border, Side, Alignment
            from openpyxl.utils import get_column_letter
        except Exception:
            print("XLSX 导出需要 openpyxl：pip install openpyxl", file=sys.stderr)
            return 1
        wb = Workbook()
        ws = wb.active
        ws.title = "分镜脚本"
        ws.sheet_view.showGridLines = False
        headers = ["镜号", "入点", "出点", "时长(s)", "景别", "运镜", "画面 / 动作", "声音 / 台词", "转场", "备注"]
        widths = [8, 12, 12, 8, 14, 28, 56, 30, 18, 34]
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
        dark = "1F1F1F"; ink = "171717"; border_color = "D9D9D9"
        thin = Side(style="thin", color=border_color)
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
        ws.cell(1, 1, title).font = Font(name="Microsoft YaHei", size=18, bold=True, color="FFFFFF")
        ws.cell(1, 1).fill = PatternFill("solid", fgColor=dark)
        ws.cell(1, 1).alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[1].height = 32
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))
        ws.cell(2, 1, f"共 {stats['shots']} 镜 ｜ 时长 {stats['total']:.1f}s ｜ 平均 {stats['avg']:.1f}s/镜 ｜ 时间码精度 0.1s").font = Font(name="Microsoft YaHei", size=9, color="666666")
        ws.cell(2, 1).alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for j, h in enumerate(headers, start=1):
            c = ws.cell(3, j, h)
            c.font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=dark)
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = border
        ws.row_dimensions[3].height = 30
        for i, r in enumerate(rows, start=4):
            vals = [r.get("shot_id"), r.get("start"), r.get("end"), r.get("duration"), r.get("shot_size"),
                    r.get("camera_move"), r.get("visual_action"), r.get("audio_dialogue"),
                    r.get("transition"), r.get("notes")]
            for j, v in enumerate(vals, start=1):
                c = ws.cell(i, j, v)
                if isinstance(v, str):
                    c.data_type = "s"
                c.font = Font(name="Microsoft YaHei", size=9.5, color=ink)
                c.alignment = Alignment(horizontal="center" if j in (1, 2, 3, 4) else "left",
                                        vertical="center", wrap_text=True)
                c.border = border
                c.fill = PatternFill("solid", fgColor="FFFFFF" if i % 2 == 0 else "FAFAF8")
            ws.row_dimensions[i].height = 48
        ws.freeze_panes = "A4"
        ws.auto_filter.ref = f"A3:J{3 + len(rows)}"
        wb.save(str(out))
    else:
        raise SystemExit("未知格式")
    print(f"已导出: {out}")
    return 0


# ---------------------------------------------------------------------- cli --
def build_parser():
    ap = argparse.ArgumentParser(
        description="0.1s 精度样片分镜助手：低/中/高详细度。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例: python video_storyboard.py analyze demo.mp4 --level medium --out storyboard_work",
    )
    ap.add_argument("--version", action="version", version=f"video_storyboard {VERSION}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="提取元数据、候选切点、采样帧、联系表与 draft.csv")
    p.add_argument("video")
    p.add_argument("--level", choices=["low", "medium", "high"], default="medium")
    p.add_argument("--out", default="storyboard_work")
    p.add_argument("--ffmpeg", default=None)
    p.add_argument("--threshold", type=float, default=None, help="scene 阈值 0-1（默认随详细度）")
    p.add_argument("--max-frames", type=int, default=360)
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("frame", help="按精确时间抽一帧，用于核对切点")
    p.add_argument("video")
    p.add_argument("--time", required=True, help="秒或时间码")
    p.add_argument("--out", required=True)
    p.add_argument("--ffmpeg", default=None)
    p.add_argument("--width", type=int, default=960)
    p.set_defaults(func=cmd_frame)

    p = sub.add_parser("validate", help="校验分镜 CSV：0.1s 精度、连续性、必填项")
    p.add_argument("csv")
    p.add_argument("--level", choices=["low", "medium", "high"], default=None)
    p.add_argument("--duration", type=float, default=None)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("export", help="把校验通过的分镜 CSV 导出为 Markdown 或 XLSX")
    p.add_argument("csv")
    p.add_argument("--format", choices=["md", "xlsx"], default="md")
    p.add_argument("--out", required=True)
    p.add_argument("--title", default=None)
    p.set_defaults(func=cmd_export)
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
