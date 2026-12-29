"""StoryVision V15.1 — 路线 A：虾仁类 2D 搞笑竖屏动画确定性渲染引擎。

遵循原则 A（不强迫扩散模型完成所有 2D 动画任务）：
- 1080×1920 9:16 竖屏 24fps 确定性多层矢量/手绘风 2D 动画渲染；
- 固定锁定角色造型（零人脸漂移、零画面闪烁、零模糊）；
- 对白时间戳驱动嘴型开合（closed/half/open_o/shout）+ 9 种夸张表情（平静/愤怒/委屈/嘲讽/惊讶/心虚/悲伤/兴奋/不耐烦）+ 漫画特效（汗滴、青筋、速度线、特写推镜）；
- 搭配 V15.1 情绪配音 + 喜剧音效（无慢节奏 BGM）+ 抖音/小红书高对比大字字幕。
"""

from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from storyvision.v15.sound_events import SoundEvent, build_sound_event_timeline_and_mix

W, H, FPS = 1080, 1920, 24

FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fp in FONT_CANDIDATES:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


@dataclass
class XiarenBeat:
    beat_id: str
    start_s: float
    duration_s: float
    scene: str  # office | bbq_night | apartment | subway
    speaker_id: str  # XIAREN | AQIANG | BOSS
    speaker_name: str
    text: str
    emotion: str  # calm | angry | aggrieved | sarcastic | surprised | guilty | sad | excited | impatient
    camera: str = "medium"  # medium | closeup_left | closeup_right | zoom_punch | shake
    sfx: str = ""  # comedy_boing | comedy_rimshot | comedy_whoosh | comedy_pop | comedy_boom | comedy_scratch
    prop_badge: str = ""


def _draw_background(draw: ImageDraw.ImageDraw, scene: str, t: float) -> None:
    if scene == "office":
        draw.rectangle([0, 0, W, H], fill=(238, 244, 252))
        # 窗户与蓝天
        draw.rectangle([90, 180, 990, 760], fill=(192, 226, 255), outline=(42, 48, 62), width=8)
        draw.line([540, 180, 540, 760], fill=(42, 48, 62), width=6)
        draw.line([90, 470, 990, 470], fill=(42, 48, 62), width=6)
        # 漂浮云朵
        cx = int((240 + t * 18) % 720) + 120
        draw.ellipse([cx - 60, 260, cx + 60, 320], fill=(255, 255, 255))
        draw.ellipse([cx - 20, 240, cx + 90, 315], fill=(255, 255, 255))
        # 墙面标语牌
        draw.rounded_rectangle([320, 820, 760, 910], radius=16, fill=(255, 245, 200), outline=(42, 48, 62), width=5)
        f_sm = _load_font(40)
        draw.text((385, 842), "今天也要准点下班", fill=(42, 48, 62), font=f_sm)
        # 办公桌
        draw.rectangle([0, 1340, W, H], fill=(214, 178, 136))
        draw.line([0, 1340, W, 1340], fill=(42, 48, 62), width=8)
        # 显示器
        draw.rounded_rectangle([420, 1140, 660, 1310], radius=12, fill=(58, 66, 82), outline=(28, 32, 40), width=6)
        draw.rectangle([515, 1310, 565, 1345], fill=(42, 48, 62))
    elif scene == "bbq_night":
        draw.rectangle([0, 0, W, H], fill=(28, 32, 58))
        # 暖黄串灯
        for i in range(7):
            lx = 90 + i * 150
            ly = 230 + int(18 * math.sin(i * 0.9 + t * 2.0))
            draw.ellipse([lx - 22, ly - 22, lx + 22, ly + 22], fill=(255, 224, 110), outline=(255, 160, 40), width=4)
        # 夜市招牌
        draw.rounded_rectangle([210, 320, 870, 450], radius=22, fill=(224, 58, 52), outline=(255, 225, 120), width=7)
        draw.text((285, 355), "老王深夜烧烤摊", fill=(255, 246, 200), font=_load_font(62))
        # 桌子与烧烤炉
        draw.rectangle([0, 1360, W, H], fill=(122, 76, 52))
        draw.line([0, 1360, W, 1360], fill=(24, 20, 26), width=8)
        draw.rounded_rectangle([320, 1260, 760, 1365], radius=12, fill=(72, 72, 82), outline=(20, 20, 25), width=6)
        # 炭火与飘烟
        for k in range(5):
            sx = 390 + k * 75 + int(12 * math.sin(t * 5 + k))
            sy = 1210 - int(((t * 60 + k * 25) % 90))
            draw.ellipse([sx - 18, sy - 18, sx + 18, sy + 18], fill=(220, 220, 230))
    elif scene == "subway":
        draw.rectangle([0, 0, W, H], fill=(226, 232, 240))
        draw.rectangle([80, 260, 1000, 760], fill=(56, 72, 98), outline=(36, 42, 54), width=8)
        # 窗外飞驰光条
        for i in range(4):
            bx = int((W - ((t * 500 + i * 320) % 1300)))
            draw.rectangle([bx, 340 + i * 95, bx + 180, 365 + i * 95], fill=(130, 190, 255))
        # 扶手拉环
        draw.line([0, 210, W, 210], fill=(80, 88, 100), width=10)
        for hx in (240, 540, 840):
            sway = int(10 * math.sin(t * 3.5 + hx))
            draw.line([hx, 210, hx + sway, 310], fill=(50, 56, 66), width=6)
            draw.ellipse([hx + sway - 24, 305, hx + sway + 24, 353], outline=(245, 165, 35), width=8)
        draw.rectangle([0, 1380, W, H], fill=(175, 184, 198))
    else:  # apartment
        draw.rectangle([0, 0, W, H], fill=(252, 242, 224))
        draw.rounded_rectangle([140, 250, 940, 780], radius=16, fill=(244, 222, 188), outline=(52, 42, 36), width=7)
        draw.text((345, 480), "周末躺平安全屋", fill=(120, 88, 62), font=_load_font(54))
        draw.rectangle([0, 1360, W, H], fill=(198, 146, 102))
        draw.line([0, 1360, W, 1360], fill=(52, 42, 36), width=8)


