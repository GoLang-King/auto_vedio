"""字幕生成：SRT + ASS，时间轴对齐到实际音频。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from unicodedata import east_asian_width


@dataclass
class Cue:
    start: float
    end: float
    text: str
    speaker: str = ""


def _ts_srt(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ts_ass(t: float) -> str:
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def write_srt(cues: list[Cue], path: Path) -> Path:
    lines: list[str] = []
    for i, c in enumerate(cues, 1):
        lines.append(str(i))
        lines.append(f"{_ts_srt(c.start)} --> {_ts_srt(c.end)}")
        lines.append(_wrap_text(c.text))
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Narration,{font},{narr_size},{narr_pri},&H000000FF,&H6A141414,&H50000000,0,0,0,0,100,100,1,0,1,1.45,1.8,2,{ml},{mr},{mv_bottom},1
Style: Dialogue,{font},{dlg_size},{dlg_pri},&H000000FF,&H6A141414,&H50000000,-1,0,0,0,100,100,1,0,1,1.65,1.8,2,{ml},{mr},{mv_bottom},1
Style: Title,{font},{title_size},&H00FFFFFF,&H000000FF,&H6A141414,&H50000000,-1,0,0,0,100,100,2,0,1,3,2,5,40,40,40,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def write_ass(
    cues: list[Cue],
    path: Path,
    *,
    width: int = 1080,
    height: int = 1920,
    font: str = "Noto Sans CJK SC",
    narration_color: str = "&H00E8E8E8",
    dialogue_color: str = "&H00FFFFFF",
) -> Path:
    """生成 ASS 字幕。旁白与对白用不同字号/颜色，便于区分。

    字号按分辨率等比缩放，保证 1080P 与 480P 观感一致。
    底部留白 MarginV = 高度 8%，避免遮挡人物面部。
    """
    base = height / 1920
    ass = ASS_HEADER.format(
        w=width, h=height, font=font,
        narr_size=max(24, int(min(61 * base, width * .066))),
        dlg_size=max(26, int(min(64 * base, width * .069))),
        title_size=max(36, int(72 * base)),
        narr_pri=narration_color,
        dlg_pri=dialogue_color,
        ml=int(width * 0.06), mr=int(width * 0.06),
        mv_bottom=int(height * 0.11),
    )
    rows: list[str] = []
    for c in cues:
        style = "Dialogue" if c.speaker else "Narration"
        text = _safe_text(_wrap_text(c.text))
        fade_ms = min(130, max(0, int((c.end - c.start) * 150)))
        speaker = c.speaker.replace(",", "，").replace("\n", " ").replace("\r", " ")
        tag = f"{{\\fad({fade_ms},{fade_ms})}}"
        rows.append(
            f"Dialogue: 0,{_ts_ass(c.start)},{_ts_ass(c.end)},{style},"
            f"{speaker},0,0,0,,{tag}{text}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(ass + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def _safe_text(text: str) -> str:
    return text.translate(str.maketrans({"{": "｛", "}": "｝", "\\": "＼", "\r": ""})).replace("\n", r"\N")


def _wrap_text(text: str, max_units: int = 28) -> str:
    """Hard-wrap subtitles to fit the safe area of a 9:16 frame.

    CJK glyphs occupy roughly twice the width of Latin letters. 28 units
    corresponds to at most 14 Han characters at the current ASS font size.
    """
    lines: list[str] = []
    for paragraph in text.replace("\r", "").split("\n"):
        row = ""
        units = 0
        for char in paragraph:
            size = 2 if east_asian_width(char) in "WF" else 1
            if row and units + size > max_units:
                lines.append(row.strip())
                row, units = "", 0
            row += char
            units += size
        lines.append(row.strip())
    return "\n".join(lines)


def add_title_card(ass_path: Path, text: str, *, width: int, height: int, dur: float = 2.5) -> None:
    """在 ASS 末尾追加片头标题，供成片开头使用。"""
    line = (
        f"Dialogue: 0,{_ts_ass(0.22)},{_ts_ass(0.22 + dur)},Title,,0,0,0,,"
        + r"{ad(350,350)}" + _safe_text(text)
    )
    with ass_path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
