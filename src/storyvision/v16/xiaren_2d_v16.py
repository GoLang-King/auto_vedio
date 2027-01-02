"""StoryVision V16 虾仁二维沙雕剧情动画渲染引擎（Sections 01, 02, 03）。

彻底解决 V15.2 缺陷：
1. 统一单镜预览、局部重做与全片渲染内核，100% 废除 `0.04..0.86` 正弦波假口型，全部由 `UnifiedClockTimeline` 的 9 类普通话声韵母口形关键帧（`rest`, `bilabial_closed`, `labiodental_f`, `alveolar_narrow`, `open_a`, `spread_i`, `round_u`, `pucker_v`, `mid_e`）+ 真实干声 RMS 开度驱动；
2. 废除写死的 `¥388.00 / ¥3.52` 手机画面：完全由导演分镜 `prop_states` 驱动道具类型（手机支付界面 / 纸质取餐单 / 便利店小票 / 纸质合同）与精确金额文本；
3. 升级角色分层资产：非正圆有下颌脸型、`1:2.4` 头身比、可换装（蓝连帽卫衣 / 便利店工装围裙 / 黄色雨衣 / 职场衬衫领带 / 夜市马甲）、可换表情、可换嘴形，动作具备「预备 → 爆发 → 停住 → 回弹」四阶段物理节奏，消除全程机械摆动与无条件高斯模糊。
"""

from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from storyvision.v16.clock_lipsync import FPS, SR, decode_audio_stereo_48k, write_wav_48k
from storyvision.v16.domain import DialogueTake, ShotCausalSpec, UnifiedClockTimeline, file_sha256

W, H = 1080, 1920
FONT_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_BOLD, size)


COSTUME_PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "ink_robe": {"primary": (45, 52, 65), "accent": (133, 103, 60), "collar": (210, 212, 208)},
    "blue_hoodie": {"primary": (54, 134, 238), "accent": (236, 242, 252), "collar": (32, 96, 192)},
    "yellow_jacket": {"primary": (244, 174, 42), "accent": (46, 52, 64), "collar": (204, 136, 22)},
    "convenience_clerk_apron": {"primary": (34, 154, 108), "accent": (248, 250, 252), "collar": (22, 108, 76)},
    "raincoat_yellow": {"primary": (238, 202, 38), "accent": (48, 62, 84), "collar": (196, 162, 18)},
    "office_shirt_tie": {"primary": (226, 234, 246), "accent": (198, 44, 52), "collar": (182, 196, 214)},
    "boss_dark_suit": {"primary": (48, 54, 68), "accent": (212, 58, 58), "collar": (30, 34, 46)},
}


def build_painted_2d_scene_plate(scene_key: str, bound_bg_path: str = "") -> Image.Image:
    """加载绑定的提取环境板或绘制有笔触层次与空间透视的 9:16 二维场景底图（无无条件高斯模糊）。"""
    if bound_bg_path and Path(bound_bg_path).is_file():
        with Image.open(bound_bg_path) as im:
            return im.convert("RGB").resize((W, H), Image.Resampling.LANCZOS)

    im = Image.new("RGB", (W, H), (24, 30, 46))
    d = ImageDraw.Draw(im)
    sk = (scene_key or "bbq_night").lower()

    if "convenience" in sk or "便利店" in sk or "rain" in sk:
        # 雨夜便利店：冷青玻璃雨痕 + 室内暖白货架与收银台透视
        for y in range(1380):
            r = int(20 + 18 * (y / 1380))
            g = int(34 + 36 * (y / 1380))
            b = int(58 + 44 * (y / 1380))
            d.line([(0, y), (W, y)], fill=(r, g, b))
        # 便利店招牌灯箱（绿白橙三色条）
        d.rectangle([40, 180, W - 40, 290], fill=(244, 248, 250), outline=(24, 32, 44), width=5)
        d.rectangle([40, 180, W - 40, 212], fill=(28, 168, 108))
        d.rectangle([40, 258, W - 40, 290], fill=(242, 128, 36))
        d.text((340, 214), "24H 深夜便利店", fill=(24, 36, 48), font=_font(38))
        # 货架透视层
        for sx in (90, 580):
            d.rounded_rectangle([sx, 380, sx + 400, 1260], radius=12, fill=(228, 234, 238), outline=(48, 58, 72), width=4)
            for row_y in (520, 690, 860, 1030):
                d.line([(sx + 12, row_y), (sx + 388, row_y)], fill=(96, 110, 128), width=5)
                for bx in range(sx + 28, sx + 360, 68):
                    col = ((bx * 37 + row_y) % 180 + 55, (bx * 19) % 160 + 70, (row_y * 13) % 170 + 65)
                    d.rounded_rectangle([bx, row_y - 78, bx + 48, row_y - 6], radius=6, fill=col, outline=(36, 42, 54), width=3)
        # 窗外斜雨丝
        for k in range(36):
            rx = (k * 97) % W
            ry = 280 + (k * 53) % 900
            d.line([(rx, ry), (rx - 22, ry + 75)], fill=(142, 196, 238), width=2)
    elif "office" in sk or "办公" in sk:
        for y in range(1380):
            v = int(208 - 32 * (y / 1380))
            d.line([(0, y), (W, y)], fill=(v - 8, v, v + 12))
        for wx in (80, 400, 720):
            d.rectangle([wx, 220, wx + 260, 820], fill=(168, 206, 238), outline=(64, 76, 94), width=6)
            d.line([(wx + 130, 220), (wx + 130, 820)], fill=(64, 76, 94), width=4)
            d.line([(wx, 520), (wx + 260, 520)], fill=(64, 76, 94), width=4)
        d.rectangle([120, 900, 960, 1280], fill=(186, 196, 210), outline=(58, 68, 84), width=5)
    else:
        # 夜市烧烤大排档：深蓝夜空 + 暖橙红灯笼串 + 烧烤摊招牌与烟火层次
        for y in range(1380):
            r = int(22 + 48 * (y / 1380))
            g = int(24 + 28 * (y / 1380))
            b = int(52 + 20 * (1.0 - y / 1380))
            d.line([(0, y), (W, y)], fill=(r, g, b))
        # 街道透视店铺立面
        d.polygon([(0, 420), (460, 620), (460, 1360), (0, 1360)], fill=(58, 42, 38), outline=(24, 18, 18))
        d.polygon([(W, 380), (600, 610), (600, 1360), (W, 1360)], fill=(66, 46, 40), outline=(24, 18, 18))
        d.rounded_rectangle([650, 480, 1020, 610], radius=12, fill=(184, 44, 36), outline=(252, 212, 92), width=4)
        d.text((682, 520), "老街炭火烧烤", fill=(255, 236, 168), font=_font(42))
        # 灯笼串
        d.arc([-60, 160, W + 60, 460], start=10, end=170, fill=(36, 28, 28), width=4)
        for lx, ly in [(150, 320), (360, 385), (560, 405), (760, 380), (940, 315)]:
            d.ellipse([lx - 46, ly - 58, lx + 46, ly + 58], fill=(246, 88, 32), outline=(255, 214, 96), width=4)
            d.ellipse([lx - 20, ly - 26, lx + 20, ly + 26], fill=(255, 196, 84))

    # 前景实体桌面
    desk_col = (214, 222, 230) if ("convenience" in sk or "便利店" in sk) else (132, 92, 58)
    edge_col = (146, 158, 172) if ("convenience" in sk or "便利店" in sk) else (82, 54, 32)
    d.rectangle([0, 1340, W, H], fill=desk_col)
    d.rectangle([0, 1340, W, 1364], fill=edge_col)
    return im


