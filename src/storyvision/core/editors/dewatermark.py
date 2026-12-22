"""视频素材去水印管线（供 AI 自动剪辑在拼装前自动清理平台台标与角标水印）。

策略：
1. 多帧采样分析四角水印热区（左上/右上/左下/右下），识别静态高边缘台标；
2. 结合平台先验（抖音/B站/影视采集源）确定需清理角区；
3. 使用 FFmpeg `delogo` 边缘像素修复，对抖音等动态浮动角标额外应用 4% 安全微裁边，
   在不损伤主体构图的前提下清除边角水印。
"""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
from typing import Any

import numpy as np

from storyvision.core.editors import assemble as ed

_CORNERS = ("tl", "tr", "bl", "br")


def _corner_box(corner: str, w: int, h: int) -> tuple[int, int, int, int]:
    """返回安全的 delogo (x, y, bw, bh)，确保留出 2px 边界不触发 FFmpeg 越界错误。"""
    bw = max(24, min(int(w * 0.20), w - 12))
    bh = max(16, min(int(h * 0.085), h - 12))
    pad = max(2, min(6, min(w, h) // 60))
    if corner == "tl":
        x, y = pad, pad
    elif corner == "tr":
        x, y = w - bw - pad, pad
    elif corner == "bl":
        x, y = pad, h - bh - pad
    else:
        x, y = w - bw - pad, h - bh - pad
    x = max(2, min(x, w - bw - 2))
    y = max(2, min(y, h - bh - 2))
    return x, y, bw, bh


def detect_watermark_regions(video: Path, width: int, height: int, duration: float) -> list[str]:
    """抽样多帧计算四角区域的时间稳定性与空间边缘强度，定位静态水印角区。"""
    if width < 160 or height < 120 or duration < 0.8:
        return []
    sw, sh = 160, max(90, int(round(160 * height / max(1, width))) // 2 * 2)
    stamps = [round(duration * frac, 2) for frac in (0.12, 0.32, 0.52, 0.72, 0.88)]
    frames: list[np.ndarray] = []
    for t in stamps:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-ss", str(t), "-i", str(video),
             "-frames:v", "1", "-vf", f"scale={sw}:{sh}", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
            capture_output=True, timeout=15,
        )
        if proc.returncode == 0 and len(proc.stdout) == sw * sh:
            frames.append(np.frombuffer(proc.stdout, dtype=np.uint8).reshape(sh, sw).astype(np.float32))
    if len(frames) < 2:
        return []
    stack = np.stack(frames, axis=0)
    mean_img = stack.mean(axis=0)
    std_img = stack.std(axis=0)
    # 空间梯度（边缘强度）
    gx = np.abs(np.diff(mean_img, axis=1, prepend=mean_img[:, :1]))
    gy = np.abs(np.diff(mean_img, axis=0, prepend=mean_img[:1, :]))
    grad = gx + gy

    # 中心区域作为基准对照，判断画面本身是否是完全静止画面
    center_std = float(std_img[sh // 4: 3 * sh // 4, sw // 4: 3 * sw // 4].mean())
    bw, bh = max(16, int(sw * 0.22)), max(10, int(sh * 0.11))
    slices = {
        "tl": (slice(0, bh), slice(0, bw)),
        "tr": (slice(0, bh), slice(sw - bw, sw)),
        "bl": (slice(sh - bh, sh), slice(0, bw)),
        "br": (slice(sh - bh, sh), slice(sw - bw, sw)),
    }
    hits: list[str] = []
    for name, (ys, xs) in slices.items():
        c_grad = float(grad[ys, xs].mean())
        c_std = float(std_img[ys, xs].mean())
        high_edge_ratio = float((grad[ys, xs] > 28.0).mean())
        # 存在明显局部文字/图标边缘且相对画面中心更静止（或即使静态镜头也有强角标边缘）
        if high_edge_ratio >= 0.06 and c_grad >= 10.0 and (center_std < 3.0 or c_std <= max(12.0, center_std * 0.85)):
            hits.append(name)
    return hits


def dewatermark_video(
    src: Path,
    dst: Path,
    *,
    platform: str = "",
    force_edge_clean: bool = False,
) -> dict[str, Any]:
    """对视频执行去水印处理并写入 dst；异常时安全回退原文件并如实记录。"""
    src = Path(src)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    streams = ed.probe_streams(src)
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not vstream:
        shutil.copy2(src, dst)
        return {"applied": False, "regions": [], "edge_crop": False, "reason": "no_video_stream"}
    w = int(vstream.get("width") or 0)
    h = int(vstream.get("height") or 0)
    dur = ed.probe_duration(src)
    if w < 160 or h < 120:
        shutil.copy2(src, dst)
        return {"applied": False, "regions": [], "edge_crop": False, "reason": "too_small"}

    detected = detect_watermark_regions(src, w, h, dur)
    plat = (platform or "").lower()
    regions = list(detected)
    edge_crop = False
    if "douyin" in plat or "tiktok" in plat:
        # 抖音常在左上与右下动态切换角标，叠加双角 delogo + 4% 安全微裁边
        for c in ("tl", "br"):
            if c not in regions:
                regions.append(c)
        edge_crop = True
    elif "bilibili" in plat or "movie" in plat or "cms" in plat or "libretv" in plat or "platform" in plat:
        # B 站与采集站常见右上角台标/网址角标
        if "tr" not in regions:
            regions.append("tr")
        edge_crop = force_edge_clean or bool(detected)
    elif force_edge_clean and not regions:
        # 外部检索素材未检出明显静态角标时，仍清理常见右上角与轻微边缘
        regions = ["tr"]
        edge_crop = True

    if not regions and not edge_crop:
        shutil.copy2(src, dst)
        return {"applied": False, "regions": [], "edge_crop": False, "reason": "clean"}

    vf_parts: list[str] = []
    for corner in regions[:4]:
        if corner not in _CORNERS:
            continue
        x, y, bw, bh = _corner_box(corner, w, h)
        vf_parts.append(f"delogo=x={x}:y={y}:w={bw}:h={bh}:show=0")
    if edge_crop:
        cw = max(120, (int(w * 0.96) // 2) * 2)
        ch = max(120, (int(h * 0.96) // 2) * 2)
        vf_parts.append(f"crop={cw}:{ch}:(iw-{cw})/2:(ih-{ch})/2,scale={w}:{h}:flags=lanczos")

    vf = ",".join(vf_parts)
    tmp = dst.with_suffix(".dw.mp4")
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-nostdin", "-v", "error",
        "-i", str(src), "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
    ]
    if has_audio:
        cmd.extend(["-c:a", "copy"])
    else:
        cmd.append("-an")
    cmd.extend(["-movflags", "+faststart", str(tmp)])
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=180)
    if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size < 1024:
        tmp.unlink(missing_ok=True)
        shutil.copy2(src, dst)
        return {
            "applied": False, "regions": regions, "edge_crop": edge_crop,
            "reason": f"ffmpeg_fallback:{proc.stderr.strip()[:120]}",
        }
    tmp.replace(dst)
    return {
        "applied": True,
        "detected": detected,
        "regions": regions,
        "edge_crop": edge_crop,
        "method": "delogo+edge_crop" if edge_crop else "delogo",
    }
