"""StoryVision V15.2 — 灭霸小浣熊写实 CGI 反差喜剧旗舰管线（Section 5 受控实验 + 首帧锚定 + 真实情绪配音 + 药丸字幕）。

核心技术突破（彻底修复 V15.1 三大硬伤）：
1. 角色材质去卡通化：锁定哑光人类毛孔质感紫皮大叔（深灰圆领棉T恤 + 褪色红围裙，彻底移除塑料黄金盔甲）与根根分明写实灰褐毛发小浣熊（蓝橙拉链工装小马甲）；
2. 物理比例首帧锚定（Grounded First-Frame + Ref2VA）：每个镜头先通过 TelaImageBackend 生成包含真实空间参照物与接触阴影的高清 9:16 首帧（严格锁定紫霸 2.15m 居左、小浣熊 0.75m 站餐桌/板凳居右的 180 度轴线与固定体型差），再送入 Ref2VA 生成动态表演视频，杜绝 S02 巨人化穿帮；
3. 零重叠语音与抖音红底药丸字幕：先由 ChatTTS 生成真实神经网络情绪对白，按实测语音秒数弹性决定每个镜头的生成与剪辑时长，并在画面下 1/6 安全区绘制单句紧凑红底白字药丸字幕，100% 杜绝双字幕重叠与挡脸。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from storyvision.core.audio import synth
from storyvision.core.audio.sound_studio_v12 import _decode_to_stereo_48k, _smooth_ducking_envelope
from storyvision.core.backends.base import RenderRequest
from storyvision.core.backends.image_base import ImageRequest
from storyvision.core.shot_manager.shot import ShotCard
from storyvision.plugins.video_tela import REF2VA_CHECKPOINT, TelaBackend
from storyvision.plugins.vision_tela import TelaImageBackend
from storyvision.v15.emotional_voice_v152 import synthesize_batch_emotional_lines
from storyvision.v15.sound_events import comedy_sfx
from storyvision.v15.stateful_director_v152 import (
    LogicalShotSpec,
    align_shots_to_actual_dialogue_durations,
    validate_and_enforce_continuity,
)
from storyvision.visual_quality.gpu_lock import acquire_gpu_lock

IP_DIR_V152 = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v15.2/series_assets/thanos_raccoon_v152")


def ensure_v152_photorealistic_ip_assets() -> dict[str, str]:
    """生成并锁定 V15.2 电影级哑光皮肤日常服饰版紫霸、写实毛发小浣熊及合租屋空场景母板。"""
    IP_DIR_V152.mkdir(parents=True, exist_ok=True)
    reg_p = IP_DIR_V152 / "ip_registry_v152.json"
    if reg_p.is_file():
        d = json.loads(reg_p.read_text("utf-8"))
        if all(Path(p).is_file() for p in d.get("assets", {}).values()):
            return d["assets"]

    specs = {
        "C_THANOS_matte": (
            "Raw live-action 35mm cinema film photograph, VFX practical makeup look, "
            "a bulky 2.15m bald purple-skinned middle-aged titan uncle with realistic matte human skin pores, "
            "fine wrinkles and vertical chin grooves, wearing a plain faded dark-grey cotton crew-neck T-shirt "
            "and a wrinkled red Chinese kitchen apron, NO armor, NO gold, warm apartment window and tungsten light, "
            "natural film grain, shallow depth of field, vertical 9:16, no text"
        ),
        "C_RACCOON_fur": (
            "Raw live-action 35mm cinema film photograph, Weta Digital photorealistic creature VFX, "
            "a 0.75m anthropomorphic raccoon with ultra-detailed layered grey-brown fur strands, wet black nose, "
            "whiskers and expressive amber eyes, wearing a casual faded blue-and-orange zip utility vest, "
            "standing on a wooden dining stool in warm Chinese apartment lighting, natural film grain, vertical 9:16, no text"
        ),
        "SC_APARTMENT_PLATE": (
            "Raw live-action 35mm cinema photograph of an authentic lived-in Chinese old apartment dining room, "
            "wooden dining table in center foreground with paper electricity bill and stainless steel tray, "
            "white refrigerator with magnets on left wall, sunlit window with curtains on right, warm practical ceiling lamp, "
            "realistic contact shadows, completely empty room, NO people, NO animals, vertical 9:16, no text"
        ),
    }
    assets: dict[str, str] = {}
    img_backend = TelaImageBackend(checkpoint=REF2VA_CHECKPOINT)
    with acquire_gpu_lock(owner="v152:ip_assets_matte", timeout_s=1800):
        for idx, (name, prompt) in enumerate(specs.items(), 1):
            out_png = IP_DIR_V152 / f"{name}.png"
            if not out_png.is_file():
                res = img_backend.generate(
                    ImageRequest(
                        prompt=prompt,
                        label=name,
                        refs=[],
                        negative="shiny gold armor, cartoon, anime, Pixar, 3d toy, plastic skin, smooth airbrushed, blurry, text, watermark",
                        width=480,
                        height=864,
                        seed=15210 + idx * 7,
                        sampler="euler",
                        steps=6,
                        shift="1/1",
                    ),
                    IP_DIR_V152,
                )
                if res.error or not res.path:
                    raise RuntimeError(f"V15.2 IP 资产 {name} 生成失败: {res.error}")
                if Path(res.path).resolve() != out_png.resolve():
                    shutil.copyfile(res.path, out_png)
            assets[name] = str(out_png)

    reg_p.write_text(json.dumps({"version": "V15.2", "assets": assets, "created_at": time.time()}, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return assets


def _burn_douyin_pill_subtitles(video_in: Path, audio_m4a: Path, timeline: list[dict[str, Any]], title: str, video_out: Path) -> None:
    """使用 Pillow 逐帧叠加紧凑的抖音红底白字圆角药丸字幕（画面下 15% 安全区，绝不挡脸，100% 零双句重叠）。"""
    font_p = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
    f_sub = ImageFont.truetype(font_p, 42) if Path(font_p).is_file() else ImageFont.load_default()
    f_tag = ImageFont.truetype(font_p, 34) if Path(font_p).is_file() else ImageFont.load_default()

    # 用 ffmpeg pipe 读取视频帧并绘制药丸字幕后写回（25s 1080x1920 仅约 600 帧，纯内存管道约 8 秒完成）
    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,nb_frames:format=duration", "-of", "json", str(video_in)],
            text=True,
        )
    )
    w = int(probe["streams"][0]["width"])
    h = int(probe["streams"][0]["height"])
    frame_bytes = w * h * 3

    dec = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", str(video_in), "-f", "rawvideo", "-pix_fmt", "rgb24", "-r", "24", "-"],
        stdout=subprocess.PIPE,
    )
    enc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-vcodec", "rawvideo", "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", "24", "-i", "-",
            "-i", str(audio_m4a),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-crf", "18", "-preset", "fast",
            "-c:a", "copy",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-movflags", "+faststart",
            str(video_out),
        ],
        stdin=subprocess.PIPE,
    )
    assert dec.stdout is not None and enc.stdin is not None
    fi = 0
    while True:
        buf = dec.stdout.read(frame_bytes)
        if len(buf) < frame_bytes:
            break
        t = fi / 24.0
        im = Image.frombytes("RGB", (w, h), buf)
        draw = ImageDraw.Draw(im)

        # 前 2.6 秒左上角简洁剧名角标（不遮挡主体）
        if t <= 2.6:
            bbox_t = draw.textbbox((0, 0), title[:18], font=f_tag)
            tw_t = bbox_t[2] - bbox_t[0]
            draw.rounded_rectangle([56, 96, 56 + tw_t + 44, 158], radius=16, fill=(208, 38, 38), outline=(255, 255, 255), width=2)
            draw.text((78, 106), title[:18], fill=(255, 255, 255), font=f_tag)

        # 查找当前唯一有效台词（严格非重叠）
        active_line = ""
        for row in timeline:
            if row["dialogue"] and row["subtitle_start_s"] <= t <= row["subtitle_end_s"]:
                spk = row.get("speaker_name") or ""
                active_line = f"{spk}：{row['dialogue']}" if spk else row["dialogue"]
                break

        if active_line:
            lines: list[str] = []
            cur = ""
            for ch in active_line:
                cur += ch
                if len(cur) >= 16:
                    lines.append(cur)
                    cur = ""
            if cur:
                lines.append(cur)
            lines = lines[:2]
            widths = [draw.textbbox((0, 0), ln, font=f_sub)[2] for ln in lines]
            box_w = min(w - 80, max(widths) + 56)
            box_h = 34 + len(lines) * 54
            bx0 = (w - box_w) // 2
            by0 = h - 295 if len(lines) == 1 else h - 335
            draw.rounded_rectangle([bx0, by0, bx0 + box_w, by0 + box_h], radius=22, fill=(196, 36, 38), outline=(255, 240, 220), width=3)
            for li, ln in enumerate(lines):
                lw_i = draw.textbbox((0, 0), ln, font=f_sub)[2]
                draw.text(((w - lw_i) // 2, by0 + 14 + li * 54), ln, fill=(255, 255, 255), font=f_sub)

        enc.stdin.write(im.tobytes())
        fi += 1

    dec.stdout.close()
    enc.stdin.close()
    dec.wait(timeout=60)
    rc = enc.wait(timeout=180)
    if rc != 0:
        raise RuntimeError(f"药丸字幕合成失败 exit={rc}")


def run_cgi_controlled_ab_shot(out_dir: Path) -> dict[str, Any]:
    """执行 Section 5 受控实验：对比方案 A（V15.1 无首帧直接 Ref2VA）与方案 B（V15.2 空间比例锚定首帧 + 哑光材质 + Ref2VA）。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ip = ensure_v152_photorealistic_ip_assets()
    img_backend = TelaImageBackend(checkpoint=REF2VA_CHECKPOINT)
    vid_backend = TelaBackend(checkpoint=REF2VA_CHECKPOINT, dwd_adapter="", steps=6)

    test_prompt = (
        "Raw live-action 35mm cinema medium two-shot inside a lived-in Chinese apartment dining room: "
        "on the left, 2.15m purple-skinned uncle in faded grey T-shirt and red apron awkwardly hides a stainless tray of dried sweet potatoes behind his back; "
        "on the right, 0.75m photorealistic raccoon in blue-orange vest stands on a wooden stool holding up a paper electricity bill pointing accusingly at him, "
        "unified warm window and ceiling light, realistic contact shadows on wooden table, vertical 9:16"
    )
    refs = [Path(ip["SC_APARTMENT_PLATE"]), Path(ip["C_THANOS_matte"]), Path(ip["C_RACCOON_fur"])]

    t0 = time.monotonic()
    with acquire_gpu_lock(owner="v152:cgi_ab_test", timeout_s=2400):
        # 方案 A：无首帧直出
        card_a = ShotCard(shot_id="AB_DIRECT", plot_basis="对峙查电费", framing="中景", action=test_prompt, duration_s=3.5)
        res_a = vid_backend.render(
            RenderRequest(
                shot=card_a,
                first_frame=None,
                aspect="9:16",
                duration_s=3.5,
                extra={
                    "engine": "ref2va",
                    "out_dir": str(out_dir / "route_a_direct"),
                    "ref_paths": [str(p) for p in refs[1:]],
                    "custom_wh": (480, 864),
                    "seed": 15255,
                    "negative_prompt": "shiny gold armor, cartoon, anime, giant kaiju, blurry, text, watermark",
                    "audio_mode": "none",
                },
            )
        )
        t_a = round(time.monotonic() - t0, 2)

        # 方案 B：先生成多参考空间锚定高清首帧 -> 再驱动视频
        t1 = time.monotonic()
        kf_res = img_backend.generate(
            ImageRequest(
                prompt=test_prompt,
                label="ab_grounded_first_frame",
                refs=refs,
                negative="shiny gold armor, cartoon, anime, giant kaiju, plastic skin, blurry, text, watermark",
                width=480,
                height=864,
                seed=15255,
                sampler="euler",
                steps=6,
                shift="1/1",
            ),
            out_dir / "route_b_grounded",
        )
        if kf_res.error or not kf_res.path:
            raise RuntimeError(f"方案B首帧生成失败: {kf_res.error}")
        card_b = ShotCard(shot_id="AB_GROUNDED", plot_basis="对峙查电费", framing="中景", action=test_prompt, duration_s=3.5)
        res_b = vid_backend.render(
            RenderRequest(
                shot=card_b,
                first_frame=Path(kf_res.path),
                aspect="9:16",
                duration_s=3.5,
                extra={
                    "engine": "ref2va",
                    "out_dir": str(out_dir / "route_b_grounded"),
                    "ref_paths": [str(p) for p in refs],
                    "custom_wh": (480, 864),
                    "seed": 15255,
                    "negative_prompt": "shiny gold armor, cartoon, anime, giant kaiju, blurry, text, watermark",
                    "audio_mode": "none",
                },
            )
        )
        t_b = round(time.monotonic() - t1, 2)

    report = {
        "route_a_direct_ref2va": {"video": str(res_a.output), "elapsed_s": t_a, "error": res_a.error},
        "route_b_grounded_first_frame_hybrid": {
            "first_frame": str(kf_res.path),
            "video": str(res_b.output),
            "elapsed_s": t_b,
            "error": res_b.error,
        },
    }
    (out_dir / "cgi_ab_experiment.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return report


def parse_srt_to_non_overlapping_cues(srt_text: str) -> list[dict[str, Any]]:
    """解析 SRT 并强制裁剪重叠时间戳（后一句开始前 0.04s 强制结束前一句），100% 消除双字幕叠印。"""
    import re

    def _to_sec(ts: str) -> float:
        hh, mm, rest = ts.strip().split(":")
        ss, ms = rest.replace(".", ",").split(",")
        return int(hh) * 3600 + int(mm) * 60 + int(ss) + int(ms) / 1000.0

    blocks = re.split(r"\n\s*\n", srt_text.strip())
    cues: list[dict[str, Any]] = []
    for b in blocks:
        lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_line = next((ln for ln in lines if "-->" in ln), "")
        if not ts_line:
            continue
        a, b_ts = ts_line.split("-->", 1)
        idx_ts = lines.index(ts_line)
        txt = " ".join(lines[idx_ts + 1 :]).strip()
        if not txt:
            continue
        cues.append({"subtitle_start_s": _to_sec(a), "subtitle_end_s": _to_sec(b_ts), "dialogue": txt, "speaker_name": ""})

    cues.sort(key=lambda x: x["subtitle_start_s"])
    for i in range(len(cues) - 1):
        if cues[i]["subtitle_end_s"] >= cues[i + 1]["subtitle_start_s"] - 0.03:
            cues[i]["subtitle_end_s"] = max(cues[i]["subtitle_start_s"] + 0.3, round(cues[i + 1]["subtitle_start_s"] - 0.04, 3))
    return cues


def burn_clean_9x16_subtitles_on_master(
    video_in: Path,
    srt_text: str,
    title: str,
    video_out: Path,
    *,
    style_mode: str = "pill",  # "pill" (写实CGI红底白字药丸) | "golden" (虾仁2D黄金黑边)
) -> None:
    """在正式工作台 9:16 导出阶段绘制不挡脸、不重叠的短视频高对比字幕（保留输入视频原有音轨）。"""
    cues = parse_srt_to_non_overlapping_cues(srt_text)
    if not cues:
        shutil.copyfile(video_in, video_out)
        return

    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(video_in)],
            text=True,
        )
    )
    w = int(probe["streams"][0]["width"])
    h = int(probe["streams"][0]["height"])
    scale_k = w / 1080.0
    font_p = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
    f_sub = ImageFont.truetype(font_p, max(22, int(44 * scale_k))) if Path(font_p).is_file() else ImageFont.load_default()
    frame_bytes = w * h * 3

    dec = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", str(video_in), "-f", "rawvideo", "-pix_fmt", "rgb24", "-r", "24", "-"],
        stdout=subprocess.PIPE,
    )
    enc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-vcodec", "rawvideo", "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", "24", "-i", "-",
            "-i", str(video_in),
            "-map", "0:v:0", "-map", "1:a:0?",
            "-c:v", "libx264", "-crf", "17", "-preset", "fast",
            "-c:a", "copy",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-movflags", "+faststart",
            str(video_out),
        ],
        stdin=subprocess.PIPE,
    )
    assert dec.stdout is not None and enc.stdin is not None
    fi = 0
    while True:
        buf = dec.stdout.read(frame_bytes)
        if len(buf) < frame_bytes:
            break
        t = fi / 24.0
        im = Image.frombytes("RGB", (w, h), buf)
        draw = ImageDraw.Draw(im)
        active = next((c["dialogue"] for c in cues if c["subtitle_start_s"] <= t <= c["subtitle_end_s"]), "")
        if active:
            lines: list[str] = []
            cur = ""
            for ch in active:
                cur += ch
                if len(cur) >= 16:
                    lines.append(cur)
                    cur = ""
            if cur:
                lines.append(cur)
            lines = lines[:2]
            line_h = max(28, int(56 * scale_k))
            if style_mode == "golden":
                by0 = h - int((270 if len(lines) == 1 else 330) * scale_k)
                st = max(2, int(4 * scale_k))
                for li, ln in enumerate(lines):
                    lw_i = draw.textbbox((0, 0), ln, font=f_sub)[2]
                    tx, ty = (w - lw_i) // 2, by0 + li * line_h
                    for ox in (-st, 0, st):
                        for oy in (-st, 0, st):
                            if ox or oy:
                                draw.text((tx + ox, ty + oy), ln, fill=(14, 14, 18), font=f_sub)
                    draw.text((tx, ty), ln, fill=(255, 224, 92), font=f_sub)
            else:
                widths = [draw.textbbox((0, 0), ln, font=f_sub)[2] for ln in lines]
                box_w = min(w - int(70 * scale_k), max(widths) + int(52 * scale_k))
                box_h = int(28 * scale_k) + len(lines) * line_h
                bx0 = (w - box_w) // 2
                by0 = h - int((285 if len(lines) == 1 else 335) * scale_k)
                draw.rounded_rectangle([bx0, by0, bx0 + box_w, by0 + box_h], radius=int(20 * scale_k), fill=(196, 36, 38), outline=(255, 240, 220), width=max(2, int(3 * scale_k)))
                for li, ln in enumerate(lines):
                    lw_i = draw.textbbox((0, 0), ln, font=f_sub)[2]
                    draw.text(((w - lw_i) // 2, by0 + int(12 * scale_k) + li * line_h), ln, fill=(255, 255, 255), font=f_sub)
        enc.stdin.write(im.tobytes())
        fi += 1

    dec.stdout.close()
    enc.stdin.close()
    dec.wait(timeout=60)
    rc = enc.wait(timeout=180)
    if rc != 0:
        raise RuntimeError(f"9:16 字幕渲染失败 exit={rc}")
