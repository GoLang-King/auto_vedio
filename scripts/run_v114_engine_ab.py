"""StoryVision V11.4 新旧视频生成引擎 8 类场景真实 A/B 对照脚本。

对比：
- 旧引擎（Baseline）：MiniMax H3 FL2VA INT8 + pi-H3 1.5 DWD (2-step, 已有原生 1280x704 样本)
- 新引擎（V11.4 Target）：MiniMax H3 Ref2VA INT4 + Pika H3 Flex (:1.0:branch, 6-step, W4A8) + Qwen3-VL 32B INT4
  （运行于 Tela 0.5.21 nvme_stream 低主机内存模式：H3_HOST_RAM_MB=3072 --vram-budget 7gb --preload-codecs off，
   彻底解决 Tela 0.5.4 在 23 GiB 主机内存下的 Exit 137 OOM 问题）

覆盖 8 类场景（含多模态参考图 <Picture 1> 真实生效验证）：
1. 高山云海
2. 森林溪流
3. 海岸海浪
4. 雨后山间公路
5. 日出草原
6. 现代都市真人
7. 真人文艺电影
8. 二维手绘动画
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from storyvision.visual_quality.evaluator import evaluate_full_video
from storyvision.visual_quality.gpu_lock import acquire_gpu_lock

OUT_DIR = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v11.4/engine_ab")
KF_DIR = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v11.4/keyframes")
RAW_BASE_DIR = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v11.4/raw_clips")
REPORT_PATH = Path("/home/user/projects/pyproject/auto_vedio/docs/v11.4/engine_ab_report.json")

SCENES_8 = [
    ("01_alpine_clouds", "L01", "landscape60s/L01_*.mp4", "Animate <Picture 1>: slow aerial drift over alpine peaks emerging from golden clouds, continuous natural cloud movement, 35mm cinema lens"),
    ("02_forest_creek", "L03", "landscape60s/L03_*.mp4", "Animate <Picture 1>: crystal clear mountain creek flowing continuously over wet granite rocks, subtle sunlight ripples on water"),
    ("03_coastal_waves", "L04", "landscape60s/L04_*.mp4", "Animate <Picture 1>: rhythmic ocean waves rolling onto dark basalt cliffs, natural white sea foam and mist drift"),
    ("04_rainy_highway", "L05", "landscape60s/L05_*.mp4", "Animate <Picture 1>: slow forward camera glide along a rain-wet mountain road through mossy cedar fog"),
    ("05_sunrise_grassland", "L06", "landscape60s/L06_*.mp4", "Animate <Picture 1>: warm sunrise breeze creating rolling waves across tall highland meadow grass, realistic golden light"),
    ("06_urban_realistic", "urban_realistic_1080p", "styles/urban_realistic_1080p_*.mp4", "Animate <Picture 1>: natural walking motion across rain-dampened city crosswalk at dusk, authentic skin texture and coat movement"),
    ("07_arthouse_film", "arthouse_film_1080p", "styles/arthouse_film_1080p_*.mp4", "Animate <Picture 1>: quiet contemplative moment beside rain-streaked train window, subtle head turn, natural 35mm film grain"),
    ("08_anime_2d", "anime_2d_1080p", "styles/anime_2d_1080p_*.mp4", "Animate <Picture 1>: smooth hand-drawn 2D anime motion as teenage cyclist coasts down sunlit seaside slope, crisp linework"),
]

_PEAK_VRAM_RE = re.compile(r"peak_vram=([\d.]+)GiB")
_MAX_RSS_RE = re.compile(r"Maximum resident set size \(kbytes\):\s*(\d+)")


def ffprobe_summary(path: Path) -> dict:
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,codec_name,r_frame_rate,nb_frames",
        "-show_entries", "format=duration,size",
        "-of", "json", str(path),
    ], text=True)
    return json.loads(raw)


def run_ref2va_cli(tela_bin: str, ref_img: Path, prompt: str, out_mp4: Path, seed: int) -> dict:
    env = os.environ.copy()
    env["H3_HOST_RAM_MB"] = "3072"
    env["LD_LIBRARY_PATH"] = "/home/user/.local/lib/tela/lib:" + env.get("LD_LIBRARY_PATH", "")
    cmd = [
        "/usr/bin/time", "-v",
        tela_bin, "render",
        "--models", "/home/user/.tela/models",
        "--checkpoint", "minimax-h3-ref2va-int4.safetensors",
        "--quant", "dit=w4a8",
        "--quant", "text=w4a8",
        "--quant", "vae-video-dec=int8",
        "--vram-budget", "7gb",
        "--preload-codecs", "off",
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
    combined = p.stdout + "\n" + p.stderr
    vram_m = _PEAK_VRAM_RE.search(combined)
    rss_m = _MAX_RSS_RE.search(combined)
    return {
        "returncode": p.returncode,
        "elapsed_s": elapsed,
        "peak_vram_gib": float(vram_m.group(1)) if vram_m else None,
        "peak_cpu_rss_mb": round(int(rss_m.group(1)) / 1024.0, 1) if rss_m else None,
        "lora_verified": "pika_h3_flex_ref2va_v1_bf16" in combined and "lora_branch attached" in combined,
        "text_encoder_verified": "qwen3vl_32b_minimax_h3_int4.safetensors" in combined,
        "ref_condition_verified": "sheet_ms=" in combined,
        "cmd": cmd[2:],
        "log_tail": combined[-1200:],
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tela_bin = "/home/user/.local/bin/tela"
    ver_env = {**os.environ, "LD_LIBRARY_PATH": "/home/user/.local/lib/tela/lib:" + os.environ.get("LD_LIBRARY_PATH", "")}
    ver = subprocess.check_output([tela_bin, "--version"], env=ver_env, text=True).strip()

    results = []
    for idx, (scene_id, kf_key, base_glob, prompt) in enumerate(SCENES_8, 1):
        ref_img = KF_DIR / f"{kf_key}.png"
        base_hits = sorted(RAW_BASE_DIR.glob(base_glob))
        base_mp4 = base_hits[-1] if base_hits else None
        out_mp4 = OUT_DIR / f"ref2va_{scene_id}.mp4"
        if out_mp4.is_file() and out_mp4.stat().st_size > 100_000:
            print(f"[Ref2VA A/B {idx}/8] {scene_id} cached.", flush=True)
            run_info = {"returncode": 0, "cached": True}
        else:
            print(f"[Ref2VA A/B {idx}/8] {scene_id} rendering...", flush=True)
            with acquire_gpu_lock():
                run_info = run_ref2va_cli(tela_bin, ref_img, prompt, out_mp4, seed=404000 + idx)

        entry = {
            "scene_id": scene_id,
            "seed": 404000 + idx,
            "prompt": prompt,
            "ref_image": str(ref_img),
            "baseline_fl2va_video": str(base_mp4) if base_mp4 else None,
            "ref2va_video": str(out_mp4),
            "ref2va_run": run_info,
        }
        if out_mp4.is_file() and out_mp4.stat().st_size > 50_000:
            entry["ref2va_ffprobe"] = ffprobe_summary(out_mp4)
            entry["ref2va_eval"] = evaluate_full_video(out_mp4).__dict__
        if base_mp4 and base_mp4.is_file():
            entry["baseline_ffprobe"] = ffprobe_summary(base_mp4)
            entry["baseline_eval"] = evaluate_full_video(base_mp4).__dict__
        results.append(entry)
        # 每完成一个场景立即落盘检查点
        REPORT_PATH.write_text(json.dumps({
            "tela_version": ver,
            "engine_target": "MiniMax H3 Ref2VA INT4 + Pika H3 Flex (:1.0:branch, 6 steps, W4A8) + Qwen3-VL 32B INT4",
            "baseline_engine": "MiniMax H3 FL2VA INT8 + pi-H3 1.5 DWD (2 steps)",
            "scenes_completed": len(results),
            "succeeded": sum(1 for r in results if r.get("ref2va_run", {}).get("returncode") == 0),
            "results": results,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("REF2VA 8-SCENE A/B COMPLETE:", REPORT_PATH, flush=True)


if __name__ == "__main__":
    main()
