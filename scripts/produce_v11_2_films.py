#!/usr/bin/env python3
"""StoryVision V11.2 真实影视作品生产与分辨率专项验收脚本。

产出三部完整 15 秒+ 1920x1080（原生 1280x704 → 分风格 AI 超分增强）多镜头成片：
1. 现代都市真人电影《雨夜站台》(urban_live, 3 镜, ~15s, 含环境音与氛围配乐)
2. 二维手绘动画《屋顶提灯》(anime_2d, 3 镜, ~15s, 含夜风与温暖氛围音)
3. 自然风景摄影《晨雾山海》(landscape, 3 镜, ~15s, 严禁人脸修复与过HDR)
并额外验证 2560x1440 (2K 超高清生产档) 真实导出与 ffprobe 核验。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from storyvision.core.workflow.comfy_runner import render_keyframe_via_comfy
from storyvision.plugins.tela_http import TelaHttpClient, file_to_data_uri
from storyvision.visual_quality import (
    VisualQualityConfig,
    acquire_gpu_lock,
    build_frame_comparison_grid,
    enhance_video,
    evaluate_video_quality,
    probe_video,
)

TELA_URL = "http://127.0.0.1:8765"
ARCHIVE = Path("/home/user/.cache/storyvision/v11_experiments_archive/phase1_2_gen")
OUT_ROOT = Path("/home/user/.cache/storyvision/v11_2_films")


def _render_tela_hd(first_frame: Path, prompt: str, seed: int, out_path: Path) -> dict:
    if out_path.exists() and out_path.stat().st_size > 100_000:
        return {"cached": True, "path": str(out_path), "meta": probe_video(out_path).to_dict()}
    client = TelaHttpClient(TELA_URL, timeout_s=900)
    payload = {
        "prompt": prompt,
        "width": 1280,
        "height": 704,
        "frames": 124,
        "seed": seed,
        "audio": "none",
        "cfg": 1.0,
        "sampler": "piflow",
        "steps": 2,
        "options": ["spark=on", "shift=12/3"],
        "first_frame": file_to_data_uri(first_frame),
    }
    t0 = time.monotonic()
    peak_mb = 0
    with acquire_gpu_lock(f"v11-2-tela:{out_path.stem}", timeout_s=300.0, min_free_mib=4800, auto_release_services=True):
        def _prog(_pct: int, _st: str) -> None:
            nonlocal peak_mb
            try:
                h = client.health(timeout_s=2.0)
                if isinstance(h.get("vram_free_mb"), (int, float)) and isinstance(h.get("vram_total_mb"), (int, float)):
                    peak_mb = max(peak_mb, int(h["vram_total_mb"] - h["vram_free_mb"]))
            except Exception:
                pass
        info = client.render_video(payload, out_path, timeout_s=900, on_progress=_prog)
    return {
        "cached": False,
        "path": str(out_path),
        "elapsed_s": round(time.monotonic() - t0, 2),
        "peak_service_vram_mb": peak_mb or None,
        "job_id": info.get("job_id"),
        "meta": probe_video(out_path).to_dict(),
    }


def _assemble_with_ambient_audio(clips: list[Path], out_mp4: Path, *, mood: str = "urban") -> dict:
    """将 3 条 1080p 镜头精确拼接（1920x1080, 24fps）并合成自然立体声环境音与克制配乐铺底。"""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    # 1. 无损/高质量拼接 3 段视频并统一到精确 1920x1080
    fc = (
        "[0:v]scale=1920:1080:flags=lanczos:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,fps=24[v0];"
        "[1:v]scale=1920:1080:flags=lanczos:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,fps=24[v1];"
        "[2:v]scale=1920:1080:flags=lanczos:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,fps=24[v2];"
        "[v0][v1]xfade=transition=fade:duration=0.35:offset=4.80[v01];"
        "[v01][v2]xfade=transition=fade:duration=0.35:offset=9.60,format=yuv420p[vout]"
    )
    # 2. 生成对应氛围的柔和环境音 + 低电平铺底和声（立体声 48kHz）
    if mood == "anime":
        a_expr = "anoisesrc=c=pink:r=48000:a=0.018:d=15.0[n];sine=f=220:r=48000:d=15.0[s1];sine=f=329.6:r=48000:d=15.0[s2];[n]lowpass=f=900[nf];[s1]volume=0.035[v1];[s2]volume=0.025[v2];[nf][v1][v2]amix=inputs=3:normalize=0,afade=t=in:st=0:d=1.2,afade=t=out:st=13.4:d=1.4,pan=stereo|c0=c0|c1=c0[aout]"
    elif mood == "landscape":
        a_expr = "anoisesrc=c=brown:r=48000:a=0.045:d=15.0[n];sine=f=146.8:r=48000:d=15.0[s1];sine=f=220:r=48000:d=15.0[s2];[n]lowpass=f=650[nf];[s1]volume=0.03[v1];[s2]volume=0.02[v2];[nf][v1][v2]amix=inputs=3:normalize=0,afade=t=in:st=0:d=1.5,afade=t=out:st=13.2:d=1.6,pan=stereo|c0=c0|c1=c0[aout]"
    else:
        a_expr = "anoisesrc=c=pink:r=48000:a=0.032:d=15.0[n];sine=f=130.8:r=48000:d=15.0[s1];sine=f=196:r=48000:d=15.0[s2];[n]bandpass=f=700:w=500[nf];[s1]volume=0.03[v1];[s2]volume=0.02[v2];[nf][v1][v2]amix=inputs=3:normalize=0,afade=t=in:st=0:d=1.0,afade=t=out:st=13.5:d=1.3,pan=stereo|c0=c0|c1=c0[aout]"

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(clips[0]), "-i", str(clips[1]), "-i", str(clips[2]),
        "-filter_complex", fc + ";" + a_expr,
        "-map", "[vout]", "-map", "[aout]",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-profile:v", "high",
        "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
        str(out_mp4),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=300)
    if p.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"成片合成失败: {p.stderr[-800:]}")
    return probe_video(out_mp4).to_dict()


def main() -> int:
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    report: dict = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "films": {}}

    # ---------- 作品 1：现代都市真人电影《雨夜站台》(15s, 1920x1080) ----------
    print("\n================ FILM 1: URBAN LIVE (15s 1080p) ================")
    d1 = OUT_ROOT / "film1_urban_live"
    d1.mkdir(parents=True, exist_ok=True)
    s1_native = ARCHIVE / "A_urban_live" / "A_native_1280x704.mp4"
    s1_ref = ARCHIVE / "A_urban_live" / "A_keyframe_1280x704.png"

    kf1_2 = d1 / "shot02_kf.png"
    if not kf1_2.exists():
        render_keyframe_via_comfy(
            "35mm cinema close-up shot, rainy late-night East Asian tram stop, the young East Asian woman in a matte navy rain jacket and scarf looking down at the folded paper note in her hands, natural unretouched skin with fine pores, cool glass rain drops and warm city bokeh behind, ARRI Alexa 50mm lens",
            kf1_2, seed=20261231, width=1280, height=704, quality="hd", style="urban_live", reference_image=s1_ref, denoise=0.76,
        )
    s1_2_native = d1 / "shot02_native_1280x704.mp4"
    _render_tela_hd(kf1_2, "She gently unfolds the paper with both hands, glances down reading quietly, then looks up toward the rainy street. Subtle natural breath and blinking, steady eye-level close-up, no cut.", 20261231, s1_2_native)

    kf1_3 = d1 / "shot03_kf.png"
    if not kf1_3.exists():
        render_keyframe_via_comfy(
            "35mm cinema wide shot, empty rainy late-night East Asian city street and glass tram shelter, wet asphalt reflecting warm amber streetlights and receding red tail lights in misty rain, atmospheric urban melancholy, ARRI Alexa 35mm lens, realistic rain streaks",
            kf1_3, seed=20261232, width=1280, height=704, quality="hd", style="urban_live",
        )
    s1_3_native = d1 / "shot03_native_1280x704.mp4"
    _render_tela_hd(kf1_3, "Locked tripod wide shot of the rainy night street. Rain falls steadily onto wet asphalt, distant headlights glide slowly through the mist, reflections shimmer on the puddles. Quiet cinematic ending, no cut.", 20261232, s1_3_native)

    c1_paths = []
    for idx, nat in enumerate([s1_native, s1_2_native, s1_3_native], 1):
        enh = d1 / f"shot0{idx}_1080p.mp4"
        enhance_video(nat, enh, VisualQualityConfig(style="urban_live", resolution="1080p", model_override="realesr-general-x4v3", denoise_weight_override=0.72, preset="medium", resume=True))
        c1_paths.append(enh)
    film1 = d1 / "urban_live_film_1080p.mp4"
    m1 = _assemble_with_ambient_audio(c1_paths, film1, mood="urban")
    build_frame_comparison_grid([("Shot1", c1_paths[0]), ("Shot2", c1_paths[1]), ("Shot3", c1_paths[2])], d1 / "film1_shots_grid.jpg", timestamps_s=[0.5, 2.5, 4.5])
    report["films"]["urban_live"] = {"path": str(film1), "ffprobe": m1, "quality": evaluate_video_quality(film1).to_dict()}
    print(f"  [OK] Film 1: {film1} -> {m1['width']}x{m1['height']}, {m1['duration_s']}s, {m1['video_bitrate']//1000}kbps, audio={m1['audio_codec']}")

    # ---------- 作品 2：二维手绘动画《屋顶提灯》(15s, 1920x1080) ----------
    print("\n================ FILM 2: ANIME 2D (15s 1080p) ================")
    d2 = OUT_ROOT / "film2_anime_2d"
    d2.mkdir(parents=True, exist_ok=True)
    kf2_1 = ARCHIVE / "B_anime_2d" / "B_ref_conditioned_1280x704.png"
    s2_1_native = d2 / "shot01_native_1280x704.mp4"
    _render_tela_hd(kf2_1, "Hand-drawn 2D anime medium shot. The young courier in a cap and yellow scarf looks gently at the glowing warm paper lantern beside him; night breeze softly ripples the scarf and foreground leaves. Crisp 2D ink lines, no cut.", 20261241, s2_1_native)

    s2_2_native = ARCHIVE / "B_anime_2d" / "B_native_1280x704.mp4"

    kf2_3 = d2 / "shot03_kf.png"
    if not kf2_3.exists():
        render_keyframe_via_comfy(
            "masterpiece traditional hand-drawn 2D animated feature film still, Satoshi Kon and Ghibli inspired cel animation on textured watercolor paper, wide scenic view of quiet tiled rooftops and distant town glowing with warm amber windows under a deep indigo starry twilight sky, gentle drifting clouds, crisp ink lines, flat cel colors, no 3D",
            kf2_3, seed=20261243, width=1280, height=704, quality="hd", style="anime_2d",
        )
    s2_3_native = d2 / "shot03_native_1280x704.mp4"
    _render_tela_hd(kf2_3, "Slow calm pan across the hand-drawn twilight rooftops and glowing warm windows under starry indigo sky; gentle breeze moves tree branches. Solid 2D painted animation style, no cut.", 20261243, s2_3_native)

    c2_paths = []
    for idx, nat in enumerate([s2_1_native, s2_2_native, s2_3_native], 1):
        enh = d2 / f"shot0{idx}_1080p.mp4"
        enhance_video(nat, enh, VisualQualityConfig(style="anime_2d", resolution="1080p", preset="medium", resume=True))
        c2_paths.append(enh)
    film2 = d2 / "anime_2d_film_1080p.mp4"
    m2 = _assemble_with_ambient_audio(c2_paths, film2, mood="anime")
    build_frame_comparison_grid([("Shot1", c2_paths[0]), ("Shot2", c2_paths[1]), ("Shot3", c2_paths[2])], d2 / "film2_shots_grid.jpg", timestamps_s=[0.5, 2.5, 4.5])
    report["films"]["anime_2d"] = {"path": str(film2), "ffprobe": m2, "quality": evaluate_video_quality(film2).to_dict()}
    print(f"  [OK] Film 2: {film2} -> {m2['width']}x{m2['height']}, {m2['duration_s']}s, {m2['video_bitrate']//1000}kbps, audio={m2['audio_codec']}")

    # ---------- 作品 3：自然风景摄影电影《晨雾山海》(15s, 1920x1080 + 2K 验证) ----------
    print("\n================ FILM 3: LANDSCAPE CINEMA (15s 1080p + 2K Check) ================")
    d3 = OUT_ROOT / "film3_landscape"
    d3.mkdir(parents=True, exist_ok=True)
    land_shots = [
        (
            "shot01", 20261251,
            "National Geographic 65mm cinema landscape photography, misty alpine mountain ridges at soft dawn light, layered valleys with drifting low clouds and atmospheric aerial perspective, natural muted cool blue and warm gold sunlight, realistic rock and pine texture, shot on Hasselblad natural color, no HDR, no people",
            "Slow smooth aerial glide over misty alpine mountain peaks at dawn. Soft valley clouds drift gently between forested ridges in golden morning light. Natural documentary cinematography, steady horizon, no cut.",
        ),
        (
            "shot02", 20261252,
            "65mm cinema nature photography, quiet mossy cedar forest stream in morning mist, clear cold mountain water flowing over smooth dark wet stones, soft diffused sunlight filtering through ferns and pine canopy, natural earthy green tones, authentic lens depth, no HDR, no people",
            "Locked tripod cinema shot of the forest stream. Clear water flows continuously over dark wet stones while soft morning mist drifts through the sunlit pine trees. Natural wind moves fern leaves gently, no cut.",
        ),
        (
            "shot03", 20261253,
            "65mm cinema coastal photography, rugged dark basalt sea cliffs and calm ocean waves at golden hour sunset, natural water surface reflections and sea spray mist, restrained authentic color grading, atmospheric depth, realistic horizon clouds, no HDR, no people",
            "Slow steady push-in toward the rugged basalt coastline at sunset. Ocean waves roll gently against dark rocks sending soft sea spray into the warm low sunlight. Calm natural cinematography, no cut.",
        ),
    ]
    c3_paths = []
    s3_first_native = None
    for idx, (sid, seed, kf_p, mot_p) in enumerate(land_shots, 1):
        kf = d3 / f"{sid}_kf.png"
        if not kf.exists():
            render_keyframe_via_comfy(kf_p, kf, seed=seed, width=1280, height=704, quality="hd", style="landscape")
        nat = d3 / f"{sid}_native_1280x704.mp4"
        _render_tela_hd(kf, mot_p, seed, nat)
        if idx == 1:
            s3_first_native = nat
        enh = d3 / f"{sid}_1080p.mp4"
        enhance_video(nat, enh, VisualQualityConfig(style="landscape", resolution="1080p", model_override="realesr-general-x4v3", denoise_weight_override=0.75, preset="medium", resume=True))
        c3_paths.append(enh)

    film3 = d3 / "landscape_film_1080p.mp4"
    m3 = _assemble_with_ambient_audio(c3_paths, film3, mood="landscape")
    build_frame_comparison_grid([("Shot1", c3_paths[0]), ("Shot2", c3_paths[1]), ("Shot3", c3_paths[2])], d3 / "film3_shots_grid.jpg", timestamps_s=[0.5, 2.5, 4.5])
    report["films"]["landscape"] = {"path": str(film3), "ffprobe": m3, "quality": evaluate_video_quality(film3).to_dict()}
    print(f"  [OK] Film 3: {film3} -> {m3['width']}x{m3['height']}, {m3['duration_s']}s, {m3['video_bitrate']//1000}kbps, audio={m3['audio_codec']}")

    # 额外真实测试 2560x1440 (2K 超高清生产档)
    assert s3_first_native is not None
    out_2k = d3 / "shot01_2k_1440p.mp4"
    res_2k = enhance_video(
        s3_first_native,
        out_2k,
        VisualQualityConfig(style="landscape", resolution="1440p", model_override="realesr-general-x4v3", denoise_weight_override=0.75, preset="medium", resume=True),
    )
    report["uhd_2k_check"] = {"enhance": res_2k.to_dict(), "ffprobe": probe_video(out_2k).to_dict()}
    print(f"  [OK] 2K UHD Check: {out_2k} -> {res_2k.out_width}x{res_2k.out_height}, {res_2k.elapsed_s}s, peak_vram={res_2k.peak_vram_mb}MB")

    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    rep_path = Path("/home/user/projects/pyproject/auto_vedio/docs/experiments/v11_2_films_report.json")
    rep_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[ALL DONE] 报告已写入: {rep_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
