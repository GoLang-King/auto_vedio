"""分辨率策略：原生生成 vs 低分辨率超分，两者严格区分。

事实边界（本机 RTX 4060 Laptop 8GB 实测）：

- tela 的像素级 `--upscaler` 需要真实超分模型文件（ESRGAN/SwinIR 类），
  本机 `~/.tela/models` 下**没有任何 upscaler 权重**，`--upscaler` 无模型可用。
- 因此 1080P 走的是「低分辨率生成 + 高质量后处理重采样」，
  绝不冒充"模型原生 1080P"。

三个档位：
| profile | 生成尺寸 | 输出尺寸 | 方式 |
|---|---|---|---|
| 480p | 480x864 | 480x864 | 原生 |
| 720p | 480x864 | 720x1280 | 超分 |
| 1080p | 480x864（默认） | 1080x1920 | 超分 |

若探针证明 720p 原生生成可跑（`probe_native_resolution`），可把
720p 档改为「720 原生 + 1.5x 超分」，需显式开关，默认不开。
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np

# 输出档位：短边 → 目标尺寸（9:16 竖屏 / 16:9 横屏）
PROFILES_9x16: dict[str, tuple[int, int]] = {
    "480p": (480, 864),
    "720p": (720, 1280),
    "1080p": (1080, 1920),
    "1440p": (1440, 2560),
    "2160p": (2160, 3840),
}
PROFILES_16x9: dict[str, tuple[int, int]] = {
    "480p": (864, 480),
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "1440p": (2560, 1440),
    "2160p": (3840, 2160),
}

# 生成尺寸（模型侧）：32 的整数倍，8GB 显存可稳定
GEN_9x16 = (480, 864)
GEN_16x9 = (864, 480)
GEN_HD_9x16 = (704, 1280)
GEN_HD_16x9 = (1280, 704)


@dataclass
class ResolutionPlan:
    profile: str
    aspect: str
    gen_width: int
    gen_height: int
    out_width: int
    out_height: int
    method: str            # native / upscale
    scale: float
    filter_chain: str
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def profiles_for(aspect: str) -> dict[str, tuple[int, int]]:
    return PROFILES_16x9 if aspect.replace(" ", "") in ("16:9", "landscape") else PROFILES_9x16


def _align32(v: int) -> int:
    return max(32, int(v) // 32 * 32)


def plan(profile: str, aspect: str = "9:16", *, native_720p: bool = False) -> ResolutionPlan:
    """给出该档位的生成尺寸与后处理链。

    `native_720p=True` 时 720p 档用 720x1280 直接生成（需先跑探针确认不 OOM）。
    """
    table = profiles_for(aspect)
    if profile not in table:
        raise ValueError(f"未知分辨率档位 {profile}，可选 {list(table)}")
    ow, oh = table[profile]
    gen_w, gen_h = (GEN_16x9 if aspect.replace(" ", "") in ("16:9", "landscape") else GEN_9x16)

    if profile == "720p" and native_720p:
        # tela 要求宽高都是 32 的倍数：720 不是（22.5×32），取 704
        gen_w, gen_h = (704, 1248) if gen_w < gen_h else (1248, 704)
        ow, oh = gen_w, gen_h

    if (gen_w, gen_h) == (ow, oh):
        return ResolutionPlan(profile, aspect, gen_w, gen_h, ow, oh,
                              "native", 1.0, "none",
                              "模型直接生成目标分辨率，无重采样")

    scale = ow / gen_w
    # 两段式：lanczos 等比放大 + 中心裁切（防拉伸）+ 轻微 unsharp 补高频
    chain = (
        f"scale={ow}:{oh}:flags=lanczos:force_original_aspect_ratio=increase,"
        f"crop={ow}:{oh},"
        f"unsharp=5:5:0.55:5:5:0.0,"
        f"noise=alls=3:allf=t+u,"
        f"setsar=1"
    )
    return ResolutionPlan(
        profile, aspect, gen_w, gen_h, ow, oh, "upscale", round(scale, 3), chain,
        f"生成 {gen_w}x{gen_h} → 重采样到 {ow}x{oh}（{scale:.2f}x），非模型原生",
    )


# ---------------------------------------------------------------- 执行


def upscale_video(
    src: Path,
    dst: Path,
    *,
    out_width: int,
    out_height: int,
    crf: int = 17,
    preset: str = "fast",
    sharpen: float = 0.55,
    grain: int = 3,
    fps: int | None = None,
    ass_path: Path | None = None,
    engine: str = "ffmpeg",
    style: str = "auto",
    preserve_mouth_region: bool = False,
) -> Path:
    """高质量重采样（默认 ffmpeg lanczos + unsharp）或 AI 视觉画质增强（engine='ai'）。

    - engine='ffmpeg'（默认，保持与既有调用完全兼容）
    - engine='ai'（调用 `storyvision.visual_quality.enhance_video`，含风格专用超分与光流时序稳定）
    """
    if engine == "ai":
        from storyvision.visual_quality import VisualQualityConfig, enhance_video

        cfg = VisualQualityConfig(
            style=style,  # type: ignore[arg-type]
            resolution="custom",
            custom_width=out_width,
            custom_height=out_height,
            crf_override=crf,
            preset=preset if preset != "fast" else "medium",
            preserve_mouth_region=preserve_mouth_region,
        )
        # 若需要顺带烧录字幕，先输出无字幕 AI 增强版，再单次烧录
        if ass_path and Path(ass_path).exists():
            ai_tmp = dst.with_suffix(".ai_nosub.mp4")
            enhance_video(src, ai_tmp, cfg)
            esc = str(ass_path).replace("\\", "/").replace(":", r"\:")
            cmd_sub = [
                "ffmpeg", "-y", "-v", "error", "-i", str(ai_tmp),
                "-vf", f"ass='{esc}',format=yuv420p",
                "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
                "-c:a", "copy", "-movflags", "+faststart", str(dst),
            ]
            p_sub = subprocess.run(cmd_sub, capture_output=True, text=True, errors="replace", timeout=1800)
            ai_tmp.unlink(missing_ok=True)
            if p_sub.returncode != 0 or not dst.exists():
                raise RuntimeError(f"AI 超分后烧录字幕失败：{(p_sub.stderr or '')[-800:]}")
            return dst
        enhance_video(src, dst, cfg)
        return dst

    from storyvision.core.editors.assemble import video_encode_args

    dst.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        f"scale={out_width}:{out_height}:flags=lanczos:force_original_aspect_ratio=increase,"
        f"crop={out_width}:{out_height},"
        f"unsharp=5:5:{sharpen}:5:5:0.0"
        + (f",noise=alls={grain}:allf=t+u" if grain > 0 else "")
        + ",setsar=1"
    )
    if ass_path and Path(ass_path).exists():
        esc = str(ass_path).replace("\\", "/").replace(":", r"\:")
        vf += f",ass='{esc}'"
    vargs = video_encode_args(crf=crf, preset=preset, width=out_width, height=out_height)
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vf", vf, *vargs]
    if fps:
        cmd += ["-r", str(fps)]
    cmd += ["-c:a", "copy", "-movflags", "+faststart", str(dst)]
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=3600)
    if (p.returncode != 0 or not dst.exists()) and "h264_nvenc" in cmd:
        cmd_cpu = [
            "ffmpeg", "-y", "-v", "error", "-i", str(src), "-vf", vf,
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
        ]
        if fps:
            cmd_cpu += ["-r", str(fps)]
        cmd_cpu += ["-c:a", "copy", "-movflags", "+faststart", str(dst)]
        p = subprocess.run(cmd_cpu, capture_output=True, text=True, errors="replace", timeout=3600)
    if p.returncode != 0 or not dst.exists():
        raise RuntimeError(f"超分失败：{(p.stderr or '')[-800:]}")
    return dst


def probe(path: Path) -> dict:
    """ffprobe：分辨率 / 帧率 / 码率 / 体积。"""
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, errors="replace", timeout=60,
    )
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"error": "ffprobe 解析失败"}
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    num, den = (v.get("r_frame_rate") or "0/1").split("/")
    return {
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "fps": round(float(num) / float(den or 1), 3),
        "v_codec": v.get("codec_name"),
        "v_bitrate": int(v.get("bit_rate") or 0),
        "a_codec": a.get("codec_name"),
        "a_sample_rate": int(a.get("sample_rate") or 0),
        "duration": round(float(data.get("format", {}).get("duration") or 0), 3),
        "size_mb": round(float(data.get("format", {}).get("size") or 0) / 1e6, 2),
    }


def _grab_frame(video: Path, t: float, out: Path) -> Path | None:
    out.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video),
         "-frames:v", "1", "-q:v", "1", str(out)],
        capture_output=True, text=True, errors="replace", timeout=120,
    )
    return out if p.returncode == 0 and out.exists() else None


def _laplacian_var(png: Path) -> float:
    """锐度代理指标：灰度拉普拉斯方差。越高越锐，过高提示过锐化。"""
    p = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(png),
         "-vf", "format=gray", "-f", "rawvideo", "-"],
        capture_output=True, timeout=120,
    )
    if p.returncode != 0 or not p.stdout:
        return 0.0
    # 需要宽高：用 ffprobe 再取一次
    q = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(png)],
        capture_output=True, text=True, errors="replace", timeout=30,
    )
    try:
        w, h = (int(x) for x in q.stdout.strip().split("x")[:2])
    except Exception:
        return 0.0
    a = np.frombuffer(p.stdout, dtype=np.uint8)
    if a.size < w * h:
        return 0.0
    a = a[: w * h].reshape(h, w).astype(np.float64)
    lap = (
        -4 * a[1:-1, 1:-1]
        + a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:]
    )
    return float(np.var(lap))


def visual_metrics(src: Path, dst: Path, *, samples: int = 3, tmp: Path | None = None) -> dict:
    """超分前后锐度/噪声对比，用于判断有没有"糊"或"过锐出白边"。"""
    tmp = tmp or dst.parent / "_metrics"
    dur = probe(src).get("duration") or 0.0
    rows = []
    for i in range(samples):
        t = dur * (i + 0.5) / samples if dur > 0 else 0.0
        a = _grab_frame(src, t, tmp / f"src_{i}.png")
        b = _grab_frame(dst, t, tmp / f"dst_{i}.png")
        if not a or not b:
            continue
        rows.append({
            "t": round(t, 2),
            "sharpness_src": round(_laplacian_var(a), 2),
            "sharpness_dst": round(_laplacian_var(b), 2),
        })
    if not rows:
        return {"samples": [], "note": "取帧失败"}
    ratio = [r["sharpness_dst"] / max(1e-6, r["sharpness_src"]) for r in rows]
    mean_ratio = sum(ratio) / len(ratio)
    verdict = "PASS" if 0.45 <= mean_ratio <= 6.0 else "WARN"
    return {
        "samples": rows,
        "sharpness_ratio_mean": round(mean_ratio, 3),
        "verdict": verdict,
        "note": (
            "重采样后锐度提升属预期（lanczos+unsharp）；"
            "比值 >6 提示过锐化风险，<0.45 提示糊"
        ),
    }


def write_resolution_report(
    plan_obj: ResolutionPlan,
    src: Path,
    dst: Path,
    metrics: dict,
    out_json: Path,
    out_md: Path,
) -> None:
    src_info, dst_info = probe(src), probe(dst)
    data = {
        "plan": plan_obj.to_dict(),
        "source": src_info,
        "output": dst_info,
        "metrics": metrics,
        "is_native_generation": plan_obj.method == "native",
        "declared": (
            "模型原生生成目标分辨率"
            if plan_obj.method == "native"
            else f"低分辨率生成后超分（{plan_obj.gen_width}x{plan_obj.gen_height} → "
                 f"{plan_obj.out_width}x{plan_obj.out_height}）"
        ),
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# 分辨率验收",
        "",
        f"- 档位：{plan_obj.profile}　画幅：{plan_obj.aspect}",
        f"- 方式：**{data['declared']}**",
        f"- 生成尺寸：{plan_obj.gen_width}x{plan_obj.gen_height}",
        f"- 输出尺寸：{dst_info.get('width')}x{dst_info.get('height')}",
        f"- 缩放倍数：{plan_obj.scale}x",
        f"- 帧率：{dst_info.get('fps')} fps　时长：{dst_info.get('duration')}s",
        f"- 体积：{src_info.get('size_mb')} MB → {dst_info.get('size_mb')} MB",
        f"- 锐度比（超分后/前）：{metrics.get('sharpness_ratio_mean')}"
        f"　结论：{metrics.get('verdict')}",
        "",
        "## 说明",
        "",
        f"- {plan_obj.note}",
        f"- {metrics.get('note', '')}",
        "- 本机无任何超分模型权重，`tela --upscaler` 不可用；"
        "1080P 由 ffmpeg lanczos + unsharp 重采样得到，**不是模型原生 1080P**。",
    ]
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 能力探针


def probe_native_resolution(
    width: int,
    height: int,
    *,
    tela_bin: str = "",
    checkpoint: str = "",
    steps: int = 1,
    out_dir: Path | None = None,
    timeout_s: int = 900,
) -> dict:
    """实测能否在给定分辨率原生出图（真实推理，不是估算）。

    用 5 帧（tela 最小合法帧数）+ 1 步采样，只验证显存与可跑通性。
    """
    import os
    import time

    bin_path = tela_bin or os.environ.get("STORYVISION_TELA_BIN") or str(
        Path.home() / ".local" / "bin" / "tela"
    )
    out_dir = out_dir or Path("./artifacts/probe")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"probe_{width}x{height}.png"
    ckpt = checkpoint or "minimax_h3_fl2va_pruned_int8_convrot.safetensors"

    env = os.environ.copy()
    lib = str(Path.home() / ".local" / "lib" / "tela" / "lib")
    if Path(lib).is_dir():
        env["LD_LIBRARY_PATH"] = lib + ":" + env.get("LD_LIBRARY_PATH", "")

    cmd = [
        bin_path, "render", "--checkpoint", ckpt,
        "--quant", "dit=int8", "--quant", "text=int8",
        "--vram-budget", "7gb", "--sampler", "piflow",
        "--steps", str(steps), "--shift", "12/3", "--spark", "on",
        "--width", str(width), "--height", str(height),
        "--frames", "5", "--cfg", "1.0", "--audio", "none",
        "--seed", "42", "--prompt", "a quiet room at night, cinematic film still",
        "-o", str(out),
    ]
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                           timeout=timeout_s, env=env)
    except subprocess.TimeoutExpired:
        return {"size": f"{width}x{height}", "ok": False,
                "error": f"超时 {timeout_s}s", "elapsed_s": round(time.monotonic() - t0, 1)}
    elapsed = round(time.monotonic() - t0, 1)
    log = (p.stdout or "") + (p.stderr or "")
    m = re.search(r"peak_vram=([\d.]+)GiB", log)
    ok = p.returncode == 0 and out.exists() and out.stat().st_size > 10_000
    return {
        "size": f"{width}x{height}",
        "ok": ok,
        "elapsed_s": elapsed,
        "peak_vram_gib": float(m.group(1)) if m else None,
        "output": str(out) if ok else None,
        "error": None if ok else log[-1200:],
    }
