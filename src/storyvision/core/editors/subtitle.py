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


def split_cue_to_lines(
    start: float,
    end: float,
    text: str,
    speaker: str = "",
    *,
    max_units: int = 30,
) -> list[Cue]:
    """把长句按中文标点拆成多条单行电影短字幕（每条约 <=15 字），按字重分配时间。"""
    clean = " ".join((text or "").replace("\r", "").split()).strip()
    if not clean or end <= start:
        return []
    if _text_units(clean) <= max_units:
        return [Cue(start=round(start, 3), end=round(end, 3), text=clean, speaker=speaker)]

    # 先按强/弱标点切分语义短语，再合并成每条 <= max_units 的单行字幕
    clauses: list[str] = []
    buf: list[str] = []
    for ch in clean:
        buf.append(ch)
        if ch in "。！？；…!?;":
            seg = "".join(buf).strip()
            if seg:
                clauses.append(seg)
            buf = []
    if buf:
        seg = "".join(buf).strip()
        if seg:
            clauses.append(seg)

    pieces: list[str] = []
    for cl in clauses:
        if _text_units(cl) <= max_units:
            pieces.append(cl)
            continue
        # 较长句再按逗号/顿号/冒号切分
        sub_buf: list[str] = []
        sub_list: list[str] = []
        for ch in cl:
            sub_buf.append(ch)
            if ch in "，、：,:":
                s = "".join(sub_buf).strip()
                if s:
                    sub_list.append(s)
                sub_buf = []
        if sub_buf:
            s = "".join(sub_buf).strip()
            if s:
                sub_list.append(s)
        for s in sub_list:
            if _text_units(s) <= max_units:
                pieces.append(s)
            else:
                # 兜底按 _wrap_text 均匀切行
                pieces.extend(line.strip() for line in _wrap_text(s, max_units=max_units).splitlines() if line.strip())

    # 合并相邻极短分句（避免出现“哼。”单独闪 0.3 秒）
    merged: list[str] = []
    for p in pieces:
        p = p.strip()
        if not p:
            continue
        if merged and (_text_units(merged[-1]) + _text_units(p) <= max_units):
            merged[-1] = merged[-1] + p
        else:
            merged.append(p)
    if len(merged) >= 2 and _text_units(merged[-1]) <= 6 and (_text_units(merged[-2]) + _text_units(merged[-1]) <= max_units + 6):
        merged[-2] = merged[-2] + merged[-1]
        merged.pop()

    # 去掉句尾多余逗号/句号让电影字幕更清爽（保留问号/感叹号/省略号）
    display_lines = [m.rstrip("，,、。；;") or m for m in merged]
    weights = [max(2, _text_units(m)) for m in display_lines]
    total_w = float(sum(weights)) or 1.0
    total_dur = max(0.25, end - start)
    out: list[Cue] = []
    cur = start
    for idx, (line, w) in enumerate(zip(display_lines, weights)):
        seg_dur = total_dur * (w / total_w)
        nxt = end if idx == len(display_lines) - 1 else min(end, cur + seg_dur)
        if nxt - cur >= 0.12:
            out.append(Cue(start=round(cur, 3), end=round(nxt, 3), text=line, speaker=speaker))
        cur = nxt
    return out or [Cue(start=round(start, 3), end=round(end, 3), text=clean, speaker=speaker)]


def enforce_non_overlapping_cues(cues: list[Cue], *, min_gap: float = 0.05) -> list[Cue]:
    """按起始时间排序并严格裁剪重叠，100% 杜绝多条字幕同时叠在屏幕上。"""
    if not cues:
        return []
    ordered = sorted(
        (Cue(start=max(0.0, float(c.start)), end=max(0.0, float(c.end)), text=c.text, speaker=c.speaker) for c in cues if (c.text or "").strip()),
        key=lambda c: (c.start, c.end),
    )
    cleaned: list[Cue] = []
    for c in ordered:
        if c.end <= c.start + 0.05:
            continue
        if cleaned:
            prev = cleaned[-1]
            if prev.end > c.start - min_gap:
                # 优先收紧前一条的结束时间；若前一条被压得过短，则顺延当前起始时间
                new_prev_end = c.start - min_gap
                if new_prev_end >= prev.start + 0.25:
                    prev.end = round(new_prev_end, 3)
                else:
                    c.start = round(prev.end + min_gap, 3)
                    if c.end <= c.start + 0.15:
                        c.end = round(c.start + 0.35, 3)
        cleaned.append(c)
    return cleaned