def _draw_character(
    draw: ImageDraw.ImageDraw,
    char_id: str,
    cx: int,
    cy: int,
    *,
    scale: float,
    emotion: str,
    speaking: bool,
    t: float,
    facing_right: bool = True,
) -> None:
    bob = int(8 * math.sin(t * (10.0 if speaking else 3.0)))
    cy = cy + bob
    s = scale
    ink = (30, 32, 38)
    lw = max(4, int(7 * s))

    # 服装与配色锁定
    if char_id == "XIAREN":
        shirt = (78, 154, 246)
        skin = (255, 228, 204)
        hair = (42, 38, 46)
    elif char_id == "AQIANG":
        shirt = (250, 196, 62)
        skin = (250, 220, 192)
        hair = (64, 48, 38)
    else:  # BOSS
        shirt = (72, 78, 96)
        skin = (248, 218, 196)
        hair = (92, 96, 108)

    # 身体（圆润漫画躯干）
    bw, bh = int(175 * s), int(230 * s)
    draw.rounded_rectangle([cx - bw, cy + int(95 * s), cx + bw, cy + int(95 * s) + bh], radius=int(70 * s), fill=shirt, outline=ink, width=lw)
    if char_id == "XIAREN":
        # 标志性蓝白条纹
        for k in range(3):
            yy = cy + int((145 + k * 52) * s)
            draw.line([cx - bw + 14, yy, cx + bw - 14, yy], fill=(245, 250, 255), width=max(4, int(12 * s)))

    # 头部
    hr = int(145 * s)
    draw.ellipse([cx - hr, cy - hr, cx + hr, cy + hr], fill=skin, outline=ink, width=lw)

    # 发型/特征锁定
    if char_id == "XIAREN":
        # 标志性呆毛
        draw.arc([cx - int(35 * s), cy - hr - int(72 * s), cx + int(45 * s), cy - hr + int(22 * s)], start=160, end=350, fill=ink, width=lw + 2)
        draw.chord([cx - hr, cy - hr - int(12 * s), cx + hr, cy - int(25 * s)], start=190, end=350, fill=hair, outline=ink, width=lw)
    elif char_id == "AQIANG":
        # 蓬松短发 + 方框眼镜
        draw.chord([cx - hr - int(6 * s), cy - hr - int(18 * s), cx + hr + int(6 * s), cy - int(28 * s)], start=185, end=355, fill=hair, outline=ink, width=lw)
    else:
        # 老板地中海侧发 + 领带
        draw.arc([cx - hr, cy - hr, cx + hr, cy + hr], start=195, end=235, fill=hair, width=lw + 8)
        draw.arc([cx - hr, cy - hr, cx + hr, cy + hr], start=305, end=345, fill=hair, width=lw + 8)
        draw.polygon([(cx, cy + int(115 * s)), (cx - int(24 * s), cy + int(240 * s)), (cx, cy + int(280 * s)), (cx + int(24 * s), cy + int(240 * s))], fill=(214, 52, 52), outline=ink)

    # 眼睛与眉毛（9种情绪可视化）
    dir_x = int(14 * s) if facing_right else -int(14 * s)
    ex1, ex2 = cx - int(52 * s) + dir_x, cx + int(52 * s) + dir_x
    ey = cy - int(12 * s)
    er = int(20 * s)

    if emotion in {"angry", "impatient"}:
        draw.ellipse([ex1 - er, ey - er, ex1 + er, ey + er], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex2 - er, ey - er, ex2 + er, ey + er], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex1 - 7, ey - 7, ex1 + 7, ey + 7], fill=ink)
        draw.ellipse([ex2 - 7, ey - 7, ex2 + 7, ey + 7], fill=ink)
        draw.line([ex1 - 28, ey - 38, ex1 + 24, ey - 18], fill=ink, width=lw + 1)
        draw.line([ex2 + 28, ey - 38, ex2 - 24, ey - 18], fill=ink, width=lw + 1)
        # 漫画青筋
        vx, vy = cx + int(95 * s), cy - int(85 * s)
        draw.line([vx - 14, vy - 14, vx - 2, vy - 2], fill=(230, 45, 45), width=6)
        draw.line([vx + 14, vy - 14, vx + 2, vy - 2], fill=(230, 45, 45), width=6)
        draw.line([vx - 14, vy + 14, vx - 2, vy + 2], fill=(230, 45, 45), width=6)
        draw.line([vx + 14, vy + 14, vx + 2, vy + 2], fill=(230, 45, 45), width=6)
    elif emotion in {"surprised", "excited"}:
        er_big = int(28 * s)
        draw.ellipse([ex1 - er_big, ey - er_big, ex1 + er_big, ey + er_big], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex2 - er_big, ey - er_big, ex2 + er_big, ey + er_big], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex1 - 8, ey - 8, ex1 + 8, ey + 8], fill=ink)
        draw.ellipse([ex2 - 8, ey - 8, ex2 + 8, ey + 8], fill=ink)
        draw.arc([ex1 - 26, ey - 58, ex1 + 26, ey - 28], start=190, end=350, fill=ink, width=lw)
        draw.arc([ex2 - 26, ey - 58, ex2 + 26, ey - 28], start=190, end=350, fill=ink, width=lw)
    elif emotion in {"aggrieved", "sad"}:
        draw.ellipse([ex1 - er, ey - er, ex1 + er, ey + er], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex2 - er, ey - er, ex2 + er, ey + er], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex1 - 9, ey - 5, ex1 + 9, ey + 13], fill=ink)
        draw.ellipse([ex2 - 9, ey - 5, ex2 + 9, ey + 13], fill=ink)
        draw.line([ex1 - 26, ey - 22, ex1 + 22, ey - 40], fill=ink, width=lw)
        draw.line([ex2 + 26, ey - 22, ex2 - 22, ey - 40], fill=ink, width=lw)
        # 眼泪滴
        draw.ellipse([ex1 - 12, ey + 24, ex1 + 4, ey + 48], fill=(110, 200, 255))
    elif emotion == "sarcastic":
        # 半睁斜眼嘲讽
        draw.line([ex1 - 26, ey - 6, ex1 + 26, ey - 6], fill=ink, width=lw)
        draw.line([ex2 - 26, ey - 6, ex2 + 26, ey - 6], fill=ink, width=lw)
        draw.chord([ex1 - 20, ey - 10, ex1 + 20, ey + 22], start=0, end=180, fill=(255, 255, 255), outline=ink, width=lw - 2)
        draw.chord([ex2 - 20, ey - 10, ex2 + 20, ey + 22], start=0, end=180, fill=(255, 255, 255), outline=ink, width=lw - 2)
        draw.ellipse([ex1 + 2, ey - 4, ex1 + 14, ey + 8], fill=ink)
        draw.ellipse([ex2 + 2, ey - 4, ex2 + 14, ey + 8], fill=ink)
    elif emotion == "guilty":
        # 心虚眼神乱飘 + 大汗滴
        shift = int(12 * math.sin(t * 7.0))
        draw.ellipse([ex1 - er, ey - er, ex1 + er, ey + er], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex2 - er, ey - er, ex2 + er, ey + er], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex1 + shift - 6, ey - 6, ex1 + shift + 6, ey + 6], fill=ink)
        draw.ellipse([ex2 + shift - 6, ey - 6, ex2 + shift + 6, ey + 6], fill=ink)
        draw.polygon([(cx + int(112 * s), cy - int(65 * s)), (cx + int(94 * s), cy - int(18 * s)), (cx + int(130 * s), cy - int(18 * s))], fill=(110, 210, 255), outline=ink)
    else:  # calm
        draw.ellipse([ex1 - er, ey - er, ex1 + er, ey + er], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex2 - er, ey - er, ex2 + er, ey + er], fill=(255, 255, 255), outline=ink, width=lw - 1)
        draw.ellipse([ex1 - 7, ey - 7, ex1 + 7, ey + 7], fill=ink)
        draw.ellipse([ex2 - 7, ey - 7, ex2 + 7, ey + 7], fill=ink)

    if char_id == "AQIANG":
        # 眼镜框
        g = int(34 * s)
        draw.rectangle([ex1 - g, ey - g + 6, ex1 + g, ey + g - 6], outline=ink, width=lw - 1)
        draw.rectangle([ex2 - g, ey - g + 6, ex2 + g, ey + g - 6], outline=ink, width=lw - 1)
        draw.line([ex1 + g, ey, ex2 - g, ey], fill=ink, width=lw - 1)

    # 嘴型口型同步（按 speaking 与时间波动切换开合）
    mx, my = cx + dir_x, cy + int(62 * s)
    if speaking:
        open_amt = abs(math.sin(t * 16.0))
        mw = int((26 + 24 * open_amt) * s)
        mh = int((12 + 34 * open_amt) * s)
        draw.ellipse([mx - mw, my - mh // 2, mx + mw, my + mh // 2 + 8], fill=(195, 58, 66), outline=ink, width=lw - 1)
    else:
        if emotion in {"angry", "aggrieved", "sad"}:
            draw.arc([mx - 28, my, mx + 28, my + 30], start=190, end=350, fill=ink, width=lw)
        elif emotion == "sarcastic":
            draw.line([mx - 26, my + 6, mx + 26, my - 8], fill=ink, width=lw)
        else:
            draw.arc([mx - 26, my - 14, mx + 26, my + 16], start=10, end=170, fill=ink, width=lw)


def _draw_caption_and_header(draw: ImageDraw.ImageDraw, title: str, speaker_name: str, text: str, emotion: str) -> None:
    # 顶部钩子标题条（留出 12% 顶部安全区）
    draw.rounded_rectangle([68, 95, W - 68, 185], radius=24, fill=(24, 26, 36, 220), outline=(255, 210, 60), width=5)
    draw.text((104, 114), title[:20], fill=(255, 224, 96), font=_load_font(46))

    # 底部高对比大字对白字幕（竖屏安全区）
    if text.strip():
        box_top = 1490
        draw.rounded_rectangle([54, box_top, W - 54, 1755], radius=26, fill=(20, 22, 32), outline=(255, 255, 255), width=5)
        badge_color = (235, 72, 68) if emotion in {"angry", "surprised"} else (66, 152, 245)
        draw.rounded_rectangle([84, box_top - 34, 330, box_top + 26], radius=14, fill=badge_color, outline=(255, 255, 255), width=4)
        draw.text((108, box_top - 26), speaker_name, fill=(255, 255, 255), font=_load_font(38))
        # 自动换行（每行约 15 汉字）
        f_sub = _load_font(52)
        lines: list[str] = []
        cur = ""
        for ch in text.strip():
            cur += ch
            if len(cur) >= 15:
                lines.append(cur)
                cur = ""
        if cur:
            lines.append(cur)
        for li, line in enumerate(lines[:3]):
            draw.text((92, box_top + 48 + li * 68), line, fill=(255, 255, 255), font=f_sub)


def render_xiaren_2d_episode(
    *,
    episode_id: str,
    title: str,
    beats: list[XiarenBeat],
    out_dir: Path,
    music_seed: int = 1510,
) -> dict[str, Any]:
    """渲染一部完整的 9:16 虾仁风 2D 搞笑动画（含情绪配音 + 喜剧音效 + 封面图）。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    total_duration = round(max(b.start_s + b.duration_s for b in beats) + 0.6, 2)
    total_frames = int(round(total_duration * FPS))

    # 1. 构建声音事件（情绪配音 + 喜剧音效 + 无慢歌 BGM）
    characters = [
        {"id": "XIAREN", "name": "虾仁", "gender": "male", "voice": "zh-CN-YunxiNeural"},
        {"id": "AQIANG", "name": "阿强", "gender": "male", "voice": "zh-CN-YunyangNeural"},
        {"id": "BOSS", "name": "王老板", "gender": "male", "voice": "zh-CN-YunjianNeural"},
    ]
    events: list[SoundEvent] = []
    for i, b in enumerate(beats, 1):
        events.append(
            SoundEvent(
                event_id=f"dlg_{i:02d}",
                kind="dialogue",
                start_s=b.start_s + 0.08,
                duration_s=max(0.8, b.duration_s - 0.15),
                description=f"{b.speaker_name}({b.emotion})",
                speaker_id=b.speaker_id,
                speaker_name=b.speaker_name,
                text=b.text,
                emotion=b.emotion,
            )
        )
        if b.sfx:
            events.append(
                SoundEvent(
                    event_id=f"sfx_{i:02d}",
                    kind="foley",
                    start_s=max(0.0, b.start_s),
                    duration_s=0.65,
                    description=b.sfx,
                    recipe=b.sfx,
                    distance="near",
                    gain_db=2.0,
                )
            )

    audio_dir = out_dir / "audio"
    audio_manifest = build_sound_event_timeline_and_mix(
        out_dir=audio_dir,
        total_duration_s=total_duration,
        scene_type="ordinary_home_interior",
        music_mood="none",  # 强制不套用慢节奏背景音乐
        music_seed=music_seed,
        characters=characters,
        events=events,
    )

    # 2. 流式将 1080×1920 帧直接通过 stdin 管道送入 FFmpeg，零巨量 PNG 磁盘占用
    video_silent = out_dir / f"{episode_id}_silent.mp4"
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "19", "-preset", "fast",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        str(video_silent),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    cover_path = out_dir / f"{episode_id}_cover.jpg"
    cover_saved = False

    for fidx in range(total_frames):
        t = fidx / FPS
        active = beats[-1]
        for b in beats:
            if b.start_s <= t < b.start_s + b.duration_s:
                active = b
                break
        img = Image.new("RGB", (W, H), (240, 244, 250))
        draw = ImageDraw.Draw(img)
        _draw_background(draw, active.scene, t)

        # 确定左右角色站位
        left_id = "XIAREN"
        right_id = "BOSS" if active.speaker_id == "BOSS" or any(b.speaker_id == "BOSS" for b in beats) else "AQIANG"
        left_speaking = active.speaker_id == left_id
        right_speaking = active.speaker_id == right_id
        left_emo = active.emotion if left_speaking else ("surprised" if active.emotion == "angry" else "calm")
        right_emo = active.emotion if right_speaking else ("sarcastic" if active.emotion == "aggrieved" else "calm")

        # 漫画节奏推镜与震动
        zoom = 1.0
        ox = 0
        if active.camera == "zoom_punch":
            prog = min(1.0, (t - active.start_s) / max(0.3, active.duration_s))
            zoom = 1.0 + 0.14 * prog
        elif active.camera == "shake":
            ox = int(14 * math.sin(t * 45.0))

        _draw_character(draw, left_id, 305 + ox, 1080, scale=1.08 * zoom if left_speaking else 0.96, emotion=left_emo, speaking=left_speaking, t=t, facing_right=True)
        _draw_character(draw, right_id, 775 + ox, 1080, scale=1.08 * zoom if right_speaking else 0.96, emotion=right_emo, speaking=right_speaking, t=t, facing_right=False)

        # 高潮速度线
        if active.emotion in {"angry", "surprised", "excited"}:
            for ang in range(0, 360, 15):
                rad = math.radians(ang)
                x0, y0 = int(W / 2 + 430 * math.cos(rad)), int(960 + 520 * math.sin(rad))
                x1, y1 = int(W / 2 + 780 * math.cos(rad)), int(960 + 960 * math.sin(rad))
                draw.line([x0, y0, x1, y1], fill=(255, 255, 255), width=4)

        _draw_caption_and_header(draw, title, active.speaker_name, active.text, active.emotion)

        if not cover_saved and fidx == min(total_frames - 1, int(FPS * 1.5)):
            img.save(cover_path, quality=92)
            cover_saved = True

        proc.stdin.write(img.tobytes())

    proc.stdin.close()
    rc = proc.wait(timeout=180)
    if rc != 0:
        raise RuntimeError(f"FFmpeg 2D 渲染失败 exit={rc}")

    final_mp4 = out_dir / f"{episode_id}_9x16_master.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(video_silent),
            "-i", str(audio_manifest["master_m4a"]),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "copy",
            "-movflags", "+faststart",
            str(final_mp4),
        ],
        check=True, capture_output=True, timeout=60,
    )
    video_silent.unlink(missing_ok=True)
    return {
        "episode_id": episode_id,
        "route": "xiaren_2d_animation",
        "title": title,
        "video_path": str(final_mp4),
        "cover_path": str(cover_path),
        "duration_s": total_duration,
        "resolution": f"{W}x{H}",
        "fps": FPS,
        "audio_manifest": audio_manifest,
        "beats_count": len(beats),
    }
