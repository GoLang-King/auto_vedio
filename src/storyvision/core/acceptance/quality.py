"""内容级质检：占位图 / 冻结 / 闪烁 / 音频电平 / 字幕溢出 / 音画同步。

与 technical.py 的技术检查互补：
- technical.py 管"文件能不能播"
- quality.py 管"内容是不是真的"
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""
    value: float | str | None = None


@dataclass
class QCReport:
    target: str
    checks: list[Check] = field(default_factory=list)

    def add(self, name: str, status: str, detail: str = "", value=None) -> None:
        self.checks.append(Check(name, status, detail, value))

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if c.status == FAIL]

    @property
    def warned(self) -> list[Check]:
        return [c for c in self.checks if c.status == WARN]

    @property
    def ok(self) -> bool:
        return not self.failed

    def to_dict(self) -> dict:
        return {
            "target": self.target,
            "verdict": PASS if self.ok else FAIL,
            "counts": {
                PASS: sum(1 for c in self.checks if c.status == PASS),
                WARN: len(self.warned),
                FAIL: len(self.failed),
            },
            "checks": [asdict(c) for c in self.checks],
        }

    def write(self, json_path: Path, md_path: Path) -> None:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        lines = [
            f"# 质检报告：{Path(self.target).name}",
            "",
            f"**结论：{'PASS' if self.ok else 'FAIL'}**",
            "",
            "| 检查项 | 结果 | 说明 |",
            "|---|---|---|",
        ]
        for c in self.checks:
            icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌"}.get(c.status, "?")
            lines.append(f"| {c.name} | {icon} {c.status} | {c.detail} |")
        if self.failed:
            lines += ["", "## 失败项", ""]
            for c in self.failed:
                lines.append(f"- **{c.name}**：{c.detail}")
        md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _ffprobe_streams(path: Path) -> list[dict]:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, errors="replace", timeout=60,
    )
    try:
        return json.loads(p.stdout).get("streams", [])
    except json.JSONDecodeError:
        return []


def check_integrity(path: Path, rep: QCReport) -> None:
    """文件可解码 + 流齐备 + 分辨率/帧率合理。"""
    if not path.exists() or path.stat().st_size < 10_000:
        rep.add("文件完整性", FAIL, f"不存在或过小: {path}")
        return
    streams = _ffprobe_streams(path)
    if not streams:
        rep.add("文件完整性", FAIL, "ffprobe 读不出流")
        return
    rep.add("文件完整性", PASS, f"{path.stat().st_size / 1e6:.1f} MB")

    v = [s for s in streams if s.get("codec_type") == "video"]
    a = [s for s in streams if s.get("codec_type") == "audio"]
    rep.add("视频流", PASS if v else FAIL,
            f"{v[0].get('codec_name')} {v[0].get('width')}x{v[0].get('height')}" if v else "缺失")
    rep.add("音频流", PASS if a else FAIL,
            f"{a[0].get('codec_name')} {a[0].get('sample_rate')}Hz" if a else "缺失")

    if v:
        w, h = int(v[0].get("width", 0)), int(v[0].get("height", 0))
        rep.add("分辨率", PASS if (w >= 480 and h >= 480) else WARN, f"{w}x{h}")
        num, den = v[0].get("r_frame_rate", "0/1").split("/")
        fps = float(num) / float(den or 1)
        rep.add("帧率", PASS if 12 <= fps <= 60 else WARN, f"{fps:.2f} fps", fps)


def check_placeholder(path: Path, rep: QCReport, *, samples: int = 5) -> None:
    """占位图检测：纯色/近乎纯色画面视为占位。

    用 signalstats 的 YMIN/YMAX 差值判断动态范围。
    真实照片级画面 YMAX-YMIN 通常 > 40；灰底占位约 < 10。
    """
    dur = 0.0
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, errors="replace", timeout=30,
    )
    try:
        dur = float(p.stdout.strip())
    except ValueError:
        pass
    if dur <= 0:
        rep.add("占位图检测", WARN, "无法取时长，跳过")
        return

    worst = 999.0
    for i in range(samples):
        t = dur * (i + 0.5) / samples
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-ss", f"{t:.2f}", "-i", str(path),
             "-frames:v", "1", "-vf", "signalstats,metadata=print", "-f", "null", "-"],
            capture_output=True, text=True, errors="replace", timeout=60,
        )
        ymin = ymax = None
        for line in r.stderr.splitlines():
            if "YMIN=" in line:
                ymin = float(re.search(r"YMIN=([\d.]+)", line).group(1))
            if "YMAX=" in line:
                ymax = float(re.search(r"YMAX=([\d.]+)", line).group(1))
        if ymin is not None and ymax is not None:
            worst = min(worst, ymax - ymin)

    if worst == 999.0:
        rep.add("占位图检测", WARN, "取不到亮度统计")
    elif worst < 10:
        rep.add("占位图检测", FAIL, f"检测到纯色画面（动态范围 {worst:.1f}），疑似占位图", worst)
    elif worst < 25:
        rep.add("占位图检测", WARN, f"画面动态范围偏低（{worst:.1f}）", worst)
    else:
        rep.add("占位图检测", PASS, f"动态范围 {worst:.1f}", worst)


def check_freeze(path: Path, rep: QCReport) -> None:
    """冻结画面检测：freezedetect 滤镜。"""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path),
         "-vf", "freezedetect=n=-55dB:d=1.2", "-an", "-f", "null", "-"],
        capture_output=True, text=True, errors="replace", timeout=180,
    )
    hits = r.stderr.count("freeze_start")
    if hits == 0:
        rep.add("冻结画面", PASS, "无冻结")
    elif hits <= 2:
        rep.add("冻结画面", WARN, f"{hits} 处冻结（可能为定格镜头）")
    else:
        rep.add("冻结画面", FAIL, f"{hits} 处冻结，画面过于静止")


def check_audio(path: Path, rep: QCReport, *, allow_silent: bool = False) -> None:
    """音频电平：数字静音 / 削波 / 音量过低。"""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "volumedetect",
         "-f", "null", "-"],
        capture_output=True, text=True, errors="replace", timeout=180,
    )
    mean = maxv = None
    for line in r.stderr.splitlines():
        if "mean_volume:" in line:
            mean = float(re.search(r"mean_volume:\s*(-?[\d.]+)", line).group(1))
        if "max_volume:" in line:
            maxv = float(re.search(r"max_volume:\s*(-?[\d.]+)", line).group(1))

    if mean is None:
        rep.add("音频电平", WARN, "取不到电平统计")
        return
    if mean <= -50:
        if allow_silent:
            rep.add("音频电平", WARN, f"平均 {mean:.1f}dB（无配乐且无对白，按配置静音交付）", mean)
        else:
            rep.add("音频电平", FAIL, f"平均 {mean:.1f}dB，近乎数字静音", mean)
    elif mean <= -35:
        rep.add("音频电平", WARN, f"平均 {mean:.1f}dB，音量偏低", mean)
    else:
        rep.add("音频电平", PASS, f"平均 {mean:.1f}dB", mean)

    if maxv is not None:
        if maxv >= -0.1:
            rep.add("削波检测", WARN, f"峰值 {maxv:.1f}dB，有削波风险", maxv)
        else:
            rep.add("削波检测", PASS, f"峰值 {maxv:.1f}dB", maxv)


def check_av_sync(path: Path, rep: QCReport) -> None:
    """音画时长差 > 0.3s 视为不同步。"""
    streams = _ffprobe_streams(path)
    vd = next((float(s.get("duration", 0)) for s in streams if s.get("codec_type") == "video"), 0)
    ad = next((float(s.get("duration", 0)) for s in streams if s.get("codec_type") == "audio"), 0)
    if vd <= 0 or ad <= 0:
        rep.add("音画同步", WARN, f"时长信息不全 v={vd} a={ad}")
        return
    diff = abs(vd - ad)
    rep.add("音画同步", PASS if diff <= 0.3 else WARN,
            f"视频 {vd:.2f}s / 音频 {ad:.2f}s，差 {diff:.2f}s", diff)


def check_subtitle_file(ass: Path | None, rep: QCReport, *, dur: float = 0.0) -> None:
    """字幕存在性 + 越界检查（时间超出成片时长）。"""
    if ass is None or not Path(ass).exists():
        rep.add("字幕文件", WARN, "未生成字幕")
        return
    text = Path(ass).read_text(encoding="utf-8")
    rows = [ln for ln in text.splitlines() if ln.startswith("Dialogue:")]
    if not rows:
        rep.add("字幕文件", FAIL, "ASS 无 Dialogue 行")
        return
    rep.add("字幕文件", PASS, f"{len(rows)} 条字幕")

    if dur > 0:
        bad = 0
        for ln in rows:
            parts = ln.split(",", 9)
            if len(parts) < 10:
                continue
            try:
                end = parts[2].strip()
                h, m, s = end.split(":")
                end_s = int(h) * 3600 + int(m) * 60 + float(s)
            except (ValueError, IndexError):
                continue
            if end_s > dur + 0.5:
                bad += 1
        if bad:
            rep.add("字幕越界", WARN, f"{bad} 条字幕超出成片时长")
        else:
            rep.add("字幕越界", PASS, "全部字幕在时长内")


def check_keyframe_image(path: Path, rep: QCReport, *, label: str = "关键帧") -> None:
    """单张关键帧：尺寸、动态范围（防占位）、非空白。"""
    if not path.exists():
        rep.add(f"{label}存在性", FAIL, f"缺失: {path}")
        return
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path),
         "-vf", "signalstats,metadata=print", "-f", "null", "-"],
        capture_output=True, text=True, errors="replace", timeout=60,
    )
    ymin = ymax = None
    for line in r.stderr.splitlines():
        if "YMIN=" in line:
            ymin = float(re.search(r"YMIN=([\d.]+)", line).group(1))
        if "YMAX=" in line:
            ymax = float(re.search(r"YMAX=([\d.]+)", line).group(1))
    if ymin is None:
        rep.add(f"{label}可读", WARN, "取不到统计")
        return
    span = ymax - ymin
    rep.add(f"{label}动态范围", PASS if span > 30 else FAIL,
            f"{span:.0f}（>30 为真实画面）", span)


def run_full_qc(video: Path, *, ass: Path | None = None, keyframes: list[Path] | None = None, allow_silent: bool = False) -> QCReport:
    """完整内容质检。"""
    rep = QCReport(target=str(video))
    check_integrity(video, rep)
    check_placeholder(video, rep)
    from storyvision.core.acceptance.technical import check_black_frames
    black = check_black_frames(video, min_duration=.6)
    rep.add("持续黑屏", FAIL if black else PASS,
            "; ".join(issue.detail for issue in black) if black else "无 ≥0.6 秒的黑屏")
    check_freeze(video, rep)
    check_audio(video, rep, allow_silent=allow_silent)
    check_av_sync(video, rep)
    dur = 0.0
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(video)],
        capture_output=True, text=True, errors="replace", timeout=30,
    )
    try:
        dur = float(p.stdout.strip())
    except ValueError:
        pass
    check_subtitle_file(ass, rep, dur=dur)
    for i, kf in enumerate(keyframes or []):
        check_keyframe_image(kf, rep, label=f"关键帧{i + 1}")
    return rep
