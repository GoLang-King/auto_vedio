"""开源超分辨率模型注册表与 Spandrel 分块 FP16 GPU 推理引擎。

所有模型均为公开免登录、开源/商用友好权重，存放在独立缓存目录：
`/home/user/.cache/storyvision/visual_quality_models/`
绝不修改 `/home/user/.tela/models` 或 ComfyUI 原有权重目录。
"""

from __future__ import annotations

import os
import time
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

DEFAULT_MODEL_DIR = Path(
    os.environ.get(
        "STORYVISION_VQ_MODELS",
        str(Path.home() / ".cache" / "storyvision" / "visual_quality_models"),
    )
)


@dataclass(frozen=True)
class ModelSpec:
    name: str
    filename: str
    scale: int
    arch_family: str
    license: str
    url: str
    wdn_companion: str | None = None  # 若支持去噪强度插值，指向对应 wdn 模型名
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


MODEL_REGISTRY: dict[str, ModelSpec] = {
    "RealESRGAN_x2plus": ModelSpec(
        name="RealESRGAN_x2plus",
        filename="RealESRGAN_x2plus.pth",
        scale=2,
        arch_family="RRDBNet",
        license="BSD-3-Clause",
        url="https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.1/RealESRGAN_x2plus.pth",
        notes="原生 2x 通用写实超分，640x352→1280x704 恰好 2x，避免 4x 过拟合高频伪影。",
    ),
    "RealESRGAN_x4plus": ModelSpec(
        name="RealESRGAN_x4plus",
        filename="RealESRGAN_x4plus.pth",
        scale=4,
        arch_family="RRDBNet",
        license="BSD-3-Clause",
        url="https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
        notes="经典 4x 通用写实超分，细节重建强但偏锐，适合做对照或 1080p 写实场景。",
    ),
    "realesr-general-x4v3": ModelSpec(
        name="realesr-general-x4v3",
        filename="realesr-general-x4v3.pth",
        scale=4,
        arch_family="SRVGGNetCompact",
        license="BSD-3-Clause",
        url="https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
        wdn_companion="realesr-general-wdn-x4v3",
        notes="轻量高速通用模型，支持与 wdn 权重线性插值控制去噪与自然质感（文艺电影首选）。",
    ),
    "realesr-general-wdn-x4v3": ModelSpec(
        name="realesr-general-wdn-x4v3",
        filename="realesr-general-wdn-x4v3.pth",
        scale=4,
        arch_family="SRVGGNetCompact",
        license="BSD-3-Clause",
        url="https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-wdn-x4v3.pth",
        notes="realesr-general-x4v3 强去噪伴生权重，用于权重插值。",
    ),
    "realesr-animevideov3": ModelSpec(
        name="realesr-animevideov3",
        filename="realesr-animevideov3.pth",
        scale=4,
        arch_family="SRVGGNetCompact",
        license="BSD-3-Clause",
        url="https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-animevideov3.pth",
        notes="专为二维动画视频设计的轻量 4x 模型，线条干净、时序闪烁显著低于静态图像模型。",
    ),
    "RealESRGAN_x4plus_anime_6B": ModelSpec(
        name="RealESRGAN_x4plus_anime_6B",
        filename="RealESRGAN_x4plus_anime_6B.pth",
        scale=4,
        arch_family="RRDBNet-6B",
        license="BSD-3-Clause",
        url="https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth",
        notes="6-block 动画专用 RRDBNet，线条锐利但需注意手绘色块平滑风险。",
    ),
    "RealCUGAN_up2x_conservative": ModelSpec(
        name="RealCUGAN_up2x_conservative",
        filename="RealCUGAN_up2x_conservative.pth",
        scale=2,
        arch_family="RealCUGAN",
        license="MIT",
        url="https://github.com/TNTwise/real-video-enhancer-models/releases/download/models/up2x-latest-conservative.pth",
        notes="bilibili/ailab Real-CUGAN 2x conservative，最大程度保留二维手绘线条与纸面笔触。",
    ),
    "SwinIR_M_x4_GAN": ModelSpec(
        name="SwinIR_M_x4_GAN",
        filename="SwinIR_M_x4_GAN.pth",
        scale=4,
        arch_family="SwinIR",
        license="Apache-2.0",
        url="https://github.com/JingyunLiang/SwinIR/releases/download/v0.0/003_realSR_BSRGAN_DFO_s64w8_SwinIR-M_x4_GAN.pth",
        notes="Transformer 架构真实世界超分，适合作为对照评测（8GB 下需小分块）。",
    ),
}