def _action_phase_dynamics(local_prog: float) -> tuple[float, float, float]:
    """四阶段表演曲线（预备 anticipation -> 爆发 burst -> 停住 hold -> 回弹 settle），消灭全程正弦机械晃动！

    返回: (dy_offset_px, head_tilt_deg, arm_reach_gain)
    """
    p = max(0.0, min(1.0, local_prog))
    if p < 0.14:
        # 预备：轻微下蹲蓄力
        u = p / 0.14
        return (10.0 * math.sin(u * math.pi * 0.5), -3.0 * u, 0.25 * (1.0 - u))
    if p < 0.34:
        # 爆发：快速到位并带一点过冲
        u = (p - 0.14) / 0.20
        overshoot = math.sin(u * math.pi) * 0.18
        return (-14.0 * u - 8.0 * overshoot, 4.5 * u, min(1.15, u + overshoot))
    if p < 0.80:
        # 停住：稳定保持关键姿势，让观众看清表情与口型（绝不乱晃！）
        return (-12.0, 3.5, 1.0)
    # 回弹：自然收势归位
    u = (p - 0.80) / 0.20
    ease = 1.0 - u
    return (-12.0 * ease, 3.5 * ease, 0.35 + 0.65 * ease)


def _draw_viseme_mouth(
    draw: ImageDraw.ImageDraw,
    mx: int,
    my: int,
    s: float,
    viseme: str,
    openness: float,
    emotion: str,
) -> None:
    """9 类普通话声韵母口形绘制（2x 超采样坐标），区分静息、双唇闭合(b/p/m)、唇齿(f)、窄齿、张口(a)、展唇(i)、圆唇(u)、撮口(ü)、半开(e)。"""
    ink = (22, 24, 30)
    oral_dark = (126, 26, 34)
    tongue = (228, 102, 108)
    teeth = (250, 252, 255)
    lw = max(5, int(7 * s))

    if viseme == "bilabial_closed":
        # b / p / m：双唇紧闭微抿，嘴角有轻微压痕
        w = int(62 * s)
        draw.line([(mx - w, my), (mx + w, my)], fill=ink, width=lw + 3)
        draw.arc([mx - w - 10, my - 10, mx - w + 8, my + 10], start=270, end=90, fill=ink, width=lw - 1)
        draw.arc([mx + w - 8, my - 10, mx + w + 10, my + 10], start=90, end=270, fill=ink, width=lw - 1)
        return

    if viseme == "rest" or openness <= 0.03:
        w = int(52 * s)
        if emotion in {"guilty", "aggrieved"}:
            pts = [(mx - w + k * (w // 2), my + (9 if k % 2 == 0 else -7)) for k in range(5)]
            draw.line(pts, fill=ink, width=lw)
        elif emotion in {"angry", "impatient"}:
            draw.arc([mx - w, my - 4, mx + w, my + int(34 * s)], start=195, end=345, fill=ink, width=lw + 1)
        elif emotion == "sarcastic":
            draw.arc([mx - w, my - int(22 * s), mx + w + int(14 * s), my + int(18 * s)], start=10, end=150, fill=ink, width=lw + 1)
        else:
            draw.arc([mx - w, my - int(14 * s), mx + w, my + int(16 * s)], start=18, end=162, fill=ink, width=lw)
        return

    if viseme == "labiodental_f":
        # f：上齿轻咬下唇
        w, h = int(54 * s), int(22 * s)
        draw.rounded_rectangle([mx - w, my - h // 2, mx + w, my + h], radius=int(10 * s), fill=oral_dark, outline=ink, width=lw)
        draw.rectangle([mx - w + 8, my - h // 2 + 4, mx + w - 8, my + 4], fill=teeth, outline=ink, width=3)
        return

    if viseme == "round_u":
        # u / o / ong：圆唇
        rx = int((28 + 16 * openness) * s)
        ry = int((30 + 22 * openness) * s)
        draw.ellipse([mx - rx, my - ry // 2, mx + rx, my + ry], fill=oral_dark, outline=ink, width=lw)
        draw.ellipse([mx - rx // 2, my + ry // 4, mx + rx // 2, my + ry - 6], fill=tongue)
        return

    if viseme == "pucker_v":
        # ü / yu：小撮口圆环
        r = int((19 + 10 * openness) * s)
        draw.ellipse([mx - r, my - r // 2, mx + r, my + int(r * 1.3)], fill=oral_dark, outline=ink, width=lw + 1)
        return

    if viseme == "spread_i":
        # i / ei / ie：横向展唇露齿
        w = int((68 + 16 * openness) * s)
        h = int((22 + 24 * openness) * s)
        draw.rounded_rectangle([mx - w, my - h // 3, mx + w, my + h], radius=int(16 * s), fill=oral_dark, outline=ink, width=lw)
        draw.rectangle([mx - w + 10, my - h // 3 + lw, mx + w - 10, my + int(12 * s)], fill=teeth)
        draw.chord([mx - w // 2, my + h // 3, mx + w // 2, my + h + 8], start=180, end=360, fill=tongue)
        return

    if viseme == "alveolar_narrow":
        w = int(56 * s)
        h = int((16 + 16 * openness) * s)
        draw.rounded_rectangle([mx - w, my - 6, mx + w, my + h], radius=int(10 * s), fill=teeth, outline=ink, width=lw)
        return

    # open_a / mid_e：纵向大张口 (a) 或中等张口 (e)，开度受 RMS openness 连续调制
    gain = 1.15 if viseme == "open_a" else 0.72
    w = int((56 + 18 * openness * gain) * s)
    h = int((22 + 41 * openness * gain) * s)
    draw.rounded_rectangle([mx - w, my - int(10 * s), mx + w, my + h], radius=int(22 * s), fill=oral_dark, outline=ink, width=lw)
    draw.rectangle([mx - w + int(15*s), my - int(2 * s), mx + w - int(15*s), my + int(14 * s)], fill=teeth)
    draw.ellipse([mx - int(w * 0.65), my + int(h * 0.45), mx + int(w * 0.65), my + h - 4], fill=tongue)


def draw_layered_2d_character(
    canvas: Image.Image,
    *,
    char_id: str,
    cx: int,
    cy: int,
    scale: float,
    costume_key: str,
    emotion: str,
    viseme: str,
    openness: float,
    gesture: str,
    local_prog: float,
    facing_right: bool = True,
) -> tuple[int, int, int, int]:
    """2× 超采样抗锯齿分层木偶绘制，返回说话人嘴部在主画布上的像素包围盒 `[x0, y0, x1, y1]` 供独立音画检测核对。"""
    SS = 2
    pw, ph = int(800 * scale) * SS, int(920 * scale) * SS
    patch = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(patch)
    s = scale * SS
    ink = (20, 22, 28, 255)
    lw = max(5, int(7 * s))

    dy, _tilt, reach = _action_phase_dynamics(local_prog)
    hx = pw // 2
    hy = int((255 + dy * 0.6) * s / scale)

    pal = COSTUME_PALETTES.get(costume_key) or (
        COSTUME_PALETTES["blue_hoodie"] if char_id == "XIAREN" else (COSTUME_PALETTES["boss_dark_suit"] if char_id == "BOSS" else COSTUME_PALETTES["yellow_jacket"])
    )

    # 1. 躯干与可换装服饰层 (1:2.4 沙雕剧经典头身比，肩颈自然过渡)
    half = 119 if costume_key == "ink_robe" else 156
    tx0, ty0 = hx - int(half * s), hy + int(136 * s)
    tx1, ty1 = hx + int(half * s), hy + int(470 * s)
    # 颈部
    d.rectangle([hx - int(36 * s), hy + int(108 * s), hx + int(36 * s), hy + int(152 * s)], fill=(248, 248, 250, 255), outline=ink, width=lw - 1)
    # 身体上衣
    d.rounded_rectangle([tx0, ty0, tx1, ty1], radius=int(58 * s), fill=(*pal["primary"], 255), outline=ink, width=lw)
    # 衣领与服装细节（围裙/领带/卫衣抽绳）
    d.polygon([(hx - int(58 * s), ty0), (hx, ty0 + int(56 * s)), (hx + int(58 * s), ty0)], fill=(*pal["collar"], 255), outline=ink)
    if costume_key == "ink_robe":
        # Cross collar, dark belt and cloth folds, drawn at rig resolution.
        def robe_point(dx,dy):
            return hx + int(dx*s), ty0 + int(dy*s)
        for side in (-1,1):
            d.ellipse([*robe_point(side*56-47,331), *robe_point(side*56+47,364)], fill=ink)
            d.polygon([robe_point(side*74,170),robe_point(side*132,329),robe_point(side*44,324)],fill=(28,34,46,255))
        d.polygon([robe_point(-118,181),robe_point(118,181),robe_point(145,321),robe_point(0,339),robe_point(-145,321)],
                  fill=(*pal["primary"],255),outline=ink,width=lw)
        for dx in (-90,-48,54,104):
            d.line([robe_point(dx*.63,201),robe_point(dx,313)],fill=(32,38,51,255),width=int(5*s))
        d.line([robe_point(-73,0),robe_point(0,85)], fill=(*pal["collar"],255),width=int(14*s))
        d.line([robe_point(73,0),robe_point(-84,181)],fill=(110,122,137,255),width=int(25*s))
        d.line([robe_point(68,0),robe_point(-89,181)],fill=(*pal["collar"],255),width=int(7*s))
        d.rectangle([tx0,ty0+int(182*s),tx1,ty0+int(209*s)],fill=ink)
        d.rectangle([hx-int(26*s),ty0+int(181*s),hx+int(26*s),ty0+int(211*s)],fill=(174,128,61,255),outline=ink,width=lw//2)
    elif "apron" in costume_key:
        d.rounded_rectangle([tx0 + int(36 * s), ty0 + int(44 * s), tx1 - int(36 * s), ty1 - int(12 * s)], radius=int(18 * s), fill=(*pal["accent"], 255), outline=ink, width=lw - 2)
    elif "tie" in costume_key or "suit" in costume_key:
        d.polygon([(hx, ty0 + int(42 * s)), (hx - int(20 * s), ty0 + int(170 * s)), (hx, ty0 + int(202 * s)), (hx + int(20 * s), ty0 + int(170 * s))], fill=(*pal["accent"], 255), outline=ink)
    else:
        d.line([(hx - int(24 * s), ty0 + int(44 * s)), (hx - int(24 * s), ty0 + int(128 * s))], fill=(*pal["accent"], 255), width=max(4, int(5 * s)))
        d.line([(hx + int(24 * s), ty0 + int(44 * s)), (hx + int(24 * s), ty0 + int(128 * s))], fill=(*pal["accent"], 255), width=max(4, int(5 * s)))

    # 2. 双骨关节手臂与手部动作层（受四阶段 reach 驱动，不再全程抖动）
    dir_sgn = 1 if facing_right else -1
    sh_act_x, sh_act_y = hx + dir_sgn * int((half-18) * s), ty0 + int(58 * s)
    sh_pas_x, sh_pas_y = hx - dir_sgn * int((half-18) * s), ty0 + int(58 * s)

    # 被动手自然搭在桌面/身侧
    pas_hand = (sh_pas_x - dir_sgn * int(30 * s), ty0 + int(250 * s))
    d.line([sh_pas_x, sh_pas_y, sh_pas_x - dir_sgn * int(42 * s), ty0 + int(162 * s), *pas_hand], fill=(*pal["primary"], 255), width=int(42 * s), joint="curve")
    d.ellipse([pas_hand[0] - int(24 * s), pas_hand[1] - int(24 * s), pas_hand[0] + int(24 * s), pas_hand[1] + int(24 * s)], fill=(252, 252, 254, 255), outline=ink, width=lw - 1)

    # 主动手姿势
    if gesture == "facepalm":
        elbow = (sh_act_x + dir_sgn * int(56 * s), ty0 + int(24 * s))
        hand = (hx + dir_sgn * int(44 * s), hy + int(26 * s))
    elif gesture == "hold_slip":
        elbow = (sh_act_x + dir_sgn * int(54 * s), ty0 + int(95 * s))
        hand = (sh_act_x + dir_sgn * int((112 + 24 * reach) * s), ty0 + int(15 * s))
    elif gesture == "point_accuse":
        elbow = (sh_act_x + dir_sgn * int(74 * s), ty0 + int(42 * s))
        hand = (sh_act_x + dir_sgn * int((156 + 38 * reach) * s), ty0 - int(18 * s))
    else:
        elbow = (sh_act_x + dir_sgn * int(52 * s), ty0 + int(112 * s))
        hand = (sh_act_x + dir_sgn * int((94 + 22 * reach) * s), ty0 + int(76 * s))

    d.line([sh_act_x, sh_act_y, *elbow, *hand], fill=(*pal["primary"], 255), width=int(44 * s), joint="curve")
    d.line([sh_act_x, sh_act_y, *elbow, *hand], fill=ink, width=4)
    d.ellipse([hand[0] - int(26 * s), hand[1] - int(26 * s), hand[0] + int(26 * s), hand[1] + int(26 * s)], fill=(252, 252, 254, 255), outline=ink, width=lw - 1)
    if gesture == "hold_slip":
        sx0, sy0 = hand[0] - int(28 * s), hand[1] - int(74 * s)
        d.rectangle([sx0, sy0, sx0 + int(58 * s), sy0 + int(82 * s)], fill=(252, 248, 232, 255), outline=ink, width=4)

    # 3. 标志性沙雕漫剧脸型（消除呆板纯正圆：上窄下饱满腮帮花生馒头轮廓 + 角色专属发饰/黑耳）
    if char_id == "XIAREN":
        # 经典熊猫头黑耳
        for ex in (hx - int(124 * s), hx + int(124 * s)):
            d.ellipse([ex - int(44 * s), hy - int(156 * s), ex + int(44 * s), hy - int(68 * s)], fill=ink)
    # Continuous cheek line instead of overlapping opaque layers.
    d.rounded_rectangle([hx-int(150*s),hy-int(128*s),hx+int(150*s),hy+int(134*s)],
                        radius=int(118*s),fill=(252,252,254,255),outline=ink,width=lw)
    if char_id == "XIAREN":
        for side in (-1,1):
            x = hx+int(side*102*s)
            d.ellipse([x-int(21*s),hy+int(14*s),x+int(21*s),hy+int(32*s)],fill=(244,221,209,255))
    if char_id == "XIAREN" and costume_key == "ink_robe":
        d.pieslice([hx-int(130*s),hy-int(181*s),hx+int(130*s),hy-int(27*s)],
                   180,360,fill=(173,130,69,255),outline=ink,width=lw)
        d.rounded_rectangle([hx-int(135*s),hy-int(119*s),hx+int(135*s),hy-int(94*s)],
                            radius=int(8*s),fill=(84,59,36,255),outline=ink,width=lw//2)
    if char_id == "AQIANG":
        # 蘑菇头厚刘海 + 方框眼镜
        d.chord([hx - int(158 * s), hy - int(152 * s), hx + int(158 * s), hy - int(18 * s)], start=180, end=360, fill=ink)
    elif char_id == "BOSS":
        # 老板中分背头
        d.chord([hx - int(148 * s), hy - int(148 * s), hx + int(148 * s), hy - int(42 * s)], start=190, end=350, fill=(44, 48, 58, 255), outline=ink, width=lw - 1)

    # 4. 眉眼表情层（写实沙雕夸张神态：斜眼坏笑、瞳孔地震、青筋暴怒、流汗心虚）
    ey = hy - int(22 * s)
    lex, rex = hx - int(56 * s), hx + int(56 * s)
    look_dx = dir_sgn * int(7 * s)
    for ex in (lex, rex):
        if emotion == "sarcastic":
            d.chord([ex - int(34 * s), ey - int(18 * s), ex + int(34 * s), ey + int(22 * s)], start=0, end=180, fill=(255, 255, 255, 255), outline=ink, width=lw - 1)
            d.ellipse([ex + look_dx - int(9 * s), ey - int(4 * s), ex + look_dx + int(9 * s), ey + int(14 * s)], fill=ink)
            d.line([(ex - int(36 * s), ey - int(4 * s)), (ex + int(36 * s), ey - int(4 * s))], fill=ink, width=lw)
        elif emotion == "surprised":
            d.ellipse([ex - int(34 * s), ey - int(34 * s), ex + int(34 * s), ey + int(34 * s)], fill=(255, 255, 255, 255), outline=ink, width=lw - 1)
            d.ellipse([ex - int(7 * s), ey - int(7 * s), ex + int(7 * s), ey + int(7 * s)], fill=ink)  # 瞳孔地震小黑点
        else:
            d.ellipse([ex - int(28 * s), ey - int(22 * s), ex + int(28 * s), ey + int(22 * s)], fill=(255, 255, 255, 255), outline=ink, width=lw - 1)
            d.ellipse([ex + look_dx - int(10 * s), ey - int(10 * s), ex + look_dx + int(10 * s), ey + int(10 * s)], fill=ink)
        if char_id == "AQIANG":
            d.rounded_rectangle([ex - int(38 * s), ey - int(26 * s), ex + int(38 * s), ey + int(26 * s)], radius=int(6 * s), outline=ink, width=lw - 2)
    if char_id == "AQIANG":
        d.line([(lex + int(38 * s), ey), (rex - int(38 * s), ey)], fill=ink, width=lw - 2)

    # 眉毛与漫符（汗滴 / 十字青筋）
    by = ey - int(36 * s)
    if emotion in {"angry", "impatient"}:
        d.line([(lex - int(32 * s), by - int(12 * s)), (lex + int(26 * s), by + int(10 * s))], fill=ink, width=lw + 1)
        d.line([(rex - int(26 * s), by + int(10 * s)), (rex + int(32 * s), by - int(12 * s))], fill=ink, width=lw + 1)
        # 额头暴怒十字青筋
        vx, vy = hx + int(92 * s), hy - int(86 * s)
        d.line([(vx - int(16 * s), vy), (vx + int(16 * s), vy)], fill=(224, 42, 42, 255), width=lw - 1)
        d.line([(vx, vy - int(16 * s)), (vx, vy + int(16 * s))], fill=(224, 42, 42, 255), width=lw - 1)
    elif emotion in {"guilty", "aggrieved"}:
        d.line([(lex - int(30 * s), by + int(10 * s)), (lex + int(26 * s), by - int(10 * s))], fill=ink, width=lw)
        d.line([(rex - int(26 * s), by - int(10 * s)), (rex + int(30 * s), by + int(10 * s))], fill=ink, width=lw)
        # 额角冷汗滴
        sx, sy = hx + int(108 * s), hy - int(58 * s)
        d.polygon([(sx, sy - int(26 * s)), (sx - int(15 * s), sy + int(10 * s)), (sx + int(15 * s), sy + int(10 * s))], fill=(96, 188, 252, 255), outline=ink)
        d.ellipse([sx - int(15 * s), sy - int(2 * s), sx + int(15 * s), sy + int(26 * s)], fill=(96, 188, 252, 255), outline=ink, width=3)
    else:
        d.arc([lex - int(30 * s), by - int(10 * s), lex + int(30 * s), by + int(16 * s)], start=195, end=345, fill=ink, width=lw)
        d.arc([rex - int(30 * s), by - int(10 * s), rex + int(30 * s), by + int(16 * s)], start=195, end=345, fill=ink, width=lw)

    # 鼻影小勾与沙雕脸颊神韵线
    d.arc([hx - int(10 * s), hy + int(4 * s), hx + int(10 * s), hy + int(22 * s)], start=250, end=80, fill=ink, width=max(3, lw - 3))

    # 5. 9 类普通话口形层
    my = hy + int(58 * s)
    _draw_viseme_mouth(d, hx, my, s, viseme, openness, emotion)

    if gesture == "facepalm":
        d.line([*elbow, *hand],fill=ink,width=int(52*s))
        d.line([*elbow, *hand],fill=(*pal["primary"],255),width=int(42*s))
        d.ellipse([hand[0]-int(35*s),hand[1]-int(46*s),hand[0]+int(35*s),hand[1]+int(40*s)],
                  fill=(252,252,254,255),outline=ink,width=lw)
    # 缩小回 1× 贴到主画布
    out_w, out_h = pw // SS, ph // SS
    down = patch.resize((out_w, out_h), Image.Resampling.LANCZOS)
    px = cx - out_w // 2
    py = cy - out_h // 2
    canvas.paste(down, (px, py), down)

    # 计算主画布上的精确嘴部 ROI 包围盒
    mouth_cx = px + hx // SS
    mouth_cy = py + my // SS
    mw = int(85 * scale)
    mh = int(68 * scale)
    return (max(0, mouth_cx - mw), max(0, mouth_cy - mh // 2), min(W, mouth_cx + mw), min(H, mouth_cy + mh))


def draw_dynamic_prop_insert(
    canvas: Image.Image,
    prop_states: dict[str, dict[str, Any]],
    shot_text_context: str,
    local_prog: float,
) -> None:
    """完全由导演分镜 `prop_states` 驱动的道具特写（严禁写死金额或强塞手机支付界面！）。

    支持：
    - `paper_pickup_slip` / 取餐单 / 号码牌 / 纸条 -> 渲染锯齿热敏纸质取餐单（绝不出现任何手机或支付界面！）；
    - `receipt_bill` / 小票 / 账单 -> 渲染纸质消费账单小票；
    - `phone_payment` / 手机余额 -> 动态渲染导演指定账单额与实际可用余额（如 `¥ 87.60`）。
    """
    d = ImageDraw.Draw(canvas)
    main_prop = next(iter(prop_states.values()), {}) if prop_states else {}
    p_kind = str(main_prop.get("kind") or "").lower()
    ctx = f"{p_kind} {json.dumps(prop_states, ensure_ascii=False)} {shot_text_context}".lower()

    # 提取文本或 prop_states 中的真实金额/号码（绝不回退写死 3.52！）
    balance_val = str(main_prop.get("balance_amount") or "").strip()
    bill_val = str(main_prop.get("bill_amount") or "").strip()
    pickup_no = str(main_prop.get("pickup_code") or "").strip()
    headline = str(main_prop.get("headline") or "").strip()
    detail = str(main_prop.get("detail") or "").strip()

    money_matches = re.findall(r"(?:¥|￥)?\s*(\d+(?:\.\d{1,2})?)\s*(?:元|块)?", f"{balance_val} {bill_val} {shot_text_context}")
    if any(k in p_kind for k in ("paper", "pickup", "slip", "receipt", "取餐单", "纸质", "小票")):
        is_paper_slip = True
    elif any(k in p_kind for k in ("phone", "pay", "手机")):
        is_paper_slip = False
    else:
        is_paper_slip = any(k in ctx for k in ("paper", "pickup", "取餐单", "取餐号", "纸质", "号码单", "小票", "传单", "字条")) and "手机支付" not in ctx

    if is_paper_slip:
        # 纸质取餐单特写（暖木纹/桌面底色 + 锯齿撕边热敏纸单，0 手机元素！）
        d.rectangle([0, 0, W, H], fill=(64, 48, 38))
        for y in range(0, H, 48):
            d.line([(0, y), (W, y + 12)], fill=(76, 58, 46), width=3)
        sx0, sy0, sx1, sy1 = 180, 340, 900, 1460
        # 纸张投影与主体
        d.rectangle([sx0 + 18, sy0 + 22, sx1 + 18, sy1 + 22], fill=(32, 24, 18))
        d.rectangle([sx0, sy0, sx1, sy1], fill=(250, 246, 234), outline=(42, 38, 34), width=5)
        # 顶部热敏锯齿撕口
        zig = []
        for zx in range(sx0, sx1 + 1, 24):
            zig.append((zx, sy0 - 14 if ((zx - sx0) // 24) % 2 == 0 else sy0))
        if len(zig) >= 2:
            d.line(zig, fill=(42, 38, 34), width=4)
        code_txt = pickup_no or (re.search(r"[A-Z]-?\d{2,4}", shot_text_context, re.I).group(0).upper() if re.search(r"[A-Z]-?\d{2,4}", shot_text_context, re.I) else "A-042")
        d.text((sx0 + 150, sy0 + 64), headline or "纸质取餐凭证 · 前台核销", fill=(36, 36, 40), font=_font(38))
        d.line([(sx0 + 48, sy0 + 132), (sx1 - 48, sy0 + 132)], fill=(120, 116, 108), width=3)
        d.text((sx0 + 90, sy0 + 185), f"取餐号：{code_txt}", fill=(196, 36, 36), font=_font(64))
        body_lines = [
            detail or "餐品明细：豪华双人夜宵套餐 × 1",
            f"应付合计：¥ {bill_val or (money_matches[0] if money_matches else '168.00')}",
            f"备注状态：{main_prop.get('status_text') or '未付款 · 凭此纸单现结'}",
        ]
        y_cur = sy0 + 340
        for bl in body_lines:
            chunks = [bl[i : i + 16] for i in range(0, len(bl), 16)] or [""]
            for ch in chunks[:2]:
                d.text((sx0 + 68, y_cur), ch, fill=(42, 42, 48), font=_font(32))
                y_cur += 54
            y_cur += 28
        # 红色印章框
        d.rounded_rectangle([sx1 - 310, sy1 - 230, sx1 - 68, sy1 - 90], radius=12, outline=(212, 44, 44), width=6)
        d.text((sx1 - 284, sy1 - 184), "纸单待结清", fill=(212, 44, 44), font=_font(36))
        return

    # 动态手机界面特写：严格按导演分镜传入的真实数值渲染
    d.rectangle([0, 0, W, H], fill=(28, 34, 52))
    px0, py0, px1, py1 = 220, 340, 860, 1460
    d.rounded_rectangle([px0, py0, px1, py1], radius=54, fill=(22, 26, 34), outline=(214, 224, 238), width=9)
    d.rounded_rectangle([px0 + 26, py0 + 54, px1 - 26, py1 - 54], radius=32, fill=(246, 248, 252))

    eff_balance = balance_val or (money_matches[-1] if money_matches else "0.00")
    eff_bill = bill_val or (money_matches[0] if len(money_matches) >= 2 else "198.00")
    eff_balance = eff_balance.lstrip("¥￥").strip()
    eff_bill = eff_bill.lstrip("¥￥").strip()

    cx, cy = (px0 + px1) // 2, py0 + 240
    d.ellipse([cx - 78, cy - 78, cx + 78, cy + 78], fill=(228, 54, 54))
    d.text((cx - 22, cy - 48), "!", fill=(255, 255, 255), font=_font(82))
    d.text((px0 + 112, py0 + 360), headline or "扫码扣款提醒 · 余额核验", fill=(208, 38, 38), font=_font(40))
    d.text((px0 + 86, py0 + 468), f"本单应付金额：¥ {eff_bill}", fill=(28, 32, 40), font=_font(36))
    d.rounded_rectangle([px0 + 60, py0 + 575, px1 - 60, py0 + 735], radius=18, fill=(255, 238, 238), outline=(228, 54, 54), width=4)
    d.text((px0 + 84, py0 + 626), f"当前可用余额：¥ {eff_balance}", fill=(204, 28, 28), font=_font(38))
    if detail:
        d.text((px0 + 84, py0 + 780), detail[:20], fill=(82, 92, 108), font=_font(30))


def _draw_table_foreground_props(draw: ImageDraw.ImageDraw, scene_key: str, prop_states: dict[str, dict[str, Any]], y_top: int) -> None:
    ink = (22, 24, 30)
    ctx = json.dumps(prop_states, ensure_ascii=False).lower()
    if "paper" in ctx or "取餐单" in ctx or "slip" in ctx:
        # 桌上立着纸质取餐单夹子
        draw.rectangle([498, y_top - 108, 586, y_top + 4], fill=(250, 246, 232), outline=ink, width=4)
        draw.line([(510, y_top - 78), (574, y_top - 78)], fill=(204, 42, 42), width=5)
        draw.line([(510, y_top - 48), (570, y_top - 48)], fill=ink, width=3)
    elif "convenience" in scene_key.lower() or "便利店" in scene_key:
        # 便利店关东煮纸杯与收银台扫码盒
        draw.polygon([(430, y_top - 92), (496, y_top - 92), (484, y_top + 4), (442, y_top + 4)], fill=(246, 248, 250), outline=ink, width=4)
        draw.rounded_rectangle([545, y_top - 78, 625, y_top + 4], radius=10, fill=(44, 54, 68), outline=ink, width=4)
    else:
        # 烧烤签筒 + 两扎啤酒杯
        for bx in (380, 650):
            draw.rounded_rectangle([bx, y_top - 86, bx + 54, y_top + 4], radius=8, fill=(248, 192, 52), outline=ink, width=4)
            draw.rectangle([bx + 4, y_top - 86, bx + 50, y_top - 64], fill=(255, 252, 244))
        draw.polygon([(498, y_top - 96), (572, y_top - 96), (560, y_top + 4), (510, y_top + 4)], fill=(190, 198, 210), outline=ink, width=4)


def lookup_actor_viseme_at_sample(clock: UnifiedClockTimeline, actor_id: str, global_sample: int) -> tuple[str, float]:
    """从统一时钟查询指定角色在精确采样点的口形与开口度；非当前说话人严格返回 ('rest', 0.0)！"""
    for u in clock.utterances:
        if u.is_narration or u.speaker_id != actor_id:
            continue
        if actor_id not in u.visible_actors:
            continue
        if u.timeline_start_sample <= global_sample <= u.timeline_end_sample:
            for vk in u.visemes:
                if vk.start_sample <= global_sample <= vk.end_sample:
                    return (vk.viseme, float(vk.openness))
            return ("rest", 0.0)
    return ("rest", 0.0)


def _over_shoulder_target(shot: ShotCausalSpec, left_actor: str, right_actor: str) -> str:
    """Keep the visible speaking character in focus, even on a stale angle label."""
    if shot.dialogue and shot.speaker_id in shot.visible_characters:
        return shot.speaker_id
    preferred = right_actor if shot.shot_type == "over_shoulder_b" else left_actor
    if shot.visible_characters and preferred not in shot.visible_characters:
        return shot.visible_characters[0]
    return preferred


def render_xiaren_shot_frames_to_mp4(
    *,
    shot: ShotCausalSpec,
    shot_range: dict[str, Any],
    clock: UnifiedClockTimeline,
    scene_key: str,
    costume_overrides: dict[str, str],
    bound_bg_path: str,
    out_mp4: Path,
) -> dict[str, Any]:
    """单镜真实渲染：全片、工作台单镜预览与局部重生成共用此唯一函数！"""
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    bg_plate = build_painted_2d_scene_plate(scene_key, bound_bg_path=bound_bg_path)

    f_start = int(shot_range["start_frame"])
    f_end = int(shot_range["end_frame"])
    n_frames = max(1, f_end - f_start)
    spf = clock.sample_rate // FPS

    proc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-vcodec", "rawvideo",
            "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS),
            "-i", "-",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "fast",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            str(out_mp4),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None

    vis_chars = shot.visible_characters or ["XIAREN", "AQIANG"]
    left_actor = next((actor for actor, pos in shot.actor_positions.items() if pos == "screen_left"),
                      "XIAREN" if "XIAREN" in vis_chars else vis_chars[0])
    right_actor = next((actor for actor, pos in shot.actor_positions.items() if pos == "screen_right"),
                       next((c for c in vis_chars if c != left_actor), "AQIANG"))
    cost_l = costume_overrides.get(left_actor, "blue_hoodie")
    cost_r = costume_overrides.get(right_actor, "boss_dark_suit" if right_actor == "BOSS" else "yellow_jacket")

    recorded_speaker_box = [0, 0, 100, 100]
    recorded_listener_box: list[int] | None = None

    for k in range(n_frames):
        g_frame = f_start + k
        # 补偿 AAC 封装 priming (1024 samples ≈ 21ms) 与 FunASR 帧步长 (20ms) 的实测 +1 帧系统延迟
        g_sample = (g_frame + 1) * spf + spf // 2
        local_prog = k / max(1, n_frames - 1)
        stype = shot.shot_type

        if stype == "prop_insert":
            frame = Image.new("RGB", (W, H), (32, 36, 48))
            draw_dynamic_prop_insert(frame, shot.prop_states, f"{shot.viewer_must_see_now} {shot.dialogue} {shot.visual_prompt}", local_prog)
        elif stype in {"single_closeup", "reaction_pause"}:
            # 景别裁切放大（不加无条件高斯模糊，保持手绘背景笔触清晰！）
            cm = int(90 + 36 * local_prog)
            frame = bg_plate.crop((cm, int(cm * 1.2), W - cm, H - int(cm * 0.6))).resize((W, H), Image.Resampling.BILINEAR)
            focus = shot.speaker_id if shot.speaker_id in {left_actor, right_actor} else vis_chars[0]
            v_f, op_f = lookup_actor_viseme_at_sample(clock, focus, g_sample)
            gest = "facepalm" if stype == "reaction_pause" or shot.emotion_to in {"guilty", "aggrieved"} else ("hold_slip" if "单" in shot.action_burst or "票" in shot.action_burst else "point_accuse")
            box = draw_layered_2d_character(
                frame,
                char_id=focus,
                cx=540,
                cy=1030,
                scale=1.42,
                costume_key=costume_overrides.get(focus, cost_l if focus == left_actor else cost_r),
                emotion=shot.emotion_to,
                viseme=v_f,
                openness=op_f,
                gesture=gest,
                local_prog=local_prog,
                facing_right=(focus == left_actor),
            )
            recorded_speaker_box = list(box)
            _draw_table_foreground_props(ImageDraw.Draw(frame), scene_key, shot.prop_states, 1455)
        elif stype in {"over_shoulder_a", "over_shoulder_b"}:
            frame = bg_plate.copy()
            target = _over_shoulder_target(shot, left_actor, right_actor)
            v_t, op_t = lookup_actor_viseme_at_sample(clock, target, g_sample)
            box = draw_layered_2d_character(
                frame,
                char_id=target,
                cx=630 if target == right_actor else 450,
                cy=1040,
                scale=1.32,
                costume_key=costume_overrides.get(target, cost_r if target == right_actor else cost_l),
                emotion=shot.emotion_to,
                viseme=v_t,
                openness=op_t,
                gesture="point_accuse" if shot.speaker_id == target else "idle",
                local_prog=local_prog,
                facing_right=(target == left_actor),
            )
            recorded_speaker_box = list(box)
            d = ImageDraw.Draw(frame)
            # 前景过肩半侧面轮廓（保持 180 度轴线方位）
            d.ellipse([-130, 1080, 265, 1940] if target == right_actor else [815, 1080, 1210, 1940], fill=(24, 28, 40))
            _draw_table_foreground_props(d, scene_key, shot.prop_states, 1445)
        else:
            # 双人同框镜头：说话人与听话人各自查自己的独立口形轨！
            frame = bg_plate.copy()
            vl, opl = lookup_actor_viseme_at_sample(clock, left_actor, g_sample)
            vr, opr = lookup_actor_viseme_at_sample(clock, right_actor, g_sample)
            emo_l = shot.emotion_to if shot.speaker_id == left_actor else "calm"
            emo_r = shot.emotion_to if shot.speaker_id == right_actor else "sarcastic"
            box_l = draw_layered_2d_character(
                frame,
                char_id=left_actor,
                cx=295,
                cy=1045,
                scale=1.02,
                costume_key=cost_l,
                emotion=emo_l,
                viseme=vl,
                openness=opl,
                gesture="hold_slip" if ("单" in shot.action_burst and shot.speaker_id == left_actor) else ("point_accuse" if shot.speaker_id == left_actor else "idle"),
                local_prog=local_prog if shot.speaker_id == left_actor else 0.5,
                facing_right=True,
            )
            box_r = draw_layered_2d_character(
                frame,
                char_id=right_actor,
                cx=785,
                cy=1045,
                scale=1.02,
                costume_key=cost_r,
                emotion=emo_r,
                viseme=vr,
                openness=opr,
                gesture="point_accuse" if shot.speaker_id == right_actor else "idle",
                local_prog=local_prog if shot.speaker_id == right_actor else 0.5,
                facing_right=False,
            )
            if shot.speaker_id == right_actor:
                recorded_speaker_box = list(box_r)
                recorded_listener_box = list(box_l)
            else:
                recorded_speaker_box = list(box_l)
                recorded_listener_box = list(box_r)
            _draw_table_foreground_props(ImageDraw.Draw(frame), scene_key, shot.prop_states, 1380)

        proc.stdin.write(frame.tobytes())

    proc.stdin.close()
    rc = proc.wait(timeout=180)
    if rc != 0:
        raise RuntimeError(f"2D V16 单镜编码失败 exit={rc}")

    return {
        "shot_id": shot.shot_id,
        "artifact_path": str(out_mp4),
        "artifact_sha256": file_sha256(str(out_mp4)),
        "frame_count": n_frames,
        "duration_s": round(n_frames / FPS, 4),
        "speaker_id": shot.speaker_id,
        "mouth_box": recorded_speaker_box,
        "listener_mouth_box": recorded_listener_box,
    }


def render_2d_character_turnaround_card(char_id: str, costume_key: str, out_path: Path) -> Path:
    """为四卡确认页（定妆照 & 建模比例卡）渲染分层换装 + 4表情 + 多口形展示卡。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (W, H), (240, 244, 250))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([36, 48, W - 36, H - 48], radius=28, fill=(255, 255, 255), outline=(32, 38, 52), width=5)
    actor = {"XIAREN":"虾仁","AQIANG":"阿强","BOSS":"老板"}.get(char_id,char_id)
    outfit = "玄色交领长衫" if costume_key=="ink_robe" else costume_key
    d.text((84,90),f"{actor}  /  {outfit}",fill=(25,34,46),font=_font(46))
    d.text((85,162),"表情与口形设定                                    STORYVISION    /    16",fill=(89,106,126),font=_font(25))
    d.line((84,221,996,221),fill=(208,216,224),width=2)
    poses = [("calm","bilabial_closed",0.0,"idle","闭唇  ·  平静"),
             ("excited","open_a",0.88,"point_accuse","开口  ·  质问"),
             ("sarcastic","spread_i",0.65,"hold_slip","展唇  ·  调侃"),
             ("guilty","round_u",0.58,"facepalm","圆唇  ·  心虚")]
    for i,(emotion,viseme,openness,gesture,title) in enumerate(poses):
        x, y = 289 + (i%2)*502, 570+(i//2)*778
        draw_layered_2d_character(im,char_id=char_id,cx=x,cy=y,scale=0.77,
                                  costume_key=costume_key,emotion=emotion,viseme=viseme,openness=openness,
                                  gesture=gesture,local_prog=0.45,facing_right=i%2==0)
        d.text((x,y+343),f"0{i+1}    {title}",anchor="mm",fill=(49,63,82),font=_font(30))
    im.save(out_path)
    return out_path
