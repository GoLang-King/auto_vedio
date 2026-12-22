#!/usr/bin/env python3
"""StoryVision V11.0 视觉质量极限攻坚 — 自动化受控实验与验收脚本。

实验覆盖：
1. 对三个原始低质量样片（A-motion.mp4, B-cropped-refs.mp4, C-motion.mp4）分别运行：
   - 基线 A：纯净 Lanczos 缩放（720p / 1080p）
   - 方案 B：RealESRGAN_x2plus（通用写实 2x）
   - 方案 C：RealESRGAN_x4plus（通用写实 4x）
   - 方案 D：realesr-general-x4v3（带 wdn 权重插值，针对 C 文艺电影与 A 真人）
   - 方案 E：realesr-animevideov3 / RealESRGAN_x4plus_anime_6B / RealCUGAN_up2x_conservative（针对 B 动画）
   - 方案 F：SwinIR_M_x4_GAN（Transformer 架构对照，实测 8GB 显存耗时与性价比）
2. 为三种风格各产出：
   - 720p 级最佳增强版本 + Lanczos 720p 对照
   - 1080p 级最佳增强版本 + Lanczos 1080p 对照
   - 同时间点多版本逐帧对比拼图（JPEG Q95）
   - 左右同步播放动态对照视频（检验时序闪烁与运动稳定性）
3. 输出完整可复现 JSON 指标记录（锐度、边缘密度、过锐振铃率、暗部 P05/P10、光流时序闪烁、PSNR/SSIM/LPIPS、峰值显存、推理耗时）。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from storyvision.visual_quality import (
    VisualQualityConfig,
    build_frame_comparison_grid,
    build_side_by_side_video,
    enhance_video,
    evaluate_video_quality,
    inspect_gpu,
)

SAMPLES = {
    "A": {
        "style": "urban_live",
        "label": "A_urban_live",
        "path": Path("/home/user/Documents/Codex/2026-12-21/file-home-user-xwechat-files-wxid/outputs/v11-film-closure/A-motion.mp4"),
        "candidates_720p": [
            ("lanczos", "lanczos", None, 0.0),
            ("realesrgan_x2plus", "RealESRGAN_x2plus", None, 0.18),
            ("realesrgan_x4plus", "RealESRGAN_x4plus", None, 0.18),
            ("general_x4v3_dn072", "realesr-general-x4v3", 0.72, 0.18),
        ],
        "best_model": "RealESRGAN_x2plus",
        "best_dn": None,
    },
    "B": {
        "style": "anime_2d",
        "label": "B_anime_2d",
        "path": Path("/home/user/Documents/Codex/2026-12-21/file-home-user-xwechat-files-wxid/outputs/v11-film-closure/B-cropped-refs.mp4"),
        "candidates_720p": [
            ("lanczos", "lanczos", None, 0.0),
            ("animevideov3", "realesr-animevideov3", None, 0.14),
            ("anime_6b", "RealESRGAN_x4plus_anime_6B", None, 0.14),
            ("realcugan_2x_cons", "RealCUGAN_up2x_conservative", None, 0.14),
        ],
        "best_model": "realesr-animevideov3",
        "best_dn": None,
    },
    "C": {
        "style": "art_film",
        "label": "C_art_film",
        "path": Path("/home/user/Documents/Codex/2026-12-21/file-home-user-xwechat-files-wxid/outputs/v11-film-closure/C-motion.mp4"),
        "candidates_720p": [
            ("lanczos", "lanczos", None, 0.0),
            ("general_x4v3_dn055", "realesr-general-x4v3", 0.55, 0.22),
            ("realesrgan_x2plus", "RealESRGAN_x2plus", None, 0.22),
            ("realesrgan_x4plus", "RealESRGAN_x4plus", None, 0.22),
        ],
        "best_model": "realesr-general-x4v3",
        "best_dn": 0.55,
    },
}


def main() -> int:
    out_root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("./out_antigravity_experiments/phase3_vsr")
    out_root.mkdir(parents=True, exist_ok=True)

    report: dict = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "gpu_initial": inspect_gpu().to_dict(),
        "styles": {},
    }

    for code, spec in SAMPLES.items():
        src: Path = spec["path"]
        if not src.exists():
            print(f"[SKIP] 样片不存在: {src}")
            continue
        sdir = out_root / spec["label"]
        sdir.mkdir(parents=True, exist_ok=True)
        print(f"\n==================== STYLE {code} ({spec['style']}) ====================")
        orig_metrics = evaluate_video_quality(src)
        style_rec: dict = {
            "source": str(src),
            "original_metrics": orig_metrics.to_dict(),
            "runs_720p": {},
            "runs_1080p": {},
        }

        lanczos_720p_path = sdir / f"{code}_720p_lanczos.mp4"
        grid_items: list[tuple[str, Path]] = [(f"{code} Orig", src)]

        for tag, model_name, dn, t_blend in spec["candidates_720p"]:
            dst = sdir / f"{code}_720p_{tag}.mp4"
            print(f"  [720p] {tag} (model={model_name}, dn={dn}, temporal={t_blend}) ...")
            cfg = VisualQualityConfig(
                style=spec["style"],
                resolution="720p",
                model_override=model_name,
                denoise_weight_override=dn,
                temporal_blend_override=t_blend,
                preset="medium",
                resume=True,
            )
            res = enhance_video(src, dst, cfg)
            baseline = lanczos_720p_path if (tag != "lanczos" and lanczos_720p_path.exists()) else None
            qm = evaluate_video_quality(dst, baseline_video=baseline, compute_lpips=(baseline is not None))
            style_rec["runs_720p"][tag] = {"enhance": res.to_dict(), "metrics": qm.to_dict()}
            grid_items.append((f"720p {tag}", dst))
            print(
                f"    -> {res.out_width}x{res.out_height} | {res.elapsed_s:.1f}s ({res.fps_throughput:.1f} fps) "
                f"| peak_vram={res.peak_vram_mb:.0f}MB | sharp={qm.laplacian_sharpness} "
                f"| halo={qm.high_freq_halo_ratio:.4f} | flicker={qm.temporal_flicker_index:.3f} "
                f"| ssim={qm.ssim_vs_baseline} | lpips={qm.lpips_vs_baseline}"
            )

        # 生成 1080p 级对照：Lanczos 1080p vs 推荐模型 1080p
        dst_1080_lan = sdir / f"{code}_1080p_lanczos.mp4"
        print(f"  [1080p] lanczos baseline ...")
        res_1080_lan = enhance_video(
            src,
            dst_1080_lan,
            VisualQualityConfig(style=spec["style"], resolution="1080p", model_override="lanczos", preset="medium", resume=True),
        )
        qm_1080_lan = evaluate_video_quality(dst_1080_lan)
        style_rec["runs_1080p"]["lanczos"] = {"enhance": res_1080_lan.to_dict(), "metrics": qm_1080_lan.to_dict()}

        dst_1080_best = sdir / f"{code}_1080p_best.mp4"
        print(f"  [1080p] best ({spec['best_model']}) ...")
        res_1080_best = enhance_video(
            src,
            dst_1080_best,
            VisualQualityConfig(
                style=spec["style"],
                resolution="1080p",
                model_override=spec["best_model"],
                denoise_weight_override=spec["best_dn"],
                preset="medium",
                resume=True,
            ),
        )
        qm_1080_best = evaluate_video_quality(dst_1080_best, baseline_video=dst_1080_lan, compute_lpips=True)
        style_rec["runs_1080p"]["best"] = {"enhance": res_1080_best.to_dict(), "metrics": qm_1080_best.to_dict()}
        print(
            f"    -> 1080p best {res_1080_best.out_width}x{res_1080_best.out_height} | {res_1080_best.elapsed_s:.1f}s "
            f"| peak_vram={res_1080_best.peak_vram_mb:.0f}MB | sharp={qm_1080_best.laplacian_sharpness} "
            f"| flicker={qm_1080_best.temporal_flicker_index:.3f} | lpips={qm_1080_best.lpips_vs_baseline}"
        )

        # 生成逐帧对比图 + 动态并排对照视频
        grid_path = sdir / f"{code}_comparison_grid.jpg"
        build_frame_comparison_grid(grid_items, grid_path, timestamps_s=[0.5, 2.5, 4.5])
        sbs_path = sdir / f"{code}_720p_orig_vs_best_sbs.mp4"
        best_720_tag = spec["candidates_720p"][1][0]
        build_side_by_side_video(src, sdir / f"{code}_720p_{best_720_tag}.mp4", sbs_path)
        style_rec["comparison_grid"] = str(grid_path)
        style_rec["side_by_side_video"] = str(sbs_path)
        report["styles"][code] = style_rec

    # 额外在 A 样片首 1 秒（24帧）测试 SwinIR_M_x4_GAN 的显存和耗时，记录客观选型依据
    print("\n==================== SWINIR BENCHMARK (A 1s/24f 720p) ====================")
    swin_src_1s = out_root / "A_urban_live" / "A_src_1s.mp4"
    swin_dst = out_root / "A_urban_live" / "A_720p_swinir_m_x4_1s.mp4"
    try:
        import subprocess
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(SAMPLES["A"]["path"]), "-t", "1.0", "-c", "copy", str(swin_src_1s)],
            check=True, capture_output=True,
        )
        res_swin = enhance_video(
            swin_src_1s,
            swin_dst,
            VisualQualityConfig(
                style="urban_live",
                resolution="720p",
                model_override="SwinIR_M_x4_GAN",
                tile_size=192,
                preset="medium",
                resume=True,
            ),
        )
        qm_swin = evaluate_video_quality(swin_dst)
        report["swinir_benchmark"] = {"enhance": res_swin.to_dict(), "metrics": qm_swin.to_dict()}
        print(
            f"  SwinIR_M_x4_GAN (24f) -> {res_swin.elapsed_s:.1f}s ({res_swin.fps_throughput:.2f} fps) "
            f"| peak_vram={res_swin.peak_vram_mb:.0f}MB | sharp={qm_swin.laplacian_sharpness}"
        )
    except Exception as e:
        report["swinir_benchmark"] = {"ok": False, "error": str(e)}
        print(f"  SwinIR_M_x4_GAN FAILED: {e}")

    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    report_path = out_root / "experiment_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[DONE] 完整实验报告已写入: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
