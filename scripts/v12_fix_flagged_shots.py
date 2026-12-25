"""StoryVision V12.0 — 视觉复核问题镜头局部重生成与重新合成脚本。

根据人工/视觉复核联系表定位的问题镜头：
- v12_urban_drama: S10, S11, S14（修正欧美面孔漂移 -> 绑定东亚主角参考图 <Picture 1>/<Picture 2>）
- v12_handdrawn_anime: S04, S06（修正车辆空镜过多 -> 增加夏日少年与蓝色纸风车正面手绘镜头）
- v12_arthouse_film: S24, S28（修正黑白画面突变与老爷车跳戏 -> 锁定彩色 35mm 暖暗调车厢参考）

完成后重新合成对应 1920x1080 BT.709 成片并更新 production_acceptance.json。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from storyvision.core.backends.base import RenderRequest
from storyvision.core.workflow.comfy_runner import release_comfy_vram, render_keyframe_via_comfy
from storyvision.plugins.video_tela import TelaBackend
from storyvision.visual_quality.auto_review import review_generated_video
from storyvision.visual_quality.gpu_lock import acquire_gpu_lock, release_tela_vram

from run_v12_production_pipeline import assemble_exact_resolution_bt709, ffprobe_stream

OUT_ROOT = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v12.0/production")
REPORT_PATH = Path("/home/user/projects/pyproject/auto_vedio/docs/v12.0/production_acceptance.json")

FIXES = [
    (
        "v12_urban_drama",
        "S10",
        "realistic",
        "35mm cinema medium shot of the East Asian man from <Picture 1> and East Asian woman architect standing together under a convenience store awning in rain at night, holding warm paper coffee cups, natural skin texture, authentic subtle smile, neon wet pavement reflections",
        ["v12_urban_drama/keyframes/S05.png"],
        81010,
    ),
    (
        "v12_urban_drama",
        "S11",
        "realistic",
        "35mm cinema over-the-shoulder two-shot of the East Asian man from <Picture 1> talking quietly with the East Asian woman architect in dark trench coat under warm convenience store light at night, rain falling outside glass window, natural eye contact",
        ["v12_urban_drama/keyframes/S05.png"],
        81011,
    ),
    (
        "v12_urban_drama",
        "S14",
        "realistic",
        "35mm cinema medium close-up of the East Asian man from <Picture 1> handing a folded black umbrella to the East Asian woman in rainy city night, warm streetlamp reflections, authentic restrained expression, natural film grain",
        ["v12_urban_drama/keyframes/S05.png"],
        81014,
    ),
    (
        "v12_handdrawn_anime",
        "S04",
        "anime_2d",
        "Hand-drawn 2D theatrical Japanese anime medium tracking shot of a young East Asian boy in white summer shirt running joyfully along a coastal seawall holding a spinning blue paper pinwheel, expressive ink linework, watercolor clouds and sparkling sea",
        [],
        82004,
    ),
    (
        "v12_handdrawn_anime",
        "S06",
        "anime_2d",
        "Hand-drawn 2D theatrical anime poetic close-up of the young boy from <Picture 1> looking up with wide hopeful eyes as his blue paper pinwheel lifts into the summer ocean breeze and transforms into a white seagull over a coastal lighthouse, crisp pencil lineart",
        ["v12_handdrawn_anime/keyframes/S04.png"],
        82006,
    ),
    (
        "v12_arthouse_film",
        "S24",
        "arthouse",
        "Full-color 35mm film medium shot inside a quiet winter green train carriage matching the warm dim color tone of <Picture 1>, middle-aged East Asian watchmaker gently wiping an antique brass pocket watch beside a frosted window, snowy plain gliding outside, rich shadows",
        ["v12_arthouse_film/keyframes/S07.png"],
        83024,
    ),
    (
        "v12_arthouse_film",
        "S28",
        "arthouse",
        "Full-color 35mm film close-up matching the muted warm color palette of <Picture 1>, East Asian traveler looking out the frost-rimmed train window at twilight blue snowfields, subtle tearful stillness, natural film grain, strictly full color not black and white",
        ["v12_arthouse_film/keyframes/S07.png"],
        83028,
    ),
]


def main() -> None:
    backend = TelaBackend(checkpoint="minimax-h3-ref2va-int4.safetensors", steps=6)
    touched_films: set[str] = set()

    # 1. 先批量重新生成问题镜头的新高清首帧
    release_tela_vram()
    for film_id, sid, style_tag, prompt, _extra_refs, seed in FIXES:
        kf = OUT_ROOT / film_id / "keyframes" / f"{sid}.png"
        print(f"[FIX KF] {film_id}/{sid} ...", flush=True)
        render_keyframe_via_comfy(prompt, kf, seed=seed, width=1280, height=704, quality="hd", style=style_tag)
    release_comfy_vram()

    # 2. 用 Ref2VA + 角色/场景参考图重新渲染这 7 个问题镜头，替换旧片段
    for film_id, sid, _style_tag, prompt, extra_refs, seed in FIXES:
        clip_dir = OUT_ROOT / film_id / "clips"
        kf = OUT_ROOT / film_id / "keyframes" / f"{sid}.png"
        # 移除旧问题镜头 mp4，保留备份后缀 .replaced
        for old in clip_dir.glob(f"{sid}_*.mp4"):
            old.rename(old.with_suffix(".mp4.replaced"))
        ref_paths = [str(OUT_ROOT / r) for r in extra_refs if (OUT_ROOT / r).is_file()]
        if str(kf) not in ref_paths:
            ref_paths.append(str(kf))
        print(f"[FIX REF2VA] {film_id}/{sid} refs={len(ref_paths)} ...", flush=True)
        req = RenderRequest(
            shot=SimpleNamespace(shot_id=sid, action=prompt, duration_s=3.0),
            size="480p", aspect="16:9", first_frame=kf,
            extra={
                "engine": "ref2va",
                "custom_wh": (864, 480),
                "steps": 6,
                "seed": seed,
                "out_dir": str(clip_dir),
                "audio_mode": "none",
                "ref_paths": ref_paths,
            },
        )
        with acquire_gpu_lock():
            res = backend.render(req)
        if res.error or not res.output:
            raise RuntimeError(f"修复重生成 {film_id}/{sid} 失败: {res.error}")
        touched_films.add(film_id)

    # 3. 重新合成受影响的三部 1080p 成片并更新验收 JSON
    summary = json.loads(REPORT_PATH.read_text("utf-8"))
    min_durs = {"v12_urban_drama": 60.0, "v12_handdrawn_anime": 45.0, "v12_arthouse_film": 90.0}
    for film_id in sorted(touched_films):
        clip_dir = OUT_ROOT / film_id / "clips"
        clips = sorted(clip_dir.glob("S*_*.mp4"))
        master = OUT_ROOT / f"{film_id}_1080p.mp4"
        assemble_exact_resolution_bt709(clips, master, 1920, 1080, crf=16)
        rev = review_generated_video(master, min_duration_s=min_durs[film_id], expected_wh=(1920, 1080))
        summary["films"][film_id]["ffprobe"] = ffprobe_stream(master)
        summary["films"][film_id]["review"] = rev.to_dict()
        summary["films"][film_id]["visual_review_fixed_shots"] = [sid for f, sid, *_ in FIXES if f == film_id]
        print(f"[REASSEMBLED] {film_id}: passed={rev.passed} dur={rev.duration_s}s", flush=True)

    REPORT_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("ALL 7 FLAGGED SHOTS FIXED & REASSEMBLED!", flush=True)


if __name__ == "__main__":
    main()