def ensure_model_file(name: str, *, model_dir: Path | None = None, auto_download: bool = True) -> Path:
    if name not in MODEL_REGISTRY:
        raise ValueError(f"未注册的超分模型: {name}，可选: {list(MODEL_REGISTRY)}")
    spec = MODEL_REGISTRY[name]
    root = Path(model_dir) if model_dir else DEFAULT_MODEL_DIR
    root.mkdir(parents=True, exist_ok=True)
    path = root / spec.filename
    if path.exists() and path.stat().st_size > 100_000:
        return path
    if not auto_download:
        raise FileNotFoundError(f"模型文件不存在且禁用了自动下载: {path}")

    proxy_url = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    handlers = [urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})] if proxy_url else []
    opener = urllib.request.build_opener(*handlers)
    tmp = path.with_suffix(".pth.tmp")
    req = urllib.request.Request(spec.url, headers={"User-Agent": "StoryVision-VQ/1.0"})
    with opener.open(req, timeout=180) as resp, open(tmp, "wb") as f:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
    tmp.replace(path)
    return path


class SpandrelUpscaler:
    """基于 Spandrel + PyTorch FP16 的分块超分推理器（低显存安全）。"""

    def __init__(
        self,
        model_name: str,
        *,
        model_dir: Path | None = None,
        device: str = "auto",
        fp16: bool = True,
        tile_size: int = 256,
        tile_overlap: int = 16,
        denoise_weight: float | None = None,
    ):
        import spandrel
        import torch

        self.torch = torch
        self.model_name = model_name
        self.spec = MODEL_REGISTRY[model_name]
        self.tile_size = max(64, int(tile_size))
        self.tile_overlap = max(8, int(tile_overlap))
        self.denoise_weight = denoise_weight

        if device == "auto":
            self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        else:
            self.device = torch.device(device)
        self.use_fp16 = bool(fp16 and self.device.type == "cuda")

        weights_path = ensure_model_file(model_name, model_dir=model_dir)
        try:
            state = torch.load(str(weights_path), map_location="cpu", weights_only=True)
        except Exception:
            state = torch.load(str(weights_path), map_location="cpu", weights_only=False)

        # 若为 realesr-general-x4v3 且指定了 denoise_weight (0..1)，执行官方权重插值
        if (
            self.spec.wdn_companion
            and denoise_weight is not None
            and 0.0 <= float(denoise_weight) < 1.0
        ):
            wdn_path = ensure_model_file(self.spec.wdn_companion, model_dir=model_dir)
            wdn_state = torch.load(str(wdn_path), map_location="cpu", weights_only=True)
            s_a = state.get("params", state)
            s_b = wdn_state.get("params", wdn_state)
            w = float(denoise_weight)
            blended = {}
            for k, v in s_a.items():
                if k in s_b and hasattr(v, "dtype") and v.is_floating_point():
                    blended[k] = w * v + (1.0 - w) * s_b[k]
                else:
                    blended[k] = v
            state = {"params": blended} if "params" in state else blended

        loader = spandrel.ModelLoader(device=self.device)
        self.descriptor = loader.load_from_state_dict(state)
        self.scale = int(self.descriptor.scale)
        self.model = self.descriptor.model.eval().to(self.device)
        if self.use_fp16 and self.descriptor.supports_half:
            self.model = self.model.half()
        else:
            self.use_fp16 = False

        self.peak_vram_mb: float = 0.0
        if self.device.type == "cuda":
            torch.cuda.reset_peak_memory_stats(self.device)

    def upscale_rgb(self, img_rgb: np.ndarray) -> np.ndarray:
        """输入 uint8 RGB (H, W, 3)，返回超分后的 uint8 RGB (H*s, W*s, 3)。"""
        torch = self.torch
        h, w, _ = img_rgb.shape
        scale = self.scale

        # 转为 [1, 3, H, W] float32/fp16
        ten = torch.from_numpy(np.ascontiguousarray(img_rgb)).permute(2, 0, 1).unsqueeze(0)
        ten = ten.to(self.device, non_blocking=True).float().div_(255.0)
        if self.use_fp16:
            ten = ten.half()

        with torch.inference_mode():
            if h <= self.tile_size and w <= self.tile_size:
                out = self._forward_padded(ten)
            else:
                out = self._forward_tiled(ten)
            out = out.squeeze(0).float().clamp(0.0, 1.0).mul(255.0).round().byte()

        if self.device.type == "cuda":
            peak = torch.cuda.max_memory_allocated(self.device) / (1024.0 * 1024.0)
            self.peak_vram_mb = max(self.peak_vram_mb, peak)

        return out.permute(1, 2, 0).cpu().numpy()

    def _forward_padded(self, x: Any) -> Any:
        # SwinIR 等窗口模型需要输入宽高为 8 的倍数
        torch = self.torch
        _, _, h, w = x.shape
        mod = 8
        pad_h = (mod - h % mod) % mod
        pad_w = (mod - w % mod) % mod
        if pad_h or pad_w:
            x = torch.nn.functional.pad(x, (0, pad_w, 0, pad_h), mode="reflect")
        y = self.model(x)
        if pad_h or pad_w:
            y = y[:, :, : h * self.scale, : w * self.scale]
        return y

    def _forward_tiled(self, x: Any) -> Any:
        torch = self.torch
        _, c, h, w = x.shape
        tile = self.tile_size
        overlap = self.tile_overlap
        scale = self.scale

        out = torch.zeros((1, c, h * scale, w * scale), dtype=torch.float32, device=self.device)
        weight = torch.zeros((1, 1, h * scale, w * scale), dtype=torch.float32, device=self.device)

        stride = max(32, tile - overlap * 2)
        ys = list(range(0, max(1, h - tile + 1), stride))
        if not ys or ys[-1] + tile < h:
            ys.append(max(0, h - tile))
        xs = list(range(0, max(1, w - tile + 1), stride))
        if not xs or xs[-1] + tile < w:
            xs.append(max(0, w - tile))

        for y0 in ys:
            y1 = min(h, y0 + tile)
            for x0 in xs:
                x1 = min(w, x0 + tile)
                patch = x[:, :, y0:y1, x0:x1]
                pred = self._forward_padded(patch).float()
                ph, pw = pred.shape[2], pred.shape[3]
                # 线性羽化权重，消除分块接缝
                wy = torch.ones(ph, dtype=torch.float32, device=self.device)
                wx = torch.ones(pw, dtype=torch.float32, device=self.device)
                ov_s = min(overlap * scale, ph // 4, pw // 4)
                if ov_s > 1:
                    ramp = torch.linspace(0.0, 1.0, ov_s, device=self.device)
                    if y0 > 0:
                        wy[:ov_s] = ramp
                    if y1 < h:
                        wy[-ov_s:] = torch.flip(ramp, dims=[0])
                    if x0 > 0:
                        wx[:ov_s] = ramp
                    if x1 < w:
                        wx[-ov_s:] = torch.flip(ramp, dims=[0])
                w2d = (wy[:, None] * wx[None, :]).unsqueeze(0).unsqueeze(0)
                out[:, :, y0 * scale : y1 * scale, x0 * scale : x1 * scale] += pred * w2d
                weight[:, :, y0 * scale : y1 * scale, x0 * scale : x1 * scale] += w2d

        return out / weight.clamp_min_(1e-6)

    def close(self) -> None:
        try:
            del self.model
            if self.device.type == "cuda":
                self.torch.cuda.empty_cache()
        except Exception:
            pass
