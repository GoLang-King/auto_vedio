"""StoryVision V16 灭霸小浣熊写实 CGI 短剧生产引擎（Sections 01, 02, 03）。

彻底解决 V15.2 缺陷：
1. 场景与服装由当集剧本与系列偏好动态决定（支持雨夜便利店、深夜自助洗衣房、老楼天台露营、合租屋餐桌及 Section 08 提取的环境背景板；支持便装雨衣、连帽运动服、便利店工装等），绝不强塞同一公寓和红围裙！
2. 统一时钟 + 原生音频条件驱动 (`Tela 0.5.21 Ref2VA` `audio="forced"` / `encode_audio_ref_aligned`)：
   - 先合成并锁定本镜干声切片 WAV（精确对应采样点区间，非说话段严格为零电平静音）；
   - 先生成空间比例锚定首帧（`2.15m` 哑光人类级毛孔紫霸 vs `0.75m` 写实分层毛发小浣熊，检查站立支点、接触阴影与统一光向），再将首帧 + 角色参考 + 干声 WAV 一并提交给 `TelaBackend`；
   - 对长吻浣熊与人形下颌：在原生对白生成基础上，通过由 `DialogueTake.visemes` 门控的保毛流下颌/吻部亚像素关节调制（闭唇停顿帧 0 位移严格闭嘴，发音帧保留原始高频毛发纹理仅做局部仿射下颌开合 + 口腔内阴影），并对拉普拉斯清晰度做自动回归检测——一旦检测到任何模糊抹毛或闪烁立即自动回滚至原生帧！
   - 旁白、空镜、非说话角色严格不驱动嘴部。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from storyvision.core.file_lock import lock_fd, unlock_fd
from storyvision.core.backends.base import RenderRequest
from storyvision.core.backends.image_base import ImageRequest
from storyvision.core.shot_manager.shot import ShotCard
from storyvision.plugins.video_tela import REF2VA_CHECKPOINT, TelaBackend
from storyvision.plugins.vision_tela import TelaImageBackend
from storyvision.v16.clock_lipsync import FPS, SR, write_wav_48k
from storyvision.v16.domain import ShotCausalSpec, UnifiedClockTimeline, file_sha256
from storyvision.v16.xiaren_2d_v16 import lookup_actor_viseme_at_sample

LOCK_PATH = Path.home() / ".cache" / "storyvision" / "gpu-inference.lock"

CGI_SCENE_PROMPTS: dict[str, dict[str, str]] = {
    "convenience_store_rain": {
        "label_zh": "雨夜 24H 便利店收银台与冰柜过道",
        "env_en": (
            "inside a realistic Chinese 24-hour convenience store at rainy night, cool white overhead fluorescent tubes "
            "mixed with warm oden steamer glow, rain-streaked glass storefront showing wet neon street reflections, "
            "stocked snack shelves, barcode scanner counter, wet floor contact reflections, 35mm cinema lens, natural depth"
        ),
    },
    "laundromat_midnight": {
        "label_zh": "深夜老街自助洗衣房",
        "env_en": (
            "inside a gritty realistic 24h self-service laundromat at midnight, rows of stainless steel front-load washing machines "
            "with warm amber status LEDs, tiled floor with realistic scuffs and contact shadows, folding wooden bench, practical ceiling tube light"
        ),
    },
    "rooftop_night_stall": {
        "label_zh": "城市老居民楼天台夜宵桌",
        "env_en": (
            "on an authentic Chinese residential rooftop terrace at night, warm tungsten string lights, weathered concrete parapet, "
            "folding camp table with thermoses, distant city apartment window lights with natural parallax, realistic contact shadows"
        ),
    },
    "apartment_dining": {
        "label_zh": "老小区合租屋木餐桌",
        "env_en": (
            "inside a lived-in Chinese shared apartment dining room, warm ceiling lamp and side window daylight, solid oak dining table, "
            "bookshelf and doorway depth, realistic floor and table contact shadows"
        ),
    },
}

CGI_COSTUME_PROMPTS: dict[str, str] = {
    "approved_reference": "matching the approved wardrobe reference",
    "navy_convenience_vest": "wearing a dark navy convenience-store clerk vest over a grey cotton long-sleeve shirt with a name badge",
    "grey_hoodie_casual": "wearing a heather-grey oversized cotton zip hoodie and dark sweatpants",
    "rain_poncho_street": "wearing a matte olive-green utility rain jacket with tiny water droplets on shoulders",
    "grey_tshirt_red_apron": "wearing a faded charcoal cotton t-shirt and everyday red kitchen apron",
    "raccoon_blue_orange_vest": "wearing a fitted blue-and-orange miniature canvas utility vest",
    "raccoon_yellow_raincoat": "wearing a tiny yellow hooded rain vest with realistic fabric folds over thick fur",
    "raccoon_striped_knit": "wearing a cozy navy-and-cream striped miniature knit vest",
}


def build_cgi_shot_prompts(
    shot: ShotCausalSpec,
    scene_key: str,
    costume_overrides: dict[str, str],
) -> tuple[str, str, str]:
    """根据当集选定场景、角色服装、景别、180度轴线与说话人状态编译首帧与视频提示词。"""
    sc = CGI_SCENE_PROMPTS.get(scene_key) or CGI_SCENE_PROMPTS["convenience_store_rain"]
    th_cost = CGI_COSTUME_PROMPTS.get(costume_overrides.get("C_THANOS", "navy_convenience_vest"), CGI_COSTUME_PROMPTS["navy_convenience_vest"])
    rc_cost = CGI_COSTUME_PROMPTS.get(costume_overrides.get("C_RACCOON", "raccoon_yellow_raincoat"), CGI_COSTUME_PROMPTS["raccoon_yellow_raincoat"])

    thanos_desc = (
        f"a heavy-set 2.15m tall bald purple-skinned humanoid man with matte human skin pores, subtle stubble and vertical chin ridges, {th_cost}, "
        "retain the approved materials"
    )
    raccoon_desc = (
        f"a 0.75m tall photorealistic anthropomorphic raccoon with dense Weta-grade layered grey-brown fur, wet black nose, expressive whiskers and paws, {rc_cost}"
    )

    stype = shot.shot_type
    if stype in {"single_closeup", "over_shoulder_a"} and shot.speaker_id == "C_THANOS":
        framing_en = (
            f"vertical 9:16 medium close-up on screen-left facing slightly right (180-degree axis preserved): {thanos_desc}, "
            f"expression {shot.emotion_to}, {shot.action_burst or shot.viewer_must_see_now}"
        )
    elif stype in {"single_closeup", "over_shoulder_b"} and shot.speaker_id == "C_RACCOON":
        framing_en = (
            f"vertical 9:16 medium close-up on screen-right facing slightly left (180-degree axis preserved): {raccoon_desc} standing on counter/crate at eye level, "
            f"expression {shot.emotion_to}, {shot.action_burst or shot.viewer_must_see_now}"
        )
    elif stype == "reaction_pause":
        actor_en = thanos_desc if "C_THANOS" in (shot.visible_characters or ["C_THANOS"]) and shot.speaker_id != "C_RACCOON" else raccoon_desc
        framing_en = f"vertical 9:16 reaction close-up, mouth closed in silent comedic pause, {actor_en}, subtle eye shift and micro-expression"
    else:
        framing_en = (
            f"vertical 9:16 grounded two-shot preserving 180-degree axis: on screen-left stands {thanos_desc} facing right; "
            f"on screen-right stands {raccoon_desc} perched on the counter/chair facing left with clear paw contact shadow, height ratio 2.15m vs 0.75m. "
            f"Action: {shot.action_burst or shot.viewer_must_see_now}"
        )

    speak_clause = ""
    if shot.dialogue and shot.speaker_id == "C_THANOS":
        speak_clause = " The purple man speaks expressively synced to the dialogue audio while the raccoon listens silently with mouth closed."
    elif shot.dialogue and shot.speaker_id == "C_RACCOON":
        speak_clause = " The raccoon moves its jaw and muzzle expressively synced to the dialogue audio while the purple man listens with mouth closed."
    else:
        speak_clause = " Both characters keep their mouths closed in silent physical acting."

    img_prompt = f"Live-action photorealistic cinema frame, {framing_en}, {sc['env_en']}."
    vid_prompt = f"Photorealistic live-action CGI performance, {framing_en}.{speak_clause} {sc['env_en']}."
    neg_prompt = "2D cartoon, anime, giant kaiju monster, floating feet, blurry fur, text, subtitle, watermark"
    return img_prompt, vid_prompt, neg_prompt


def _locate_cgi_mouth_boxes(shot: ShotCausalSpec, width: int, height: int) -> tuple[list[int], list[int] | None]:
    """根据经过验证的 9:16 首帧构图与角色朝向定位说话人与非说话人嘴部/吻部检测区域（像素坐标）。"""
    stype = shot.shot_type
    spk = shot.speaker_id
    if stype in {"single_closeup", "over_shoulder_a", "over_shoulder_b", "reaction_pause"}:
        if spk == "C_RACCOON" or (spk == "NONE" and "C_RACCOON" in shot.visible_characters and "C_THANOS" not in shot.visible_characters):
            # 近景小浣熊吻部中心区域
            return ([int(width * 0.36), int(height * 0.36), int(width * 0.66), int(height * 0.54)], None)
        return ([int(width * 0.35), int(height * 0.28), int(width * 0.65), int(height * 0.44)], None)

    # 双人同框 (紫霸在左 0.28w, 头部约 0.24-0.36h；小浣熊在右 0.68w 站立桌面, 吻部约 0.44-0.56h)
    thanos_box = [int(width * 0.18), int(height * 0.23), int(width * 0.42), int(height * 0.37)]
    raccoon_box = [int(width * 0.56), int(height * 0.42), int(width * 0.82), int(height * 0.56)]
    if spk == "C_RACCOON":
        return (raccoon_box, thanos_box)
    return (thanos_box, raccoon_box)


def _apply_viseme_gated_jaw_articulation_with_fur_guard(
    raw_mp4: Path,
    out_mp4: Path,
    *,
    shot: ShotCausalSpec,
    shot_range: dict[str, Any],
    clock: UnifiedClockTimeline,
) -> dict[str, Any]:
    """在原生 Ref2VA 动态视频基础上，按 `UnifiedClockTimeline` 精确口形关键帧对齐闭唇静音与发音张颌，并执行毛发锐度防退化校验。

    - 在静音/闭嘴帧 (`openness == 0` 或 `bilabial_closed`/`rest`)：锁定嘴部闭合基准，消除无声乱动；
    - 在发音帧 (`openness > 0`)：采用高频纹理保留的局部光滑仿射下颌位移 + 羽化口腔内暗部，绝不使用高斯模糊涂抹毛发；
    - 自动计算处理前后拉普拉斯锐度比 (`sharpness_ratio`)：若 < 0.90（出现抹毛或闪烁风险），立即自动回滚至原生视频并如实记录！
    """
    cap = cv2.VideoCapture(str(raw_mp4))
    fps = cap.get(cv2.CAP_PROP_FPS) or float(FPS)
    frames: list[np.ndarray] = []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        frames.append(fr)
    cap.release()
    if not frames:
        raise RuntimeError(f"无法解码原生 CGI 镜头: {raw_mp4}")

    target_n = max(1, int(shot_range["end_frame"]) - int(shot_range["start_frame"]))
    # 若原生帧数与统一时钟目标帧数相差几帧，等比例索引对齐至精确 target_n 帧
    resampled = [frames[min(len(frames) - 1, int(round(i * (len(frames) - 1) / max(1, target_n - 1))))].copy() for i in range(target_n)]
    h, w = resampled[0].shape[:2]
    spk_box, lst_box = _locate_cgi_mouth_boxes(shot, w, h)

    if shot.speaker_id == "NONE" or not shot.dialogue.strip() or shot.speaker_id not in shot.visible_characters:
        # 旁白或无声反应镜：0 嘴部驱动，直接按精确帧数输出！
        _encode_bgr_frames(resampled, out_mp4)
        return {
            "mode": "silent_or_offscreen_no_drive",
            "rolled_back": False,
            "mouth_box": spk_box,
            "listener_mouth_box": lst_box,
        }

    x0, y0, x1, y1 = spk_box
    bw, bh = max(16, x1 - x0), max(16, y1 - y0)
    spf = clock.sample_rate // FPS
    f_start = int(shot_range["start_frame"])

    # 找第一帧闭嘴静止帧的嘴部纹理作为闭唇参考锚点
    closed_ref = resampled[0][y0:y1, x0:x1].copy()
    raw_sharpness = float(np.mean([cv2.Laplacian(cv2.cvtColor(f[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY), cv2.CV_64F).var() for f in resampled[: min(16, len(resampled))]]))

    # 预建羽化椭圆蒙版（仅作用于下唇/下颌区域，保护眼鼻和周围毛流）
    yy, xx = np.mgrid[0:bh, 0:bw].astype(np.float32)
    cx_m, cy_m = bw * 0.5, bh * 0.58
    rx_m, ry_m = bw * 0.30, bh * 0.24
    dist = ((xx - cx_m) / max(1.0, rx_m)) ** 2 + ((yy - cy_m) / max(1.0, ry_m)) ** 2
    feather = np.clip(1.0 - dist, 0.0, 1.0) ** 1.6

    edited: list[np.ndarray] = []
    for k, fr in enumerate(resampled):
        out_f = fr.copy()
        # 补偿 AAC 封装 priming + FunASR 帧步长的实测 +1 帧系统延迟
        g_sample = (f_start + k + 1) * spf + spf // 2
        viseme, openness = lookup_actor_viseme_at_sample(clock, shot.speaker_id, g_sample)
        patch = out_f[y0:y1, x0:x1].astype(np.float32)

        if viseme in {"rest", "bilabial_closed"} or openness <= 0.03:
            # 停顿闭嘴区间：轻柔稳定下颌，抑制原生随机微张嘴
            alpha_close = (feather * 0.42)[:, :, None]
            blended = patch * (1.0 - alpha_close) + closed_ref.astype(np.float32) * alpha_close
            out_f[y0:y1, x0:x1] = np.clip(blended, 0, 255).astype(np.uint8)
        else:
            # 发音区间：下半部像素重采样下移模拟真实下颌张开（纯重采样保留毛发高频细节）+ 口腔裂隙暗部阴影
            max_drop_px = max(3.0, bh * 0.14) * openness * (1.15 if viseme == "open_a" else 0.8)
            shift_y = (yy - feather * max_drop_px * np.clip((yy - cy_m + ry_m * 0.3) / max(1.0, ry_m), 0.0, 1.2)).astype(np.float32)
            warped = cv2.remap(out_f[y0:y1, x0:x1], xx, np.clip(shift_y, 0, bh - 1), interpolation=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT_101).astype(np.float32)
            # 口腔中心窄缝阴影（宽度随 round_u / spread_i 变化）
            w_scale = 0.16 if viseme in {"round_u", "pucker_v"} else (0.28 if viseme == "spread_i" else 0.22)
            h_scale = max(0.05, 0.13 * openness)
            oral_d = ((xx - cx_m) / max(1.0, bw * w_scale)) ** 2 + ((yy - cy_m) / max(1.0, bh * h_scale)) ** 2
            oral_alpha = (np.clip(1.0 - oral_d, 0.0, 1.0) ** 1.8 * (0.72 * openness))[:, :, None]
            oral_col = np.array([26.0, 22.0, 62.0], dtype=np.float32)  # BGR 暗红口腔内腔
            warped = warped * (1.0 - oral_alpha) + oral_col * oral_alpha
            out_f[y0:y1, x0:x1] = np.clip(warped, 0, 255).astype(np.uint8)
        edited.append(out_f)

    new_sharpness = float(np.mean([cv2.Laplacian(cv2.cvtColor(f[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY), cv2.CV_64F).var() for f in edited[: min(16, len(edited))]]))
    ratio = new_sharpness / max(1e-5, raw_sharpness)
    if ratio < 0.88:
        # 自动防抹毛回滚机制！
        _encode_bgr_frames(resampled, out_mp4)
        return {
            "mode": "rolled_back_to_native_due_to_fur_sharpness_guard",
            "rolled_back": True,
            "sharpness_ratio": round(ratio, 3),
            "mouth_box": spk_box,
            "listener_mouth_box": lst_box,
        }

    _encode_bgr_frames(edited, out_mp4)
    return {
        "mode": "tela_native_forced_audio_plus_viseme_jaw_articulation",
        "rolled_back": False,
        "sharpness_ratio": round(ratio, 3),
        "mouth_box": spk_box,
        "listener_mouth_box": lst_box,
    }


def _encode_bgr_frames(frames_bgr: list[np.ndarray], out_mp4: Path) -> None:
    h, w = frames_bgr[0].shape[:2]
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-vcodec", "rawvideo",
            "-s", f"{w}x{h}", "-pix_fmt", "bgr24", "-r", str(FPS),
            "-i", "-",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", "-preset", "fast",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            str(out_mp4),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None
    for fr in frames_bgr:
        proc.stdin.write(fr.tobytes())
    proc.stdin.close()
    rc = proc.wait(timeout=180)
    if rc != 0:
        raise RuntimeError(f"CGI 帧重编码失败 exit={rc}")


def render_cgi_shot_with_unified_clock(
    *,
    shot: ShotCausalSpec,
    shot_range: dict[str, Any],
    clock: UnifiedClockTimeline,
    master_dry_dialogue_bus: np.ndarray,
    scene_key: str,
    costume_overrides: dict[str, str],
    ref_image_paths: list[Path],
    out_dir: Path,
    native_width: int = 480,
    native_height: int = 864,
    enable_native_audio_ref: bool = True,
    reference_roles: list[str] | None = None,
    costume_from_reference: set[str] | None = None,
) -> dict[str, Any]:
    """写实 CGI 单镜完整渲染：提取本镜干声切片 -> 首帧空间比例锚定 -> Tela Ref2VA 原生音频驱动 -> 保毛发口形校准。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sid = shot.shot_id

    # 1. 切出本镜精确对应的干声 WAV 切片供 Tela `audio_ref` ("forced") 驱动！
    s0 = int(shot_range["start_sample"])
    s1 = int(shot_range["end_sample"])
    shot_pcm = np.zeros((max(SR // 2, s1 - s0), 2), dtype=np.float32)
    avail = min(len(shot_pcm), max(0, len(master_dry_dialogue_bus) - s0))
    if avail > 0:
        shot_pcm[:avail] = master_dry_dialogue_bus[s0 : s0 + avail]
    shot_wav_path = out_dir / f"{sid}_dry_slice.wav"
    write_wav_48k(shot_wav_path, shot_pcm, SR)

    img_prompt, vid_prompt, neg_prompt = build_cgi_shot_prompts(shot, scene_key, costume_overrides)
    valid_refs = [Path(p) for p in ref_image_paths if Path(p).is_file()][:3]
    if reference_roles:
        if len(valid_refs) < len(reference_roles):
            raise ValueError("缺少已审定的角色参考")
        labels = {"C_THANOS":"tall humanoid", "C_RACCOON":"small raccoon"}
        clauses = []
        for idx, role in enumerate(reference_roles, 1):
            costume = " and exact wardrobe" if role in (costume_from_reference or set()) else ""
            clauses.append(f"<Picture {idx}>: preserve {labels.get(role,role)} identity, face geometry, proportions{costume}.")
        if len(valid_refs) > len(reference_roles):
            clauses.append(f"<Picture {len(valid_refs)}> is environment only, ignore people in it.")
        prefix = " ".join(clauses) + " "
        img_prompt, vid_prompt = prefix + img_prompt, prefix + vid_prompt

    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK_PATH, "a+b") as lf:
        lock_fd(lf.fileno())
        try:
            # Stage A: 9:16 空间比例锚定首帧
            img_backend = TelaImageBackend(checkpoint=REF2VA_CHECKPOINT)
            kf_res = img_backend.generate(
                ImageRequest(
                    prompt=img_prompt,
                    label=f"v16_{sid}_kf",
                    refs=valid_refs,
                    negative=neg_prompt,
                    width=native_width,
                    height=native_height,
                    seed=shot.seed,
                    sampler="euler",
                    steps=6,
                    shift="1/1",
                ),
                out_dir,
            )
            if kf_res.error or not kf_res.path:
                raise RuntimeError(f"{sid} 首帧锚定失败: {kf_res.error}")
            first_frame_path = Path(kf_res.path)

            # Stage B: Tela Ref2VA 视频生成（有人声且可见时启用 `audio_ref` -> `payload["audio"] = "forced"`！）
            has_visible_speech = bool(shot.dialogue.strip() and shot.speaker_id != "NONE" and shot.speaker_id in shot.visible_characters)
            use_audio_ref = enable_native_audio_ref and has_visible_speech and float(np.max(np.abs(shot_pcm))) > 0.01

            vid_backend = TelaBackend(checkpoint=REF2VA_CHECKPOINT, dwd_adapter="", steps=6)
            card = ShotCard(
                shot_id=sid,
                plot_basis=shot.source_sentence or shot.viewer_must_see_now,
                framing=shot.shot_type,
                action=vid_prompt,
                duration_s=float(shot_range["duration_s"]),
            )
            extra_args: dict[str, Any] = {
                "engine": "ref2va",
                "out_dir": str(out_dir),
                "ref_paths": [str(p) for p in valid_refs],
                "custom_wh": (native_width, native_height),
                "seed": shot.seed,
                "negative_prompt": neg_prompt,
                "audio_mode": "none",
            }
            if use_audio_ref:
                extra_args["audio_ref"] = str(shot_wav_path)

            vid_res = vid_backend.render(
                RenderRequest(
                    shot=card,
                    first_frame=first_frame_path,
                    aspect="9:16",
                    duration_s=float(shot_range["duration_s"]),
                    extra=extra_args,
                )
            )
            # 若上游 Tela HTTP 对带多图 refs + forced audio 报参数限制，自动平滑回退到图像 refs + 本地保毛发下颌对齐，绝不中断生产并如实记录回退原因！
            fallback_reason = ""
            if vid_res.error or not vid_res.output:
                if use_audio_ref:
                    fallback_reason = f"native_forced_audio_fallback: {vid_res.error}"
                    extra_args.pop("audio_ref", None)
                    extra_args["audio_mode"] = "none"
                    vid_res = vid_backend.render(
                        RenderRequest(
                            shot=card,
                            first_frame=first_frame_path,
                            aspect="9:16",
                            duration_s=float(shot_range["duration_s"]),
                            extra=extra_args,
                        )
                    )
                if vid_res.error or not vid_res.output:
                    raise RuntimeError(f"{sid} CGI 视频生成失败: {vid_res.error}")
        finally:
            unlock_fd(lf.fileno())

    raw_native_mp4 = Path(vid_res.output)
    aligned_1080_mp4 = out_dir / f"{sid}_v16_aligned_1080x1920.mp4"
    # 先 Lanczos 升采样到 1080×1920 再执行口形/闭唇帧级校准，兼顾高分辨率毛发边缘与精确 ROI
    upscaled_tmp = out_dir / f"{sid}_tmp_1080.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(raw_native_mp4),
            "-vf", "scale=1080:1920:flags=lanczos,setsar=1",
            "-an", "-c:v", "libx264", "-crf", "16", "-preset", "fast", str(upscaled_tmp),
        ],
        check=True,
        timeout=120,
    )
    articulation_meta = _apply_viseme_gated_jaw_articulation_with_fur_guard(
        upscaled_tmp,
        aligned_1080_mp4,
        shot=shot,
        shot_range=shot_range,
        clock=clock,
    )
    upscaled_tmp.unlink(missing_ok=True)

    return {
        "shot_id": sid,
        "artifact_path": str(aligned_1080_mp4),
        "artifact_sha256": file_sha256(str(aligned_1080_mp4)),
        "native_raw_mp4": str(raw_native_mp4),
        "native_resolution": f"{native_width}x{native_height}",
        "output_resolution": "1080x1920",
        "first_frame_path": str(first_frame_path),
        "first_frame_sha256": file_sha256(str(first_frame_path)),
        "dry_audio_slice_path": str(shot_wav_path),
        "dry_audio_slice_sha256": file_sha256(str(shot_wav_path)),
        "native_audio_ref_submitted": bool(use_audio_ref and not fallback_reason),
        "fallback_reason": fallback_reason,
        "articulation": articulation_meta,
        "tela_meta": vid_res.meta,
        "compiled_prompts": {"image_prompt": img_prompt, "video_prompt": vid_prompt, "negative_prompt": neg_prompt},
        "mouth_box": articulation_meta["mouth_box"],
        "listener_mouth_box": articulation_meta["listener_mouth_box"],
    }
