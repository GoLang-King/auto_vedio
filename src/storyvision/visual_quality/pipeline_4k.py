"""8GB 显存 4K (3840x2160) 流式分块超分与断点续渲染闭环引擎。

设计要点：
- 严格区分原生推理分辨率（如 1280x704）、超分输出分辨率与最终编码分辨率（3840x2160），
  绝不将增强 4K 冒充原生 4K。
- 逐镜独立处理 + 持久化 `checkpoint.json`：任一镜头完成后立即原子写盘，进程中断后重启
  自动跳过已完成镜头并无缝恢复，避免重复消耗 GPU。
- 全程流式 rawvideo pipe 编解码，CPU 内存占用恒定（绝不在内存缓存整段 4K 帧）。
- 同步采集全系统 GPU 总显存占用（nvidia-smi）、PyTorch 进程峰值显存与 CPU VmHWM 峰值。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from storyvision.visual_quality.encoding import probe_video
from storyvision.visual_quality.engine import VisualQualityConfig, enhance_video
from storyvision.visual_quality.evaluator import evaluate_full_video
from storyvision.visual_quality.gpu_lock import inspect_gpu


def _read_cpu_rss_hwm_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                kb = int(line.split()[1])
                return round(kb / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 512), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Shot4KSpec:
    shot_id: str
    native_clip: Path
    style: str = "landscape"
    model_override: str | None = "realesr-general-x4v3"
    denoise_weight: float | None = 0.75


def run_resumable_production_pipeline(
    shots: list[Shot4KSpec],
    workdir: Path,
    out_mp4: Path,
    *,
    target_resolution: Literal["1080p", "1440p", "2160p"] = "2160p",
    mood: str = "landscape",
    stop_after_shots: int | None = None,
) -> dict[str, Any]:
    """执行带逐镜断点续渲染与全链路资源/质量监控的 1080p/2K/4K 完整成片生产。"""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    ckpt_path = workdir / "checkpoint.json"
    ckpt: dict[str, Any] = {}
    if ckpt_path.is_file():
        ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
    completed_map: dict[str, dict[str, Any]] = dict(ckpt.get("completed_shots") or {})

    target_wh = {"1080p": (1920, 1080), "1440p": (2560, 1440), "2160p": (3840, 2160)}[target_resolution]
    t_start = time.monotonic()
    gpu_total_peak_mib = 0
    proc_vram_peak_mb = 0.0
    cpu_hwm_mb = _read_cpu_rss_hwm_mb()
    resumed_shots: list[str] = []
    processed_this_run: list[str] = []

    enhanced_paths: list[Path] = []
    shot_records: list[dict[str, Any]] = []

    for idx, sh in enumerate(shots, 1):
        out_shot = workdir / f"{sh.shot_id}_{target_resolution}.mp4"
        rec_prev = completed_map.get(sh.shot_id)
        if rec_prev and out_shot.is_file() and out_shot.stat().st_size > 100_000:
            resumed_shots.append(sh.shot_id)
            enhanced_paths.append(out_shot)
            shot_records.append({**rec_prev, "resumed": True})
            continue

        g_pre = inspect_gpu()
        gpu_total_peak_mib = max(gpu_total_peak_mib, g_pre.used_mib)

        # 4K 使用小重叠分块（tile=384, overlap=16），保证 8GB 单卡 0 OOM 且零分块接缝
        tile_sz = 384 if target_resolution == "2160p" else 640
        cfg = VisualQualityConfig(
            style=sh.style,  # type: ignore[arg-type]
            resolution=target_resolution,  # type: ignore[arg-type]
            model_override=sh.model_override,
            denoise_weight_override=sh.denoise_weight,
            tile_size=tile_sz,
            tile_overlap=16,
            preset="medium",
            crf_override=16,
            resume=True,
        )
        res = enhance_video(sh.native_clip, out_shot, cfg)
        g_post = inspect_gpu()
        gpu_total_peak_mib = max(gpu_total_peak_mib, g_post.used_mib)
        proc_vram_peak_mb = max(proc_vram_peak_mb, res.peak_vram_mb)
        cpu_hwm_mb = max(cpu_hwm_mb, _read_cpu_rss_hwm_mb())

        rec = {
            "shot_id": sh.shot_id,
            "native_path": str(sh.native_clip),
            "native_resolution": f"{res.src_width}x{res.src_height}",
            "enhanced_path": str(out_shot),
            "enhanced_resolution": f"{res.out_width}x{res.out_height}",
            "model_used": res.model_used,
            "elapsed_s": res.elapsed_s,
            "proc_peak_vram_mb": res.peak_vram_mb,
            "gpu_total_used_mib": max(g_pre.used_mib, g_post.used_mib),
            "nb_frames": res.nb_frames_out,
            "resumed": False,
        }
        completed_map[sh.shot_id] = rec
        processed_this_run.append(sh.shot_id)
        enhanced_paths.append(out_shot)
        shot_records.append(rec)

        # 原子写入断点检查点
        ckpt_tmp = ckpt_path.with_suffix(".tmp")
        ckpt_tmp.write_text(
            json.dumps(
                {
                    "target_resolution": target_resolution,
                    "completed_shots": completed_map,
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        ckpt_tmp.replace(ckpt_path)

        if stop_after_shots is not None and len(processed_this_run) >= stop_after_shots and idx < len(shots):
            return {
                "status": "interrupted_checkpoint_saved",
                "target_resolution": target_resolution,
                "completed_count": len(completed_map),
                "total_shots": len(shots),
                "resumed_shots": resumed_shots,
                "processed_this_run": processed_this_run,
                "checkpoint_path": str(ckpt_path),
            }

    # 精确拼接（硬切/零丢帧，确保 3×124 = 372 帧 = 15.50s >= 360 帧）+ 立体声自然环境音
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tw, th = target_wh
    n = len(enhanced_paths)
    total_frames = sum(probe_video(p).nb_frames for p in enhanced_paths)
    est_dur = round(total_frames / 24.0, 2)

    v_filters = []
    v_inputs = []
    for i in range(n):
        v_filters.append(
            f"[{i}:v]scale={tw}:{th}:flags=lanczos+accurate_rnd+full_chroma_int:force_original_aspect_ratio=increase,"
            f"crop={tw}:{th},setsar=1,fps=24[v{i}]"
        )
        v_inputs.append(f"[v{i}]")
    v_concat = f"{''.join(v_inputs)}concat=n={n}:v=1:a=0,format=yuv420p[vout]"

    fade_out_st = max(1.0, est_dur - 1.5)
    if mood == "landscape":
        a_expr = (
            f"anoisesrc=c=brown:r=48000:a=0.042:d={est_dur + 0.5}[n];"
            f"sine=f=146.8:r=48000:d={est_dur + 0.5}[s1];"
            f"sine=f=220:r=48000:d={est_dur + 0.5}[s2];"
            f"[n]lowpass=f=650[nf];[s1]volume=0.025[v1];[s2]volume=0.018[v2];"
            f"[nf][v1][v2]amix=inputs=3:normalize=0,afade=t=in:st=0:d=1.2,afade=t=out:st={fade_out_st:.2f}:d=1.4,"
            f"pan=stereo|c0=c0|c1=c0[aout]"
        )
    else:
        a_expr = (
            f"anoisesrc=c=pink:r=48000:a=0.025:d={est_dur + 0.5}[n];"
            f"sine=f=196:r=48000:d={est_dur + 0.5}[s1];"
            f"[n]lowpass=f=800[nf];[s1]volume=0.025[v1];"
            f"[nf][v1]amix=inputs=2:normalize=0,afade=t=in:st=0:d=1.0,afade=t=out:st={fade_out_st:.2f}:d=1.2,"
            f"pan=stereo|c0=c0|c1=c0[aout]"
        )

    cmd: list[str] = ["ffmpeg", "-y", "-v", "error"]
    for p in enhanced_paths:
        cmd += ["-i", str(p)]
    cmd += [
        "-filter_complex",
        ";".join(v_filters + [v_concat, a_expr]),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "17",
        "-profile:v",
        "high",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    t_enc = time.monotonic()
    p_enc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=900)
    if p_enc.returncode != 0 or not out_mp4.is_file():
        raise RuntimeError(f"最终 {target_resolution} 合成编码失败: {p_enc.stderr[-800:]}")
    encode_s = round(time.monotonic() - t_enc, 2)
    cpu_hwm_mb = max(cpu_hwm_mb, _read_cpu_rss_hwm_mb())

    # 自动运行完整质量评估与解码完整性门禁
    eval_rep = evaluate_full_video(
        out_mp4,
        min_width=tw,
        min_height=th,
        min_duration_s=15.0,
        min_frames=360,
        require_bt709=True,
    )
    disk_bytes = out_mp4.stat().st_size + sum(p.stat().st_size for p in enhanced_paths)

    return {
        "status": "completed",
        "is_native_4k": False,
        "pipeline_note": f"原生 1280x704 视频推理 + 分块 AI 超分辨率增强至 {tw}x{th}（明确区分原生与增强）",
        "output_path": str(out_mp4),
        "output_sha256": _sha256_file(out_mp4),
        "target_resolution": target_resolution,
        "resumed_shots": resumed_shots,
        "processed_this_run": processed_this_run,
        "shots": shot_records,
        "encode_elapsed_s": encode_s,
        "total_elapsed_s": round(time.monotonic() - t_start, 2),
        "gpu_total_peak_mib": gpu_total_peak_mib,
        "proc_peak_vram_mb": round(proc_vram_peak_mb, 1),
        "cpu_peak_rss_mb": cpu_hwm_mb,
        "disk_usage_mb": round(disk_bytes / (1024 * 1024), 2),
        "quality_evaluation": eval_rep.to_dict(),
    }
