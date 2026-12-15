"""tela 图像生成后端：复用已验证的 H3 INT8 权重做文生图。

实测（RTX 4060 Laptop 8GB）：
- 480x864 单张 23.7s（DiT 16.5s / encode 5.7s / decode 1.1s）
- peak_vram 5.93GiB
- `--ref <png>:prompt` 让参考图只进提示词编码器，用于角色一致性
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from storyvision.core.backends.image_base import ImageBackend, ImageRequest, ImageResult
from storyvision.plugins import registry

_PERF_RE = re.compile(r"peak_vram=([\d.]+)GiB")
_SEED_RE = re.compile(r"seed=(\d+)")


@registry.register("image_backend", "tela")
class TelaImageBackend(ImageBackend):
    name = "tela"
    supports_reference = True

    def __init__(
        self,
        tela_bin: str | None = None,
        models_dir: str | None = None,
        checkpoint: str | None = None,
        vram_budget: str = "7gb",
        timeout_s: int = 900,
    ):
        self.tela_bin = tela_bin or os.environ.get("STORYVISION_TELA_BIN") or self._find_tela()
        self.models_dir = models_dir or os.environ.get("TELA_MODELS")
        self.checkpoint = checkpoint or os.environ.get(
            "STORYVISION_TELA_CHECKPOINT",
            "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        )
        self.vram_budget = vram_budget
        self.timeout_s = timeout_s

    @staticmethod
    def _find_tela() -> str:
        """tela 约定在 ~/.local/bin，PATH 未必包含。"""
        for cand in (
            shutil.which("tela"),
            str(Path.home() / ".local" / "bin" / "tela"),
        ):
            if cand and Path(cand).exists():
                return cand
        return "tela"

    def health(self) -> bool:
        p = Path(self.tela_bin)
        return p.exists() and os.access(p, os.X_OK)

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        lib = str(Path.home() / ".local" / "lib" / "tela" / "lib")
        if Path(lib).is_dir():
            env["LD_LIBRARY_PATH"] = lib + ":" + env.get("LD_LIBRARY_PATH", "")
        return env

    def build_cmd(self, req: ImageRequest, out: Path) -> list[str]:
        cmd = [
            self.tela_bin, "render",
            "--checkpoint", self.checkpoint,
            "--quant", "dit=int8", "--quant", "text=int8",
            "--vram-budget", self.vram_budget,
            "--sampler", req.sampler,
            "--steps", str(req.steps),
            "--shift", req.shift,
            "--spark", "on",
            "--width", str(req.width), "--height", str(req.height),
            "--cfg", str(req.cfg),
            "--seed", str(req.seed if req.seed >= 0 else -1),
            "--prompt", req.prompt,
            "-o", str(out),
        ]
        if req.negative:
            cmd += ["--prompt-neg", req.negative]
        # 角色身份锚点：refmod 优先级最高（脸部一致性主力）
        refmods = req.extra.get("refmods") or []
        strength = req.extra.get("refmod_strength")
        for name in refmods:
            spec = f"{name}:{strength}" if strength is not None else str(name)
            cmd += ["--refmod", spec]
        for ref in req.refs:
            if Path(ref).exists():
                # :prompt 只入提示词编码器（省显存）；latent 模式让参考图进 VAE 潜空间
                if req.ref_mode == "prompt":
                    cmd += ["--ref", f"{ref}:prompt"]
                elif req.ref_mode == "latent":
                    cmd += ["--ref", str(ref)]
                else:
                    cmd += ["--ref", str(ref)]
        if self.models_dir:
            cmd += ["--models", self.models_dir]
        return cmd

    def generate(self, req: ImageRequest, out_dir: Path) -> ImageResult:
        if not self.health():
            return ImageResult(
                kind=req.kind, label=req.label,
                error=f"tela 不可执行: {self.tela_bin}",
            )
        out_dir.mkdir(parents=True, exist_ok=True)
        label = req.label or f"{req.kind}_{int(time.time())}"
        out = out_dir / f"{label}.png"
        if out.exists():
            # 幂等：已有产物直接复用，避免重复烧显卡
            return ImageResult(kind=req.kind, label=label, path=out, elapsed_s=0.0,
                               meta={"cached": True})

        cmd = self.build_cmd(req, out)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, errors="replace",
                timeout=req.extra.get("timeout_s", self.timeout_s), env=self._env(),
            )
        except subprocess.TimeoutExpired:
            return ImageResult(kind=req.kind, label=label, elapsed_s=time.monotonic() - t0,
                               error=f"超时 {self.timeout_s}s")
        elapsed = time.monotonic() - t0
        log = (proc.stdout or "") + (proc.stderr or "")

        if proc.returncode != 0 or not out.exists() or out.stat().st_size < 10_000:
            return ImageResult(kind=req.kind, label=label, elapsed_s=elapsed,
                               error=log[-2000:] or f"returncode={proc.returncode}")

        m = _PERF_RE.search(log)
        return ImageResult(
            kind=req.kind, label=label, path=out, elapsed_s=elapsed,
            peak_vram_mb=float(m.group(1)) * 1024 if m else None,
            seed=req.seed,
            meta={"cmd": " ".join(cmd)},
        )
