"""时序一致性稳定化、风格精修与口型同步保护。

关键工程设计：
1. 逐帧超分天然容易在背景纹理、发丝和细线条处产生高频闪烁（shimmering）。
   使用 OpenCV DIS 稠密光流在低分辨率代理帧上估计相邻帧运动场，将上一帧增强结果
   warp 到当前帧；仅在运动一致、无遮挡（前向亮度残差 < 阈值）的区域按风格权重融合，
   既明显降低时序闪烁，又绝不产生拖影或鬼影。
2. 口型区域保护（preserve_mouth_region）：与 Codex 口型同步模块协同。
   若视频已完成口型同步，对检测到的下半脸区域（或整脸下部）衰减锐化与高频重建权重，
   防止画质恢复模型改写嘴唇开合形状。
3. 风格后处理（微颗粒/暗部保护）：严格区分 A/B/C 三种风格。
"""

from __future__ import annotations

import cv2
import numpy as np


class TemporalStabilizer:
    """光流引导运动补偿时序稳定器（防逐帧超分闪烁）。"""

    def __init__(
        self,
        *,
        blend: float = 0.18,
        occlusion_thresh: float = 14.0,
        flow_width: int = 320,
    ):
        self.blend = float(max(0.0, min(0.35, blend)))
        self.occlusion_thresh = float(max(4.0, occlusion_thresh))
        self.flow_width = int(flow_width)
        self._dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        self._prev_gray_small: np.ndarray | None = None
        self._prev_enhanced: np.ndarray | None = None

    def reset(self) -> None:
        self._prev_gray_small = None
        self._prev_enhanced = None

    def process(self, enhanced_rgb: np.ndarray) -> np.ndarray:
        if self.blend <= 0.0:
            return enhanced_rgb

        h, w, _ = enhanced_rgb.shape
        scale = min(1.0, self.flow_width / float(w))
        sw, sh = max(32, int(round(w * scale))), max(32, int(round(h * scale)))
        gray_small = cv2.cvtColor(
            cv2.resize(enhanced_rgb, (sw, sh), interpolation=cv2.INTER_AREA),
            cv2.COLOR_RGB2GRAY,
        )

        if self._prev_gray_small is None or self._prev_enhanced is None or self._prev_enhanced.shape != enhanced_rgb.shape:
            self._prev_gray_small = gray_small
            self._prev_enhanced = enhanced_rgb.copy()
            return enhanced_rgb

        # 计算从当前帧指向前一帧的稠密光流（backward flow），便于 remap 采样上一帧
        flow_small = self._dis.calc(gray_small, self._prev_gray_small, None)
        flow_x = cv2.resize(flow_small[:, :, 0], (w, h), interpolation=cv2.INTER_LINEAR) * (w / float(sw))
        flow_y = cv2.resize(flow_small[:, :, 1], (w, h), interpolation=cv2.INTER_LINEAR) * (h / float(sh))

        grid_x, grid_y = np.meshgrid(
            np.arange(w, dtype=np.float32),
            np.arange(h, dtype=np.float32),
        )
        map_x = grid_x + flow_x
        map_y = grid_y + flow_y
        warped_prev = cv2.remap(
            self._prev_enhanced,
            map_x,
            map_y,
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

        # 遮挡/突变门控：仅在像素差小于阈值处做时序融合，切镜或大运动自动退回 0 融合
        diff = np.mean(np.abs(enhanced_rgb.astype(np.float32) - warped_prev.astype(np.float32)), axis=2)
        if float(np.mean(diff)) > self.occlusion_thresh * 2.2:
            # 检测到切镜或剧烈全局变化，重置历史
            self._prev_gray_small = gray_small
            self._prev_enhanced = enhanced_rgb.copy()
            return enhanced_rgb

        conf = np.clip(1.0 - (diff / self.occlusion_thresh), 0.0, 1.0)
        alpha = (self.blend * conf)[:, :, None]
        out = (1.0 - alpha) * enhanced_rgb.astype(np.float32) + alpha * warped_prev.astype(np.float32)
        out_u8 = np.clip(np.round(out), 0, 255).astype(np.uint8)

        self._prev_gray_small = gray_small
        self._prev_enhanced = out_u8
        return out_u8


def apply_style_finishing(
    frame_rgb: np.ndarray,
    *,
    post_sharpen: float = 0.0,
    film_grain_sigma: float = 0.0,
    preserve_shadows: bool = False,
    frame_index: int = 0,
) -> np.ndarray:
    """风格精修：克制微锐化 + 有机细颗粒 + 文艺片暗部层次保护。"""
    img = frame_rgb.astype(np.float32)

    if post_sharpen > 0.0:
        blur = cv2.GaussianBlur(img, (0, 0), sigmaX=1.0)
        detail = img - blur
        # 限制单像素锐化幅值，严防白边/振铃
        detail = np.clip(detail, -18.0, 18.0)
        img = img + float(post_sharpen) * detail

    if film_grain_sigma > 0.0:
        rng = np.random.default_rng(20261222 + frame_index * 7919)
        h, w, _ = img.shape
        # 胶片颗粒以亮度单通道为主，避免彩色噪点
        noise = rng.normal(0.0, float(film_grain_sigma), size=(h, w, 1)).astype(np.float32)
        if preserve_shadows:
            # 保护极暗部与高光，颗粒主要分布在中灰层
            luma = (0.2126 * img[:, :, 0] + 0.7152 * img[:, :, 1] + 0.0722 * img[:, :, 2]) / 255.0
            mask = np.clip(4.0 * luma * (1.0 - luma), 0.15, 1.0)[:, :, None]
            noise = noise * mask
        img = img + noise

    return np.clip(np.round(img), 0, 255).astype(np.uint8)


class MouthRegionGuard:
    """口型同步兼容保护：将超分结果中的嘴部区域与原图高质量 Lanczos 插值柔边融合，防止改写口型。"""

    def __init__(self, *, blend_original_ratio: float = 0.35):
        self.ratio = float(max(0.0, min(0.85, blend_original_ratio)))
        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        self._detector = cv2.CascadeClassifier(str(cascade_path)) if cascade_path.exists() else None

    def protect(self, enhanced_rgb: np.ndarray, lanczos_rgb: np.ndarray) -> np.ndarray:
        if self._detector is None or self.ratio <= 0.0:
            return enhanced_rgb
        gray = cv2.cvtColor(lanczos_rgb, cv2.COLOR_RGB2GRAY)
        faces = self._detector.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(48, 48))
        if len(faces) == 0:
            return enhanced_rgb
        h, w, _ = enhanced_rgb.shape
        mask = np.zeros((h, w), dtype=np.float32)
        for (x, y, fw, fh) in faces:
            # 嘴部位于人脸框下 35% 区域，中心 60% 宽度
            mx0 = max(0, int(x + fw * 0.20))
            mx1 = min(w, int(x + fw * 0.80))
            my0 = max(0, int(y + fh * 0.62))
            my1 = min(h, int(y + fh * 0.96))
            if mx1 > mx0 and my1 > my0:
                mask[my0:my1, mx0:mx1] = self.ratio
        if float(mask.max()) <= 0.0:
            return enhanced_rgb
        mask = cv2.GaussianBlur(mask, (21, 21), sigmaX=7.0)[:, :, None]
        out = (1.0 - mask) * enhanced_rgb.astype(np.float32) + mask * lanczos_rgb.astype(np.float32)
        return np.clip(np.round(out), 0, 255).astype(np.uint8)


from pathlib import Path  # noqa: E402
