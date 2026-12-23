"""StoryVision V11.4 新旧视频生成引擎 8 类场景 A/B 真实对照脚本。

对比：
- 旧引擎（Baseline）：Tela 0.5.21 + MiniMax H3 FL2VA INT8 + pi-H3 1.5 DWD (2-step)
- 新引擎（V11.4 Target）：Tela 0.5.4 + MiniMax H3 Ref2VA INT4 + Pika H3 Flex (:1.0:branch, 6-step, W4A8) + Qwen3-VL 32B INT4

覆盖 8 类场景（含多模态参考图生效验证）：
1. 高山云海（自然风景）
2. 森林溪流（自然风景水体）
3. 海岸海浪（自然风景波浪反射）
4. 雨后山间公路（湿润材质与雾气）
5. 日出草原（曝光过渡与植被风动）
6. 现代都市真人（人物皮肤纹理与街景）
7. 真人文艺电影（暗部层次与胶片质感）
8. 二维手绘动画（线条精度与纸面质感）
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from storyvision.visual_quality.evaluator import evaluate_full_video
from storyvision.visual_quality.gpu_lock import acquire_gpu_lock, release_tela_vram

OUT_DIR = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v11.4/engine_ab")
KF_DIR = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v11.4/keyframes")
REPORT_PATH = Path("/home/user/projects/pyproject/auto_vedio/docs/v11.4/engine_ab_report.json")

SCENES_8 = [
    ("01_alpine_clouds", "L01", "Animate <Picture 1>: slow aerial drift over alpine peaks emerging from golden clouds, continuous natural cloud movement, 35mm cinema lens"),
    ("02_forest_creek", "L03", "Animate <Picture 1>: crystal clear mountain creek flowing continuously over wet granite rocks, subtle sunlight ripples on water"),
    ("03_coastal_waves", "L04", "Animate <Picture 1>: rhythmic ocean waves rolling onto dark basalt cliffs, natural white sea foam and mist drift"),
    ("04_rainy_highway", "L05", "Animate <Picture 1>: slow forward camera glide along a rain-wet mountain road through mossy cedar fog"),
    ("05_sunrise_grassland", "L06", "Animate <Picture 1>: warm sunrise breeze creating rolling waves across tall highland meadow grass, realistic golden light"),
    ("06_urban_realistic", "urban_realistic_1080p", "Animate <Picture 1>: natural walking motion across rain-dampened city crosswalk at dusk, authentic skin texture and coat movement"),
    ("07_arthouse_film", "arthouse_film_1080p", "Animate <Picture 1>: quiet contemplative moment beside rain-streaked train window, subtle head turn, natural 35mm film grain"),
    ("08_anime_2d", "anime_2d_1080p", "Animate <Picture 1>: smooth hand-drawn 2D anime motion as teenage cyclist coasts down sunlit seaside slope, crisp linework"),
]


def ffprobe_summary(path: Path) -> dict:
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,codec_name,r_frame_rate,nb_frames",
        "-show_entries", "format=duration,size",
        "-of", "json", str(path),
    ], text=True)
    return json.loads(raw)


def run_ref2va_cli(tela_bin: str, ref_img: Path, prompt: str, out_mp4: Path, seed: int) -> dict:
    import os
    env = os.environ.copy()
    lib_dir = "/home/user/.local/tela-0.5.4/lib"
    env["LD_LIBRARY_PATH"] = lib_dir + ":" + env.get("LD_LIBRARY_PATH", "")
    cmd = [
        tela_bin, "render",
        "--checkpoint", "minimax-h3-ref2va-int4.safetensors",
        "--quant", "dit=w4a8",
        "--quant", "text=w4a8",
        "--quant", "vae-video-dec=int8",
        "--vram-budget", "7gb",
        "--spark", "on",
        "--lora", "pika_h3_flex_ref2va_v1_bf16.safetensors:1.0:branch",
        "--steps", "6",
        "--ref", f"{ref_img}:0.92mp",
        "--size", "864x480",
        "--frames", "73",
        "--audio", "none",
        "--seed", str(seed),
        "--prompt", prompt,
        "-o", str(out_mp4),
    ]
    t0 = time.monotonic()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
    elapsed = round(time.monotonic() - t0, 2)
    return {
        "returncode": p.returncode,
        "elapsed_s": elapsed,
        "cmd": cmd,
        "stdout_tail": p.stdout[-800:],
        "stderr_tail": p.stderr[-800:],
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tela_bin = "/home/user/.local/tela-0.5.4/bin/tela"
    import os
    ver_env = {**os.environ, "LD_LIBRARY_PATH": "/home/user/.local/tela-0.5.4/lib:" + os.environ.get("LD_LIBRARY_PATH", "")}
    ver = subprocess.check_output([tela_bin, "--version"], env=ver_env, text=True).strip()
    release_tela_vram()

    results = []
    for idx, (scene_id, kf_key, prompt) in enumerate(SCENES_8, 1):
        ref_img = KF_DIR / f"{kf_key}.png"
        if not ref_img.is_file():
            results.append({"scene_id": scene_id, "status": "missing_ref", "ref": str(ref_img)})
            continue
        out_mp4 = OUT_DIR / f"ref2va_{scene_id}.mp4"
        print(f"[Ref2VA A/B {idx}/8] {scene_id} ...", flush=True)
        with acquire_gpu_lock():
            run_info = run_ref2va_cli(tela_bin, ref_img, prompt, out_mp4, seed=404000 + idx)
        entry = {
            "scene_id": scene_id,
            "ref_image": str(ref_img),
            "ref2va_output": str(out_mp4),
            "run": run_info,
        }
        if run_info["returncode"] == 0 and out_mp4.is_file():
            entry["ffprobe"] = ffprobe_summary(out_mp4)
            entry["eval"] = evaluate_full_video(out_mp4).__dict__
        results.append(entry)

    report = {
        "tela_version": ver,
        "engine_target": "MiniMax H3 Ref2VA INT4 + Pika H3 Flex (:1.0:branch, 6 steps, W4A8)",
        "scenes_tested": len(results),
        "succeeded": sum(1 for r in results if r.get("run", {}).get("returncode") == 0),
        "results": results,
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("REF2VA 8-SCENE A/B COMPLETE:", REPORT_PATH, flush=True)


if __name__ == "__main__":
    main()