def write_srt(cues: list[Cue], path: Path, *, max_units: int = 34) -> Path:
    cues = enforce_non_overlapping_cues(cues)
    lines: list[str] = []
    for i, c in enumerate(cues, 1):
        lines.append(str(i))
        lines.append(f"{_ts_srt(c.start)} --> {_ts_srt(c.end)}")
        lines.append(_wrap_text(c.text, max_units=max_units))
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
Style: Narration,{font},{narr_size},{narr_pri},&H000000FF,&H10080808,&H68000000,0,0,0,0,100,100,1,0,1,{outline},{shadow},2,{ml},{mr},{mv_bottom},1
Style: Dialogue,{font},{dlg_size},{dlg_pri},&H000000FF,&H10080808,&H68000000,-1,0,0,0,100,100,1,0,1,{outline},{shadow},2,{ml},{mr},{mv_bottom},1
Style: Title,{font},{title_size},&H00F8F2E4,&H000000FF,&H10080808,&H78000000,-1,0,0,0,100,100,3,0,1,3.0,2.0,8,{ml},{mr},{mv_top},1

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
    narration_color: str = "&H00F2F2F2",
    dialogue_color: str = "&H00FFFFFF",
) -> Path:
    """生成 ASS 字幕。自动适配 16:9 横屏电影底栏单行字幕与 9:16 竖屏安全区。"""
    cues = enforce_non_overlapping_cues(cues)
    is_landscape = width > height
    if is_landscape:
        base = height / 1080.0
        narr_size = max(20, int(round(44 * base)))
        dlg_size = max(22, int(round(46 * base)))
        title_size = max(34, int(round(68 * base)))
        ml = mr = int(width * 0.08)
        mv_bottom = int(height * 0.055)
        mv_top = int(height * 0.12)
        outline, shadow = 2.4, 1.4
        wrap_units = 36
    else:
        base = height / 1920.0
        narr_size = max(24, int(min(61 * base, width * .066)))
        dlg_size = max(26, int(min(64 * base, width * .069)))
        title_size = max(36, int(72 * base))
        ml = mr = int(width * 0.06)
        mv_bottom = int(height * 0.115)
        mv_top = int(height * 0.14)
        outline, shadow = 2.0, 1.6
        wrap_units = 28
    ass = ASS_HEADER.format(
        w=width, h=height, font=font,
        narr_size=narr_size,
        dlg_size=dlg_size,
        title_size=title_size,
        narr_pri=narration_color,
        dlg_pri=dialogue_color,
        outline=outline, shadow=shadow,
        ml=ml, mr=mr,
        mv_bottom=mv_bottom,
        mv_top=mv_top,
    )
    rows: list[str] = []
    for c in cues:
        style = "Dialogue" if c.speaker else "Narration"
        text = _safe_text(_wrap_text(c.text, max_units=wrap_units))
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


_BREAK_AFTER = set("，。！？；：、,.!?;:")
_NO_LINE_START = set("，。！？；：、”’）】》,.!?;:)]")


def _char_units(ch: str) -> int:
    return 2 if east_asian_width(ch) in "WF" else 1


def _text_units(text: str) -> int:
    return sum(_char_units(c) for c in text)


def _wrap_text(text: str, max_units: int = 28) -> str:
    """Wrap subtitles for 9:16 safe area with CJK punctuation-aware balanced line breaks."""
    lines: list[str] = []
    for raw_para in text.replace("\r", "").split("\n"):
        para = raw_para.strip()
        if not para:
            lines.append("")
            continue
        if _text_units(para) <= max_units:
            lines.append(para)
            continue
        rem = para
        while _text_units(rem) > max_units:
            total_u = _text_units(rem)
            # 当剩余内容刚好可分两行时，目标宽度取半，避免尾部出现 1-2 字孤字换行
            target = (total_u + 1) // 2 if total_u <= max_units * 2 else max_units
            # 找出在 max_units 内的最合理切分点：优先靠近 target 的标点后断行
            best_idx = -1
            best_score = 10**9
            u = 0
            for idx, ch in enumerate(rem, 1):
                u += _char_units(ch)
                if u > max_units:
                    break
                if idx < len(rem) and rem[idx] in _NO_LINE_START:
                    continue
                tail_u = total_u - u
                # 尽量避免留出 <=4 单位（1-2 个汉字）的孤尾
                if tail_u <= 4 and total_u <= max_units * 2:
                    continue
                is_punct = ch in _BREAK_AFTER
                dist = abs(u - target)
                score = dist - (6 if is_punct else 0)
                if score < best_score:
                    best_score = score
                    best_idx = idx
            if best_idx <= 0:
                # 兜底：按 max_units 硬切，但避开行首标点
                u = 0
                best_idx = 1
                for idx, ch in enumerate(rem, 1):
                    if u + _char_units(ch) > max_units:
                        break
                    u += _char_units(ch)
                    best_idx = idx
                while best_idx > 1 and best_idx < len(rem) and rem[best_idx] in _NO_LINE_START:
                    best_idx -= 1
            lines.append(rem[:best_idx].strip())
            rem = rem[best_idx:].strip()
        if rem:
            lines.append(rem)
    return "\n".join(lines)


def add_title_card(ass_path: Path, text: str, *, width: int, height: int, dur: float = 2.2) -> None:
    """在 ASS 末尾追加片头标题（位于顶部安全区，不遮挡中央主体）。"""
    line = (
        f"Dialogue: 0,{_ts_ass(0.22)},{_ts_ass(0.22 + dur)},Title,,0,0,0,,"
        + r"{\fad(350,350)}" + _safe_text(text)
    )
    with ass_path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
