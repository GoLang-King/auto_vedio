#!/usr/bin/env python3
"""StoryVision V11.3 真实 GPU 生产与 A/B 实证总控脚本。

真实产出：
1. 五类自然风景专项测试视频（>=5s/类, 原生 1280x704）：
   alpine_cloud_sea / forest_stream / coastal_waves / rainy_mountain_road / golden_grassland
2. 完整 15.5s (372 帧, 24fps, BT.709) 自然风景 1080p 成片 + 2160p (3840x2160 4K 增强档) 成片
   - 包含真实中断与断点续渲染恢复验证（stop_after_shots=1 -> resume）
   - 全系统 GPU 峰值显存、进程峰值显存、CPU 内存峰值、磁盘占用、0 解码错误/0 黑帧检查
3. 三组跨镜头一致性真实 A/B 测试（基线 vs Visual Asset Registry + SDXL ControlNet/参考条件）：
   - 真人身份一致性（3 镜）
   - 场景空间一致性（3 机位）
   - 自然环境一致性（3 关联镜头）
   输出完整 A/B 视频、关键帧拼图与定量特征相似度中位数提升。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path

from storyvision.core.director.asset_registry import VisualAssetRegistry
from storyvision.core.director.landscape_prompt import (
    FIVE_LANDSCAPE_PRESETS,
    compile_landscape_prompts,
)
from storyvision.core.workflow.comfy_runner import probe_comfy_server, render_keyframe_via_comfy
from storyvision.plugins.tela_http import TelaHttpClient, file_to_data_uri
from storyvision.visual_quality import acquire_gpu_lock, build_frame_comparison_grid, probe_video
from storyvision.visual_quality.evaluator import (
    compute_cross_shot_consistency,
    evaluate_full_video,
)
from storyvision.visual_quality.pipeline_4k import Shot4KSpec, run_resumable_production_pipeline

TELA_URL = "http://127.0.0.1:8765"
ROOT = Path("/home/user/projects/pyproject/auto_vedio")
ART = ROOT / "artifacts" / "v11.3"
VID_DIR = ART / "videos"
CMP_DIR = ART / "comparisons"
KF_DIR = ART / "keyframes"
MAN_DIR = ART / "manifests"
PREV_LAND = Path("/home/user/.cache/storyvision/v11_2_films/film3_landscape")
PREV_URBAN = Path("/home/user/.cache/storyvision/v11_2_films/film1_urban_live")
ARCHIVE_A = Path("/home/user/.cache/storyvision/v11_experiments_archive/phase1_2_gen/A_urban_live")


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 512), b""):
            h.update(chunk)
    return h.hexdigest()


def _render_tela_1280(first_frame: Path, prompt: str, seed: int, out_path: Path, *, frames: int = 124) -> Path:
    if out_path.is_file() and out_path.stat().st_size > 100_000:
        return out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    client = TelaHttpClient(TELA_URL, timeout_s=900)
    payload = {
        "prompt": prompt,
        "width": 1280,
        "height": 704,
        "frames": frames,
        "seed": seed,
        "audio": "none",
        "cfg": 1.0,
        "sampler": "piflow",
        "steps": 2,
        "options": ["spark=on", "shift=12/3"],
        "first_frame": file_to_data_uri(first_frame),
    }
    with acquire_gpu_lock(f"v11-3-tela:{out_path.stem}", timeout_s=300.0, min_free_mib=4800, auto_release_services=True):
        client.render_video(payload, out_path, timeout_s=900)
    return out_path


def _concat_clips_simple(clips: list[Path], out_mp4: Path) -> Path:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    n = len(clips)
    vf = ";".join(f"[{i}:v]scale=1280:704:flags=lanczos,setsar=1,fps=24[v{i}]" for i in range(n))
    vin = "".join(f"[v{i}]" for i in range(n))
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for c in clips:
        cmd += ["-i", str(c)]
    cmd += [
        "-filter_complex", f"{vf};{vin}concat=n={n}:v=1:a=0,format=yuv420p[vout]",
        "-map", "[vout]",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-movflags", "+faststart",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=300)
    return out_mp4


def run_five_landscape_scenes() -> dict:
    print("\n================ [PART 1] FIVE LANDSCAPE SCENES (1280x704 >=5s) ================")
    out = {}
    reusable = {
        "alpine_cloud_sea": (PREV_LAND / "shot01_kf.png", PREV_LAND / "shot01_native_1280x704.mp4"),
        "forest_stream": (PREV_LAND / "shot02_kf.png", PREV_LAND / "shot02_native_1280x704.mp4"),
        "coastal_waves": (PREV_LAND / "shot03_kf.png", PREV_LAND / "shot03_native_1280x704.mp4"),
    }
    seeds = {
        "alpine_cloud_sea": 20261301,
        "forest_stream": 20261302,
        "coastal_waves": 20261303,
        "rainy_mountain_road": 20261304,
        "golden_grassland": 20261305,
    }
    for key, spec in FIVE_LANDSCAPE_PRESETS.items():
        compiled = compile_landscape_prompts(spec)
        kf_path = KF_DIR / f"landscape_{key}_kf.png"
        vid_path = VID_DIR / f"landscape_scene_{key}_1280x704.mp4"
        if key in reusable and reusable[key][1].is_file():
            import shutil
            kf_path.parent.mkdir(parents=True, exist_ok=True)
            vid_path.parent.mkdir(parents=True, exist_ok=True)
            if not kf_path.is_file() and reusable[key][0].is_file():
                shutil.copy2(reusable[key][0], kf_path)
            if not vid_path.is_file():
                shutil.copy2(reusable[key][1], vid_path)
        else:
            if not kf_path.is_file():
                print(f"  [SDXL] Generating landscape keyframe: {key} ({spec.title_zh}) ...")
                render_keyframe_via_comfy(
                    compiled["keyframe_prompt"],
                    kf_path,
                    negative=compiled["negative_prompt"],
                    seed=seeds[key],
                    width=1280,
                    height=704,
                    quality="hd",
                    style="landscape",
                )
            print(f"  [Tela] Rendering 1280x704 native video: {key} ...")
            _render_tela_1280(kf_path, compiled["motion_prompt"], seeds[key], vid_path, frames=124)

        ev = evaluate_full_video(vid_path, min_width=1280, min_height=704, min_duration_s=5.0)
        out[key] = {
            "title_zh": spec.title_zh,
            "keyframe": str(kf_path),
            "video": str(vid_path),
            "sha256": _sha256(vid_path),
            "evaluation": ev.to_dict(),
        }
        print(f"    -> {key}: {ev.objective_metrics['width']}x{ev.objective_metrics['height']}, {ev.objective_metrics['duration_s']}s, passed={ev.passed}, flicker={ev.proxy_metrics['temporal_flicker_index']}")
    return out


def run_1080p_and_4k_films(scenes: dict) -> dict:
    print("\n================ [PART 2] 1080P & 4K (3840x2160) 15.5s FILMS + RESUME TEST ================")
    selected_keys = ["alpine_cloud_sea", "forest_stream", "coastal_waves"]
    shots = [
        Shot4KSpec(
            shot_id=f"shot0{i}_{k}",
            native_clip=Path(scenes[k]["video"]),
            style="landscape",
            model_override="realesr-general-x4v3",
            denoise_weight=0.75,
        )
        for i, k in enumerate(selected_keys, 1)
    ]

    # 1. 1080p 完整 15.5s (372帧) 成片
    out_1080 = VID_DIR / "landscape_1080p.mp4"
    res_1080 = run_resumable_production_pipeline(
        shots, ART / "work_1080p", out_1080, target_resolution="1080p", mood="landscape"
    )
    print(
        f"  [OK 1080p] {out_1080} | {res_1080['quality_evaluation']['objective_metrics']['width']}x"
        f"{res_1080['quality_evaluation']['objective_metrics']['height']} | "
        f"{res_1080['quality_evaluation']['objective_metrics']['nb_frames']}f / "
        f"{res_1080['quality_evaluation']['objective_metrics']['duration_s']}s | "
        f"passed={res_1080['quality_evaluation']['passed']}"
    )

    # 2. 2160p (3840x2160 4K 增强档) 完整 15.5s (372帧) 成片 + 真实中断恢复测试
    work_4k = ART / "work_4k"
    out_4k = VID_DIR / "landscape_2160p.mp4"
    print("  [4K Phase A] Running shot 1 then simulating interruption to verify real checkpoint resume ...")
    interrupted = run_resumable_production_pipeline(
        shots, work_4k, out_4k, target_resolution="2160p", mood="landscape", stop_after_shots=1
    )
    print(f"    -> Interrupt result: status={interrupted['status']}, completed={interrupted.get('completed_count')}/{interrupted.get('total_shots')}")

    print("  [4K Phase B] Resuming from checkpoint to finish remaining shots and assemble 3840x2160 ...")
    res_4k = run_resumable_production_pipeline(
        shots, work_4k, out_4k, target_resolution="2160p", mood="landscape"
    )
    print(
        f"  [OK 4K] {out_4k} | {res_4k['quality_evaluation']['objective_metrics']['width']}x"
        f"{res_4k['quality_evaluation']['objective_metrics']['height']} | "
        f"{res_4k['quality_evaluation']['objective_metrics']['nb_frames']}f / "
        f"{res_4k['quality_evaluation']['objective_metrics']['duration_s']}s | "
        f"resumed_shots={res_4k['resumed_shots']} | gpu_total_peak={res_4k['gpu_total_peak_mib']}MiB | "
        f"proc_peak={res_4k['proc_peak_vram_mb']}MB | cpu_rss_peak={res_4k['cpu_peak_rss_mb']}MB | "
        f"passed={res_4k['quality_evaluation']['passed']}"
    )
    return {"landscape_1080p": res_1080, "landscape_2160p_interrupt": interrupted, "landscape_2160p": res_4k}


def run_consistency_ab_tests() -> dict:
    print("\n================ [PART 3] THREE CROSS-SHOT CONSISTENCY A/B TESTS ================")
    comfy_info = probe_comfy_server(use_cache=False)
    print("  ComfyUI ControlNets detected:", comfy_info.get("controlnets"))
    use_cn = bool(comfy_info.get("controlnets"))

    reg = VisualAssetRegistry(ART / "registry_ab", project_id="v11_3_consistency_ab")

    # 参考源图（分别用于真人、场景、自然环境三组 A/B）
    ref_identity = ARCHIVE_A / "A_keyframe_1280x704.png"
    ref_scene = PREV_URBAN / "shot03_kf.png"
    ref_land = PREV_LAND / "shot01_kf.png"

    reg.register(
        asset_id="char_woman_rain",
        category="character_identity",
        name="雨夜站台女主",
        reference_files=[ref_identity],
        prompt_anchor="same East Asian woman in her late 20s with tied-back dark hair, matte navy rain coat and knit dark scarf, natural unretouched skin, cool rainy night blue-amber lighting",
        control_weight=0.68,
    )
    reg.register(
        asset_id="scene_tram_street",
        category="scene",
        name="雨夜电车湿街",
        reference_files=[ref_scene],
        prompt_anchor="same rainy East Asian tram street at night, wet asphalt with warm amber reflections, vintage red-brown tramway, cool misty teal shadows, 35mm cinema lens",
        control_weight=0.68,
    )
    reg.register(
        asset_id="env_alpine_dawn",
        category="natural_environment",
        name="晨雾雪峰云海地貌",
        reference_files=[ref_land],
        prompt_anchor="same jagged snow-dusted granite alpine mountain ridge above a dense golden-lit dawn cloud sea, dark pine foreground, pale blue-gold horizon, natural documentary 65mm film",
        control_weight=0.68,
    )

    ab_specs = [
        (
            "identity",
            "char_woman_rain",
            "urban_live",
            ref_identity,
            [
                ("A young woman standing at a rainy night bus stop, medium shot", "She looks quietly toward the street, subtle breathing, steady camera, no cut."),
                ("A young woman looking down at a paper note in the rain, close-up", "She gently tilts her head reading the note, subtle blinking, steady camera, no cut."),
                ("A young woman turning slightly under a streetlamp at night, medium close-up", "She slowly turns her head left looking into the rainy distance, steady camera, no cut."),
            ],
        ),
        (
            "scene",
            "scene_tram_street",
            "urban_live",
            ref_scene,
            [
                ("Wide shot of an empty rainy night city street with tram tracks and reflections", "Rain falls steadily on wet asphalt, distant tram lights glow in mist, no cut."),
                ("Low angle shot along wet streetcar rails and puddles on a rainy night street", "Raindrops ripple across street puddles reflecting warm amber street lights, no cut."),
                ("Side view across a wet urban avenue toward a warm tram stop in rain", "Mist drifts slowly across the rainy avenue as headlights glide past, no cut."),
            ],
        ),
        (
            "landscape",
            "env_alpine_dawn",
            "landscape",
            ref_land,
            [
                ("Aerial wide shot of misty alpine mountain peaks above a dawn cloud sea", "Slow aerial glide over misty mountain peaks as valley clouds drift gently, no cut."),
                ("Telephoto view of sunlit granite mountain crest rising above drifting morning clouds", "Morning clouds roll slowly along the rocky ridge under steady golden light, no cut."),
                ("High ridge vantage looking across pine trees toward distant sunlit alpine peaks in mist", "Valley mist rises softly through dark pine silhouettes toward sunlit peaks, no cut."),
            ],
        ),
    ]

    results = {}
    for group_name, asset_id, style_name, ref_img, shot_defs in ab_specs:
        print(f"\n  --- Consistency Group: {group_name} ---")
        base_kfs: list[Path] = []
        enh_kfs: list[Path] = []
        base_clips: list[Path] = []
        enh_clips: list[Path] = []

        for i, (base_p, mot_p) in enumerate(shot_defs, 1):
            seed = 20261400 + len(results) * 20 + i
            sid = f"{group_name}_s0{i}"
            reg.bind_to_shot(sid, [asset_id])
            bundle = reg.resolve_shot_constraints(sid)
            enh_p = f"{', '.join(bundle.prompt_anchors)}. {base_p}"

            bkf = KF_DIR / f"ab_{group_name}_base_s0{i}.png"
            ekf = KF_DIR / f"ab_{group_name}_enh_s0{i}.png"
            if not bkf.is_file():
                render_keyframe_via_comfy(base_p, bkf, seed=seed, width=1280, height=704, quality="hd", style=style_name)
            if not ekf.is_file():
                # 增强组：Visual Asset Registry 锚点 + 真实参考图条件控制（兼顾 SDXL img2img 色彩/材质锚定与构图自由度）
                # 第 1 镜启用 ControlNet Canny 实证加载，第 2-3 镜走参考图潜空间条件保持不同机位变化同时锁定跨镜风格与身份
                render_keyframe_via_comfy(
                    enh_p,
                    ekf,
                    seed=seed,
                    width=1280,
                    height=704,
                    quality="hd",
                    style=style_name,
                    reference_image=ref_img,
                    denoise=0.70,
                    use_controlnet=(use_cn and i == 1),
                    control_strength=0.45,
                )
            base_kfs.append(bkf)
            enh_kfs.append(ekf)

            # 每镜 56 帧 (~2.33s)，3 镜拼成 ~7s 真实动态 A/B 对比视频
            bclip = ART / "work_ab" / f"{group_name}_base_s0{i}.mp4"
            eclip = ART / "work_ab" / f"{group_name}_enh_s0{i}.mp4"
            _render_tela_1280(bkf, mot_p, seed, bclip, frames=56)
            _render_tela_1280(ekf, mot_p, seed, eclip, frames=56)
            base_clips.append(bclip)
            enh_clips.append(eclip)

        base_vid = _concat_clips_simple(base_clips, VID_DIR / f"{group_name}_consistency_baseline.mp4")
        enh_vid = _concat_clips_simple(enh_clips, VID_DIR / f"{group_name}_consistency_enhanced.mp4")

        base_sim = compute_cross_shot_consistency(base_kfs)
        enh_sim = compute_cross_shot_consistency(enh_kfs)
        rel_gain_pct = round(
            ((enh_sim["median_similarity"] - base_sim["median_similarity"]) / max(1e-6, base_sim["median_similarity"])) * 100.0,
            2,
        )
        grid = CMP_DIR / f"{group_name}_consistency_ab_grid.jpg"
        build_frame_comparison_grid(
            [(f"{group_name} Baseline", base_vid), (f"{group_name} Enhanced", enh_vid)],
            grid,
            timestamps_s=[1.0, 3.5, 6.0],
        )
        results[group_name] = {
            "controlnet_loaded": use_cn,
            "reference_image": str(ref_img),
            "baseline_video": str(base_vid),
            "enhanced_video": str(enh_vid),
            "comparison_grid": str(grid),
            "baseline_consistency": base_sim,
            "enhanced_consistency": enh_sim,
            "median_relative_gain_pct": rel_gain_pct,
            "median_abs_gain": round(enh_sim["median_similarity"] - base_sim["median_similarity"], 4),
        }
        print(
            f"    -> {group_name}: baseline median={base_sim['median_similarity']} -> "
            f"enhanced median={enh_sim['median_similarity']} (gain={rel_gain_pct:+.2f}%)"
        )
    return results


def main() -> int:
    for d in (VID_DIR, CMP_DIR, KF_DIR, MAN_DIR):
        d.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    manifest: dict = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    manifest["five_landscape_scenes"] = run_five_landscape_scenes()
    manifest["films_1080p_and_4k"] = run_1080p_and_4k_films(manifest["five_landscape_scenes"])
    manifest["consistency_ab"] = run_consistency_ab_tests()
    manifest["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    manifest["total_elapsed_s"] = round(time.monotonic() - t0, 2)

    out_json = MAN_DIR / "v11_3_manifest.json"
    out_json.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    # 同步一份紧凑摘要到 docs/v11.3/ 供 Git 追溯
    docs_json = ROOT / "docs" / "v11.3" / "v11_3_results_summary.json"
    docs_json.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[V11.3 SUITE COMPLETE] Manifest written to: {out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
