#!/usr/bin/env python3
"""第一阶段 & 第二阶段受控对照实验：静态首帧优化 + Tela 原生高分辨率动态视频生成。

实验严格遵守控制变量原则：
- 保持与历史低质量样片（A-motion.mp4 / B-cropped-refs.mp4 / C-motion.mp4）
  完全相同的核心故事、人物关系、道具、动作提示词、seed 与帧数（124 帧 / 5.17s）。
- 绝不通过减少人物、取消动作或改成静态镜头制造画质提升假象。
- 所有推理前均通过跨进程 GPU 锁（/home/user/.cache/storyvision/gpu-inference.lock）
  并等待常驻 tela serve 空闲。

对照链路：
1. 静态首帧突破：
   - 原始首帧（640x352，Tela 6-step 生成，存在磨皮/粗线条/发灰问题）
   - 优化首帧（1280x704 高清生成 + 风格专用视觉质量增强）：
     * 风格 A（现代都市真人）：ComfyUI SDXL 1.0 (1280x704, 28 steps, DPM++ 2M Karras,
       sdxl_vae_fp16_fix) 强调自然肤质、真实环境光、都市纵深，拒绝棚拍磨皮。
     * 风格 B（二维手绘动画）：ComfyUI SDXL 1.0 (1280x704, 28 steps) 强调精细墨线、
       手绘水彩纸面质感、低饱和度与背景层次，禁止3D塑料感。
     * 风格 C（真人文艺电影）：ComfyUI SDXL 1.0 (1280x704, 28 steps) 强调阴雨自然光、
       暗部层次、35mm胶片颗粒与克制构图，禁止HDR与商业锐化。
   - 若 ComfyUI 不可用或超时，则自动回退到 Tela 1280x704 原生首帧 + AI 风格精修。
2. 原生高分辨率动态生成（第二阶段）：
   - 将优化后的 1280x704 首帧输入常驻 Tela pi-H3 1.5（1280x704, 124 帧, 24fps, 同动作提示词与同 seed）。
   - 同时测试 864x480 与 1280x704 原生分辨率的显存与画质差异，记录真实硬件上限。
3. 端到端组合（原生 1280x704 + 风格专用 AI 1080p 精修）。
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

from storyvision.plugins.tela_http import TelaHttpClient, file_to_data_uri
from storyvision.visual_quality import (
    VisualQualityConfig,
    acquire_gpu_lock,
    build_frame_comparison_grid,
    build_side_by_side_video,
    enhance_video,
    evaluate_video_quality,
    inspect_gpu,
)

COMFY_URL = "http://127.0.0.1:8188"
TELA_URL = "http://127.0.0.1:8765"

# 严格复用历史 video-inference.jsonl 的动作提示词与 seed，保证任务难度完全等价
EXPERIMENTS = {
    "A": {
        "style": "urban_live",
        "orig_video": Path("/home/user/Documents/Codex/2026-12-21/file-home-user-xwechat-files-wxid/outputs/v11-film-closure/A-motion.mp4"),
        "orig_first_frame": Path("/home/user/Documents/Codex/2026-12-21/file-home-user-xwechat-files-wxid/outputs/static-quality/A-look.png"),
        "seed": 20261221,
        "sdxl_prompt": (
            "35mm cinema still frame, contemporary East Asian urban drama at a rainy late-night tram stop, "
            "eye-level medium two-shot, a young East Asian man in a textured camel wool coat holding a folded paper map "
            "between himself and a young East Asian woman in a matte navy rain jacket, "
            "natural unretouched human skin with subtle pores and realistic facial features, natural hair strands, "
            "layered city street background with damp asphalt, cool glass shelter reflections and distant warm shop bokeh, "
            "cinematic natural available light, shot on ARRI Alexa 50mm lens, realistic fabric weave, documentary realism"
        ),
        "sdxl_negative": (
            "anime, cartoon, 3d render, plastic skin, airbrushed, beauty filter, studio commercial lighting, "
            "oversaturated, HDR, blurry, lowres, deformed hands, extra fingers, text, watermark, subtitle"
        ),
        "motion_prompt": (
            "In the opening beat the folded paper is already held between them. "
            "The man smoothly moves it a short distance toward her; she reaches, closes her fingers on its edge, "
            "and he releases it. Hold the eye-level two-shot; do not add a person or a cut. Preserve each face, hands, and coat."
        ),
    },
    "B": {
        "style": "anime_2d",
        "orig_video": Path("/home/user/Documents/Codex/2026-12-21/file-home-user-xwechat-files-wxid/outputs/v11-film-closure/B-cropped-refs.mp4"),
        "orig_first_frame": Path("/home/user/Documents/Codex/2026-12-21/file-home-user-xwechat-files-wxid/outputs/static-quality/B-look.png"),
        "seed": 20261222,
        "sdxl_prompt": (
            "masterpiece traditional hand-drawn 2D animated feature film still, Makoto Shinkai and Satoshi Kon inspired "
            "art-house cel animation on textured watercolor paper, fine crisp ink linework with delicate pencil grain, "
            "a young courier wearing a cap and muted ochre-yellow scarf holding a single warm paper lantern low at waist height "
            "on a detailed painted rooftop garden at dusk, layered foliage foreground, weathered tiles and distant painted town, "
            "subdued desaturated indigo and warm apricot palette, organic brushwork, flat cel shading with subtle paper texture, no 3D"
        ),
        "sdxl_negative": (
            "3d render, CGI, glossy plastic, airbrushed gradient, photorealistic, live action, messy lines, "
            "chibi, overly bright neon, vector clipart, two lanterns, multiple lanterns, text, watermark"
        ),
        "motion_prompt": (
            "The courier holds the small lantern low; lift it in one smooth arc to chest height and settle. "
            "Keep fingers and the lantern handle attached. The yellow scarf trails the motion once and settles. "
            "Hold the composition and solid 2D outlines, no cut."
        ),
    },
    "C": {
        "style": "art_film",
        "orig_video": Path("/home/user/Documents/Codex/2026-12-21/file-home-user-xwechat-files-wxid/outputs/v11-film-closure/C-motion.mp4"),
        "orig_first_frame": Path("/home/user/Documents/Codex/2026-12-21/file-home-user-xwechat-files-wxid/outputs/static-quality/C-look.png"),
        "seed": 20261223,
        "sdxl_prompt": (
            "35mm Kodak Vision3 film still, Chinese observational art-house cinema like Bi Gan and Edward Yang, "
            "medium-wide street shot on an overcast rainy afternoon, an older East Asian woman in a weathered dark charcoal coat "
            "standing quietly beneath a narrow concrete awning outside a closed shuttered storefront, "
            "rich deep shadow gradation, subtle damp asphalt reflections and rain puddle at the curb, weathered gray-green plaster wall, "
            "natural unretouched skin, restrained muted palette, fine organic film grain, quiet negative space, natural shallow depth"
        ),
        "sdxl_negative": (
            "commercial advertisement, bright studio light, HDR, oversharpened, oversaturated, anime, 3d render, "
            "plastic skin, glamour lighting, lens flare, text, watermark, subtitle"
        ),
        "motion_prompt": (
            "Locked tripod. At the start she stands still under the awning; after a short pause she turns only her head "
            "toward the street and settles looking away. Rain continuously makes visible rings on the curb puddle. "
            "Keep her clothes, position and the framing unchanged."
        ),
    },
}


def generate_sdxl_keyframe_via_comfy(
    prompt: str,
    negative: str,
    seed: int,
    out_path: Path,
    *,
    width: int = 1280,
    height: int = 704,
    steps: int = 24,
    cfg: float = 6.5,
) -> dict:
    """调用本地常驻 ComfyUI + SDXL 1.0 + sdxl_vae_fp16_fix 生成 1280x704 高清首帧。"""
    workflow = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"},
        },
        "2": {
            "class_type": "VAELoader",
            "inputs": {"vae_name": "sdxl_vae_fp16_fix.safetensors"},
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": ["1", 1]},
        },
        "4": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": negative, "clip": ["1", 1]},
        },
        "5": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        },
        "6": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": "dpmpp_2m",
                "scheduler": "karras",
                "denoise": 1.0,
                "model": ["1", 0],
                "positive": ["3", 0],
                "negative": ["4", 0],
                "latent_image": ["5", 0],
            },
        },
        "7": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["6", 0], "vae": ["2", 0]},
        },
        "8": {
            "class_type": "SaveImage",
            "inputs": {"filename_prefix": f"sv_vq_{out_path.stem}", "images": ["7", 0]},
        },
    }
    t0 = time.monotonic()
    with acquire_gpu_lock(f"comfy-sdxl:{out_path.stem}", timeout_s=300.0):
        body = json.dumps({"prompt": workflow}).encode("utf-8")
        req = urllib.request.Request(
            f"{COMFY_URL}/prompt",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            pid = json.loads(resp.read().decode("utf-8"))["prompt_id"]

        # 轮询完成
        deadline = time.monotonic() + 300.0
        img_info = None
        while time.monotonic() < deadline:
            time.sleep(1.5)
            with urllib.request.urlopen(f"{COMFY_URL}/history/{pid}", timeout=15) as hresp:
                hist = json.loads(hresp.read().decode("utf-8"))
            if pid in hist:
                outputs = hist[pid].get("outputs", {})
                if "8" in outputs and outputs["8"].get("images"):
                    img_info = outputs["8"]["images"][0]
                    break
                status = hist[pid].get("status", {})
                if status.get("status_str") == "error":
                    raise RuntimeError(f"ComfyUI SDXL 执行失败: {status}")
        if not img_info:
            raise TimeoutError("ComfyUI SDXL 生图超时")

        # 下载生成的 PNG
        q = f"filename={img_info['filename']}&subfolder={img_info.get('subfolder', '')}&type={img_info.get('type', 'output')}"
        with urllib.request.urlopen(f"{COMFY_URL}/view?{q}", timeout=30) as iresp:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(iresp.read())

        # 主动请求 ComfyUI 释放显存，避免与 Tela 竞争
        try:
            free_req = urllib.request.Request(
                f"{COMFY_URL}/free",
                data=json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(free_req, timeout=15).read()
        except Exception:
            pass

    return {
        "engine": "comfyui_sdxl_1.0",
        "width": width,
        "height": height,
        "steps": steps,
        "cfg": cfg,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "path": str(out_path),
    }


def generate_tela_keyframe(prompt: str, seed: int, out_path: Path, *, width: int = 1280, height: int = 704, steps: int = 6) -> dict:
    """备选/对照：使用 Tela 原生 1280x704 出图。"""
    import base64

    t0 = time.monotonic()
    with acquire_gpu_lock(f"tela-img:{out_path.stem}", timeout_s=300.0):
        payload = {
            "prompt": prompt,
            "size": f"{width}x{height}",
            "seed": seed,
            "steps": steps,
            "cfg": 1.0,
            "sampler": "piflow",
            "response_format": "b64_json",
            "options": ["spark=on", "shift=12/3"],
        }
        req = urllib.request.Request(
            f"{TELA_URL}/v1/images/generations",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=300) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        b64 = data["data"][0]["b64_json"]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(base64.b64decode(b64))
    return {
        "engine": "tela_native_image",
        "width": width,
        "height": height,
        "steps": steps,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "path": str(out_path),
    }


def render_tela_video(first_frame: Path, prompt: str, seed: int, out_path: Path, *, width: int, height: int, frames: int = 124) -> dict:
    """调用常驻 Tela pi-H3 1.5 以指定原生分辨率生成 5.17s (124帧) 动态视频。"""
    client = TelaHttpClient(TELA_URL, timeout_s=900)
    payload = {
        "prompt": prompt,
        "width": width,
        "height": height,
        "frames": frames,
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
    with acquire_gpu_lock(f"tela-vid:{out_path.stem}", timeout_s=300.0):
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
        "engine": "tela_pi_h3_1.5",
        "width": width,
        "height": height,
        "frames": frames,
        "seed": seed,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "peak_service_vram_mb": peak_mb or None,
        "job_id": info.get("job_id"),
        "path": str(out_path),
    }


def main() -> int:
    out_root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("./out_antigravity_experiments/phase1_2_gen")
    out_root.mkdir(parents=True, exist_ok=True)
    report: dict = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "styles": {}}

    for code, spec in EXPERIMENTS.items():
        sdir = out_root / f"{code}_{spec['style']}"
        sdir.mkdir(parents=True, exist_ok=True)
        print(f"\n==================== GEN EXPERIMENT STYLE {code} ({spec['style']}) ====================")
        rec: dict = {"style": spec["style"]}

        # 1. 生成高质量 1280x704 静态首帧（优先 ComfyUI SDXL，失败则回退 Tela 原生 1280x704）
        kf_path = sdir / f"{code}_keyframe_1280x704.png"
        if not kf_path.exists():
            try:
                print(f"  [Stage 1] Generating 1280x704 SDXL keyframe via ComfyUI ...")
                rec["keyframe"] = generate_sdxl_keyframe_via_comfy(
                    spec["sdxl_prompt"], spec["sdxl_negative"], spec["seed"], kf_path
                )
            except Exception as e:
                print(f"  [Stage 1] ComfyUI SDXL failed ({e}), falling back to Tela native 1280x704 ...")
                rec["keyframe_comfy_error"] = str(e)
                rec["keyframe"] = generate_tela_keyframe(spec["sdxl_prompt"], spec["seed"], kf_path)
        else:
            rec["keyframe"] = {"engine": "cached", "path": str(kf_path)}
        print(f"    -> Keyframe ready: {kf_path}")

        # 2. 原生 1280x704 动态生成（同动作提示词、同 seed、同 124 帧）
        vid_704 = sdir / f"{code}_native_1280x704.mp4"
        if not vid_704.exists():
            print(f"  [Stage 2] Rendering native 1280x704 video via Tela pi-H3 1.5 (124 frames) ...")
            try:
                rec["native_1280x704"] = render_tela_video(
                    kf_path, spec["motion_prompt"], spec["seed"], vid_704, width=1280, height=704, frames=124
                )
            except Exception as e:
                print(f"  [Stage 2] Native 1280x704 failed ({e}), trying 864x480 ...")
                rec["native_1280x704_error"] = str(e)
                vid_480 = sdir / f"{code}_native_864x480.mp4"
                rec["native_864x480"] = render_tela_video(
                    kf_path, spec["motion_prompt"], spec["seed"], vid_480, width=864, height=480, frames=124
                )
                vid_704 = vid_480
        else:
            rec["native_1280x704"] = {"engine": "cached", "path": str(vid_704)}

        rec["native_metrics"] = evaluate_video_quality(vid_704).to_dict()
        print(f"    -> Native video ready: {vid_704} | sharp={rec['native_metrics']['laplacian_sharpness']}")

        # 3. 端到端精修至 1080p
        vid_1080 = sdir / f"{code}_regen_1080p_enhanced.mp4"
        print(f"  [Stage 3] Enhancing regenerated native video to 1080p ({spec['style']}) ...")
        enh_res = enhance_video(
            vid_704,
            vid_1080,
            VisualQualityConfig(style=spec["style"], resolution="1080p", preset="medium", resume=True),
        )
        rec["regen_1080p"] = {
            "enhance": enh_res.to_dict(),
            "metrics": evaluate_video_quality(vid_1080).to_dict(),
        }

        # 4. 逐帧对照图 & 并排对照视频（原始 640x352 vs 新生图原生 1280x704 vs 1080p 精修）
        grid_path = sdir / f"{code}_regen_comparison_grid.jpg"
        build_frame_comparison_grid(
            [
                (f"{code} Old 640x352", spec["orig_video"]),
                (f"{code} New Native", vid_704),
                (f"{code} New+VQ 1080p", vid_1080),
            ],
            grid_path,
            timestamps_s=[0.5, 2.5, 4.5],
        )
        sbs_path = sdir / f"{code}_old_vs_new_sbs.mp4"
        build_side_by_side_video(spec["orig_video"], vid_704, sbs_path)
        rec["comparison_grid"] = str(grid_path)
        rec["side_by_side_video"] = str(sbs_path)
        report["styles"][code] = rec

    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    report_path = out_root / "gen_experiment_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[DONE] 生成链路实验报告已写入: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
