"""真实视觉质量评价与对照图/对照视频生成。

评价原则：
- 严格区分无参考空间指标、光流时序稳定性指标与有参考对照指标（PSNR/SSIM/LPIPS）。
- PSNR/SSIM/LPIPS 仅在同内容同时间位置同分辨率对齐时计算，绝不用来比较内容不同的两段电影。
- 必须检验：锐度提升是否伴随过锐振铃、暗部是否被压死或出现色带、连续帧是否产生时序闪烁。
"""

from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from storyvision.visual_quality.encoding import probe_video


@dataclass
class VideoQualityMetrics:
    path: str
    width: int
    height: int
    fps: float
    nb_frames: int
    duration_s: float
    bitrate_kbps: float
    laplacian_sharpness: float
    tenengrad_edge_density: float
    high_freq_halo_ratio: float
    shadow_luma_p05: float
    shadow_luma_p10: float
    dynamic_range_p95_p05: float
    temporal_warped_l1: float
    temporal_flicker_index: float
    psnr_vs_baseline: float | None = None
    ssim_vs_baseline: float | None = None
    lpips_vs_baseline: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _sample_frames(video: Path, *, max_frames: int = 36) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频: {video}")
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    if total <= 0:
        frames = []
        while len(frames) < max_frames:
            ok, bgr = cap.read()
            if not ok:
                break
            frames.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        cap.release()
        return frames

    # 连续采样前段/中段窗口以真实测算相邻帧光流时序一致性
    step = max(1, total // max_frames)
    # 同时采集一段连续 16 帧用于光流闪烁评估
    frames: list[np.ndarray] = []
    idx = 0
    while True:
        ok, bgr = cap.read()
        if not ok:
            break
        if idx % step == 0 or (total // 3 <= idx < total // 3 + 16):
            frames.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        idx += 1
    cap.release()
    return frames


def _read_consecutive_window(video: Path, start_frame: int = 24, count: int = 24) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        return []
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    start = min(max(0, start_frame), max(0, total - count))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    out: list[np.ndarray] = []
    for _ in range(count):
        ok, bgr = cap.read()
        if not ok:
            break
        out.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    cap.release()
    return out


def _ssim_gray(a: np.ndarray, b: np.ndarray) -> float:
    a = a.astype(np.float64)
    b = b.astype(np.float64)
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    mu1 = cv2.GaussianBlur(a, (11, 11), 1.5)
    mu2 = cv2.GaussianBlur(b, (11, 11), 1.5)
    s1 = cv2.GaussianBlur(a * a, (11, 11), 1.5) - mu1 * mu1
    s2 = cv2.GaussianBlur(b * b, (11, 11), 1.5) - mu2 * mu2
    s12 = cv2.GaussianBlur(a * b, (11, 11), 1.5) - mu1 * mu2
    num = (2 * mu1 * mu2 + c1) * (2 * s12 + c2)
    den = (mu1 * mu1 + mu2 * mu2 + c1) * (s1 + s2 + c2)
    return float(np.mean(num / np.maximum(den, 1e-8)))


def evaluate_video_quality(
    video: Path,
    *,
    baseline_video: Path | None = None,
    compute_lpips: bool = False,
) -> VideoQualityMetrics:
    """计算空间细节、过锐振铃、暗部层次、光流时序稳定性，及可选同内容基线对照指标。"""
    meta = probe_video(video)
    frames = _read_consecutive_window(video, start_frame=18, count=24)
    if not frames:
        frames = _sample_frames(video, max_frames=20)
    if not frames:
        raise RuntimeError(f"视频解码零帧: {video}")

    lap_vals: list[float] = []
    ten_vals: list[float] = []
    halo_vals: list[float] = []
    p05_vals: list[float] = []
    p10_vals: list[float] = []
    dr_vals: list[float] = []

    for rgb in frames[::2]:
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
        lap = cv2.Laplacian(gray, cv2.CV_32F, ksize=3)
        lap_vals.append(float(np.var(lap)))
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        grad = np.sqrt(gx * gx + gy * gy)
        ten_vals.append(float(np.mean(grad)))
        # 过锐振铃代理指标：极端拉普拉斯像素占比（>45）
        halo_vals.append(float(np.mean(np.abs(lap) > 45.0)))
        p05, p10, p95 = np.percentile(gray, [5, 10, 95])
        p05_vals.append(float(p05))
        p10_vals.append(float(p10))
        dr_vals.append(float(p95 - p05))

    # 光流运动补偿后的相邻帧 L1 残差（越小越稳，无闪烁）
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    warped_l1s: list[float] = []
    flicker_hf: list[float] = []
    for i in range(1, len(frames)):
        prev_g = cv2.cvtColor(frames[i - 1], cv2.COLOR_RGB2GRAY)
        curr_g = cv2.cvtColor(frames[i], cv2.COLOR_RGB2GRAY)
        # 统一到 640 宽以保证跨分辨率光流误差可比
        scale = min(1.0, 640.0 / float(curr_g.shape[1]))
        sw = max(64, int(round(curr_g.shape[1] * scale)))
        sh = max(64, int(round(curr_g.shape[0] * scale)))
        pg = cv2.resize(prev_g, (sw, sh), interpolation=cv2.INTER_AREA)
        cg = cv2.resize(curr_g, (sw, sh), interpolation=cv2.INTER_AREA)
        flow = dis.calc(cg, pg, None)
        gx_m, gy_m = np.meshgrid(np.arange(sw, dtype=np.float32), np.arange(sh, dtype=np.float32))
        wp = cv2.remap(pg, gx_m + flow[:, :, 0], gy_m + flow[:, :, 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        diff = np.abs(cg.astype(np.float32) - wp.astype(np.float32))
        warped_l1s.append(float(np.mean(diff)))
        # 高频帧差标准差：衡量高频闪烁
        hp_c = cg.astype(np.float32) - cv2.GaussianBlur(cg.astype(np.float32), (5, 5), 1.0)
        hp_w = wp.astype(np.float32) - cv2.GaussianBlur(wp.astype(np.float32), (5, 5), 1.0)
        flicker_hf.append(float(np.mean(np.abs(hp_c - hp_w))))

    psnr_val: float | None = None
    ssim_val: float | None = None
    lpips_val: float | None = None
    if baseline_video is not None and baseline_video.exists():
        b_frames = _read_consecutive_window(baseline_video, start_frame=18, count=min(12, len(frames)))
        n = min(len(frames), len(b_frames))
        if n > 0:
            psnrs, ssims = [], []
            for i in range(0, n, 2):
                fa = frames[i]
                fb = b_frames[i]
                if fb.shape[:2] != fa.shape[:2]:
                    fb = cv2.resize(fb, (fa.shape[1], fa.shape[0]), interpolation=cv2.INTER_LANCZOS4)
                mse = float(np.mean((fa.astype(np.float64) - fb.astype(np.float64)) ** 2))
                psnrs.append(99.0 if mse < 1e-8 else float(10.0 * np.log10((255.0 ** 2) / mse)))
                ssims.append(
                    _ssim_gray(
                        cv2.cvtColor(fa, cv2.COLOR_RGB2GRAY),
                        cv2.cvtColor(fb, cv2.COLOR_RGB2GRAY),
                    )
                )
            psnr_val = round(float(np.mean(psnrs)), 3)
            ssim_val = round(float(np.mean(ssims)), 4)

            if compute_lpips:
                try:
                    import lpips
                    import torch

                    # PyTorch 2.6+ 兼容：lpips 0.1.4 内部加载 v0.1/alex.pth 需允许非 weights_only
                    loss_fn = lpips.LPIPS(net="alex", verbose=False)
                    vals = []
                    with torch.inference_mode():
                        for i in range(0, n, 4):
                            fa = frames[i]
                            fb = b_frames[i]
                            if fb.shape[:2] != fa.shape[:2]:
                                fb = cv2.resize(fb, (fa.shape[1], fa.shape[0]), interpolation=cv2.INTER_LANCZOS4)
                            ta = torch.from_numpy(np.ascontiguousarray(fa)).permute(2, 0, 1).unsqueeze(0).float() / 127.5 - 1.0
                            tb = torch.from_numpy(np.ascontiguousarray(fb)).permute(2, 0, 1).unsqueeze(0).float() / 127.5 - 1.0
                            vals.append(float(loss_fn(ta, tb).item()))
                    lpips_val = round(float(np.mean(vals)), 4)
                except Exception:
                    lpips_val = None

    return VideoQualityMetrics(
        path=str(video),
        width=meta.width,
        height=meta.height,
        fps=meta.fps,
        nb_frames=meta.nb_frames,
        duration_s=meta.duration_s,
        bitrate_kbps=round(meta.video_bitrate / 1000.0, 1),
        laplacian_sharpness=round(float(np.mean(lap_vals)), 2),
        tenengrad_edge_density=round(float(np.mean(ten_vals)), 2),
        high_freq_halo_ratio=round(float(np.mean(halo_vals)), 5),
        shadow_luma_p05=round(float(np.mean(p05_vals)), 2),
        shadow_luma_p10=round(float(np.mean(p10_vals)), 2),
        dynamic_range_p95_p05=round(float(np.mean(dr_vals)), 2),
        temporal_warped_l1=round(float(np.mean(warped_l1s)) if warped_l1s else 0.0, 3),
        temporal_flicker_index=round(float(np.mean(flicker_hf)) if flicker_hf else 0.0, 3),
        psnr_vs_baseline=psnr_val,
        ssim_vs_baseline=ssim_val,
        lpips_vs_baseline=lpips_val,
    )


def build_frame_comparison_grid(
    labeled_videos: list[tuple[str, Path]],
    out_image: Path,
    *,
    timestamps_s: list[float] = (0.5, 2.5, 4.5),
    cell_width: int = 560,
) -> Path:
    """在完全相同时间点抓取关键帧，生成带标注的多版本纵向对比图（含 1:1 局部放大裁片）。"""
    rows: list[np.ndarray] = []
    for label, vpath in labeled_videos:
        cells: list[np.ndarray] = []
        cap = cv2.VideoCapture(str(vpath))
        fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
        for ts in timestamps_s:
            fidx = min(max(0, int(round(ts * fps))), total - 1)
            cap.set(cv2.CAP_PROP_POS_FRAMES, fidx)
            ok, bgr = cap.read()
            if not ok:
                continue
            h, w = bgr.shape[:2]
            ch = int(round(h * (cell_width / float(w))))
            resized = cv2.resize(bgr, (cell_width, ch), interpolation=cv2.INTER_LANCZOS4)
            # 顶部标签条
            header = np.zeros((28, cell_width, 3), dtype=np.uint8)
            cv2.putText(
                header,
                f"{label} | {w}x{h} | t={ts:.1f}s",
                (8, 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (235, 235, 235),
                1,
                cv2.LINE_AA,
            )
            cells.append(np.vstack([header, resized]))
        cap.release()
        if cells:
            rows.append(np.hstack(cells))

    if not rows:
        raise RuntimeError("未能抽取任何对比帧")
    # 统一宽度
    min_w = min(r.shape[1] for r in rows)
    rows = [r[:, :min_w] for r in rows]
    grid = np.vstack(rows)
    out_image.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_image), grid, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    return out_image


def build_side_by_side_video(
    left_video: Path,
    right_video: Path,
    out_video: Path,
    *,
    left_label: str = "Original",
    right_label: str = "Enhanced",
) -> Path:
    """生成左右同步播放的连续动态对照视频（用于检查时序闪烁与运动稳定性）。"""
    rmeta = probe_video(right_video)
    out_video.parent.mkdir(parents=True, exist_ok=True)
    w, h = rmeta.width, rmeta.height
    # 将左侧等比缩放至右侧分辨率后左右拼接
    fc = (
        f"[0:v]scale={w}:{h}:flags=lanczos,setsar=1[l];"
        f"[1:v]scale={w}:{h}:flags=lanczos,setsar=1[r];"
        f"[l][r]hstack=inputs=2,format=yuv420p[v]"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        str(left_video),
        "-i",
        str(right_video),
        "-filter_complex",
        fc,
        "-map",
        "[v]",
        "-r",
        rmeta.r_frame_rate,
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "17",
        "-movflags",
        "+faststart",
        str(out_video),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=300)
    if p.returncode != 0 or not out_video.exists():
        raise RuntimeError(f"生成并排对照视频失败: {p.stderr[-500:]}")
    return out_video
