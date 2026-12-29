"""TelaBackend 实装：subprocess 调 `tela render`（CLI 单镜头路线）。

参数表以 tela 0.5.21 `tela render --help` 实测为准：
- 输出是 `-o`，不是 `--out`
- 模型根目录是 `--models`，不是 `--models-dir`
- 没有 `--duration`；时长由 `--frames N` 决定（24 fps，N 会被向上取整到 17k+5）
- pi-H3 1.5 走 `--dwd-adapter <file>`，且必须 `--cfg 1.0`、`--sampler piflow`
- `--checkpoint` 不做别名解析，必须是 `diffusion_models/` 下的真实文件名

上游升级只改 `_build_cmd()` 与 `resolve_checkpoint()` 两个函数。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from storyvision.core.backends.base import RenderRequest, RenderResult, VideoBackend
from storyvision.plugins import registry
from storyvision.plugins.tela_http import TelaHttpClient, TelaHttpError, file_to_data_uri

_VRAM_RE = re.compile(r"peak_vram=([\d.]+)GiB")

# tela 0.5.21 视频帧率；frames = 17k+5 序列，秒数向上取整到该序列
TELA_FPS = 24

# 默认 FL2VA INT8 检查点（tela 官方 DWD 示例所用，保留用于 A/B 对照与兼容）
DEFAULT_CHECKPOINT = "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
# 默认 pi-H3 1.5 2-step DWD adapter
DEFAULT_DWD_ADAPTER = "pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors"

# V11.4 指定新引擎：Tela 0.5.4 + MiniMax H3 Ref2VA INT4 + Pika H3 Flex Ref2VA V1
REF2VA_CHECKPOINT = "minimax-h3-ref2va-int4.safetensors"
REF2VA_LORA_SPEC = "pika_h3_flex_ref2va_v1_bf16.safetensors:1.0:branch"
REF2VA_TEXT_ENCODER = "qwen3vl_32b_minimax_h3_int4.safetensors"
REF2VA_VIDEO_VAE = "minimax_h3_video_vae_int8_convrot.safetensors"
REF2VA_AUDIO_VAE = "minimax_h3_audio_vae_fp32.safetensors"
REF2VA_DEFAULT_STEPS = 6


def local_service_profile(api_url: str = "http://127.0.0.1:8765") -> dict:
    """Read the local serve process arguments, never infer a loaded model from installed files."""
    from urllib.parse import urlsplit
    parsed = urlsplit(api_url)
    if parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        return {"verified": False, "reason": "remote service does not report its loaded profile"}
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = path.read_bytes().decode().strip("\0").split("\0")
        except (OSError, UnicodeError):
            continue
        if len(args) < 2 or Path(args[0]).name != "tela" or args[1] != "serve":
            continue
        values = {args[i]: args[i+1] for i in range(2, len(args)-1) if args[i].startswith("--")}
        listen = values.get("--listen", "")
        if listen and listen.rsplit(":",1)[-1] != str(parsed.port or 8765):
            continue
        return {"verified": True, "basis": "local /proc serve command line", "pid": int(path.parent.name),
                "checkpoint": values.get("--checkpoint"), "lora": values.get("--lora"),
                "steps": int(values["--steps"]) if values.get("--steps", "").isdigit() else None}
    return {"verified": False, "reason": "local serve process not identified"}


def ref2va_weights_status(models_dir: Path | str | None = None) -> dict[str, object]:
    """核验 V11.4 Ref2VA 全部必需权重是否存在且非 .part 残缺文件。"""
    base = Path(models_dir or os.environ.get("TELA_MODELS") or (Path.home() / ".tela" / "models"))
    required = {
        "dit": base / "diffusion_models" / REF2VA_CHECKPOINT,
        "lora": base / "loras" / "pika_h3_flex_ref2va_v1_bf16.safetensors",
        "text_encoder": base / "text_encoders" / REF2VA_TEXT_ENCODER,
        "video_vae": base / "vae" / REF2VA_VIDEO_VAE,
        "audio_vae": base / "vae" / REF2VA_AUDIO_VAE,
    }
    files: dict[str, dict[str, object]] = {}
    all_ready = True
    for key, p in required.items():
        exists = p.is_file() and p.stat().st_size > 1_000_000
        files[key] = {
            "path": str(p),
            "ready": exists,
            "size_bytes": p.stat().st_size if p.is_file() else 0,
        }
        if not exists:
            all_ready = False
    return {"models_dir": str(base), "ready": all_ready, "files": files}

# 画幅预设：(size, aspect) → WxH。
# 硬约束：tela 要求宽高均为 32 的正整数倍（否则报
# "the output size WxH is not a positive multiple of 32"）。
SIZE_PRESETS = {
    ("480p", "9:16"): "480x864",
    ("480p", "16:9"): "864x480",
    ("720p", "9:16"): "720x1280",
    ("720p", "16:9"): "1280x720",
}


def frames_for_duration(duration_s: float, fps: int = TELA_FPS) -> int:
    """秒 → tela 合法帧数（17k+5，向上取整）。

    tela 的 `round_up_frames()` 会把任意 N 向上取整到 17k+5，
    这里提前算好，避免实际帧数与预期不符。
    """
    want = max(5, int(round(duration_s * fps)))
    k = 0
    while 17 * k + 5 < want:
        k += 1
    return 17 * k + 5


def resolve_checkpoint(name: str, models_dir: Path | None = None) -> str:
    """把 checkpoint 名解析成 `diffusion_models/` 下真实存在的文件名。

    解析顺序：
    1. 已是绝对路径且存在 → 原样返回
    2. 在 models_dir/diffusion_models 下精确命中 → 返回文件名
    3. 前缀匹配（如 `fl2va` 命中唯一文件）→ 返回该文件名
    4. 都不命中 → 原样返回，让 tela 自己报错（错误信息里带搜索路径，便于诊断）
    """
    p = Path(name)
    if p.is_absolute() and p.exists():
        return str(p)

    roots: list[Path] = []
    if models_dir:
        roots.append(Path(models_dir) / "diffusion_models")
    env_dir = os.environ.get("TELA_MODELS")
    if env_dir:
        roots.append(Path(env_dir) / "diffusion_models")
    roots.append(Path.home() / ".tela" / "models" / "diffusion_models")

    for root in roots:
        if not root.is_dir():
            continue
        exact = root / name
        if exact.exists():
            return name
        hits = sorted(f.name for f in root.glob("*.safetensors") if name.lower() in f.name.lower())
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            # 多个候选：取名字最短的（最接近用户意图），其余留给用户显式指定
            return min(hits, key=len)
    return name


def resolve_dwd_adapter(name: str, models_dir: Path | None = None) -> str | None:
    """解析 pi-H3 DWD adapter 文件名；找不到返回 None（退化为普通 VAE 解码路线）。"""
    if not name:
        return None
    p = Path(name)
    if p.is_absolute():
        return str(p) if p.exists() else None

    roots: list[Path] = []
    for base in (
        Path(models_dir) if models_dir else None,
        Path(os.environ["TELA_MODELS"]) if os.environ.get("TELA_MODELS") else None,
        Path.home() / ".tela" / "models",
    ):
        if base is None:
            continue
        roots.extend([base / "dwd_adapters", base / "loras"])

    for root in roots:
        if not root.is_dir():
            continue
        if (root / name).exists():
            return str(root / name)
        hits = sorted(f for f in root.glob("*.safetensors") if name.lower() in f.name.lower())
        if hits:
            return str(min(hits, key=lambda f: len(f.name)))
    return None


@registry.register("video_backend", "tela")
class TelaBackend(VideoBackend):
    name = "tela"
    supports_first_last_frame = True

    def __init__(
        self,
        tela_bin: str | None = None,
        models_dir: str | None = None,
        checkpoint: str | None = None,
        dwd_adapter: str | None = None,
        steps: int = 2,
        api_url: str | None = None,
        mode: str | None = None,
        api_timeout_s: float | int | None = None,
    ):
        self.tela_bin = tela_bin or os.environ.get("STORYVISION_TELA_BIN", "tela")
        self.models_dir = models_dir or os.environ.get("TELA_MODELS")
        self.engine_profile = str(os.environ.get("STORYVISION_TELA_ENGINE") or "auto").strip().lower()
        self.checkpoint = checkpoint or os.environ.get(
            "STORYVISION_TELA_CHECKPOINT", DEFAULT_CHECKPOINT
        )
        self.dwd_adapter = dwd_adapter if dwd_adapter is not None else os.environ.get(
            "STORYVISION_TELA_DWD_ADAPTER", DEFAULT_DWD_ADAPTER
        )
        self.lora_spec = os.environ.get("STORYVISION_TELA_LORA", REF2VA_LORA_SPEC)
        self.steps = steps
        # http = 调用常驻 tela serve（默认，禁止额外 tela render 进程抢显存）；
        # cli  = 兼容旧模式：每镜启动独立 tela render 子进程。
        self.mode = str(
            mode or os.environ.get("STORYVISION_TELA_MODE") or "http"
        ).strip().lower()
        self.api_url = str(
            api_url or os.environ.get("STORYVISION_TELA_API_URL") or "http://127.0.0.1:8765"
        ).rstrip("/")
        self.api_timeout_s = float(
            api_timeout_s or os.environ.get("STORYVISION_TELA_API_TIMEOUT_S") or 1800
        )

    def http_client(self) -> TelaHttpClient:
        return TelaHttpClient(self.api_url, timeout_s=self.api_timeout_s)

    def service_status(self) -> dict:
        if self.mode != "http":
            return {"mode": "cli", "available": self.health(), "ready": self.health(),
                    "url": None, "status": "cli"}
        return {"transport": "http", **self.http_client().service_status()}

    def health(self) -> bool:
        if self.mode == "http":
            return self.http_client().is_ready()
        """tela 约定安装在 ~/.local/bin，PATH 未必含它。"""
        if shutil.which(self.tela_bin):
            return True
        cand = Path.home() / ".local" / "bin" / "tela"
        return cand.exists() and os.access(cand, os.X_OK)

    def _resolved_bin(self) -> str:
        if shutil.which(self.tela_bin):
            return self.tela_bin
        cand = Path.home() / ".local" / "bin" / "tela"
        return str(cand) if cand.exists() else self.tela_bin

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        lib = str(Path.home() / ".local" / "lib" / "tela" / "lib")
        if Path(lib).is_dir():
            env["LD_LIBRARY_PATH"] = lib + ":" + env.get("LD_LIBRARY_PATH", "")
        return env

    def _size_wh(self, size: str, aspect: str) -> str:
        # custom_wh 由 RenderRequest.extra 直接给定，优先于预设
        w, h = SIZE_PRESETS.get((size, aspect), SIZE_PRESETS[("480p", "9:16")]).split("x")
        # 兜底：任何自定义预设都强制对齐到 32 的倍数
        return f"{int(w) // 32 * 32}x{int(h) // 32 * 32}"

    def _is_ref2va_mode(self, req: RenderRequest | None = None) -> bool:
        req_engine = str((req.extra if req else {}).get("engine") or "").strip().lower()
        if req_engine in {"ref2va", "minimax_h3_ref2va"}:
            return True
        if req_engine in {"fl2va", "pi_h3"}:
            return False
        if self.engine_profile == "ref2va":
            return True
        return "ref2va" in str(self.checkpoint).lower()

    def _build_cmd(self, req: RenderRequest, out: Path) -> list[str]:
        custom = req.extra.get("custom_wh")
        if custom:
            w = str(int(custom[0]) // 32 * 32)
            h = str(int(custom[1]) // 32 * 32)
        else:
            w, h = self._size_wh(req.size, req.aspect).split("x")

        if self._is_ref2va_mode(req):
            ckpt = resolve_checkpoint(
                REF2VA_CHECKPOINT if "ref2va" not in self.checkpoint.lower() else self.checkpoint,
                Path(self.models_dir) if self.models_dir else None,
            )
            steps = int(req.extra.get("steps") or REF2VA_DEFAULT_STEPS)
            lora = str(req.extra.get("lora") or self.lora_spec or REF2VA_LORA_SPEC)
            cmd = [
                self._resolved_bin(), "render",
                "--checkpoint", ckpt,
                "--quant", "dit=w4a8", "--quant", "text=w4a8", "--quant", "vae-video-dec=int8",
                "--vram-budget", "7gb",
                "--spark", "on",
                "--lora", lora,
                "--steps", str(steps),
                "--width", w, "--height", h,
                "--frames", str(frames_for_duration(req.duration_s)),
                "--audio", req.extra.get("audio_mode", "generate"),
                "--seed", str(req.extra.get("seed", -1)),
                "-o", str(out),
            ]
            if self.models_dir:
                cmd += ["--models", self.models_dir]
            refs = list(req.extra.get("ref_paths") or [])
            if req.first_frame and str(req.first_frame) not in refs:
                refs.insert(0, str(req.first_frame))
            for rpath in refs:
                cmd += ["--ref", str(rpath)]
            if req.shot.action:
                cmd += ["--prompt", req.shot.action]
            return cmd

        checkpoint = resolve_checkpoint(self.checkpoint, Path(self.models_dir) if self.models_dir else None)

        cmd = [
            self._resolved_bin(), "render",
            "--checkpoint", checkpoint,
            "--quant", "dit=int8", "--quant", "text=int8",
            "--vram-budget", "7gb",
            "--sampler", "piflow",
            "--steps", str(self.steps),
            "--shift", "12/3",
            "--spark", "on",
            "--width", w, "--height", h,
            "--frames", str(frames_for_duration(req.duration_s)),
            "--cfg", "1.0",
            # H3 原生音频：DWD 路线直接出 32kHz 立体声，无需 Video VAE
            "--audio", req.extra.get("audio_mode", "none"),
            "--seed", str(req.extra.get("seed", -1)),
            "-o", str(out),
        ]

        adapter = resolve_dwd_adapter(self.dwd_adapter, Path(self.models_dir) if self.models_dir else None)
        if adapter:
            # DWD 路线跳过 Video VAE 解码，8GB 显存关键；必须单趟，不能开窗口
            cmd += ["--dwd-adapter", adapter, "--lora", "none"]
        if self.models_dir:
            cmd += ["--models", self.models_dir]
        if req.first_frame:
            cmd += ["--first-frame", str(req.first_frame)]
        if req.last_frame:
            cmd += ["--last-frame", str(req.last_frame)]
        if req.shot.action:
            cmd += ["--prompt", req.shot.action]
        return cmd

    def build_http_payload(self, req: RenderRequest) -> dict:
        """把 StoryVision 镜头单映射为官方 POST /v1/videos JSON 请求。"""
        custom = req.extra.get("custom_wh")
        if custom:
            w = str(int(custom[0]) // 32 * 32)
            h = str(int(custom[1]) // 32 * 32)
        else:
            w, h = self._size_wh(req.size, req.aspect).split("x")
        frames = frames_for_duration(req.duration_s)
        payload: dict = {
            "prompt": req.shot.action,
            "width": int(w),
            "height": int(h),
            "frames": frames,
            "seed": int(req.extra.get("seed", -1)),
            "audio": req.extra.get("audio_mode", "none"),
            "cfg": 1.0,
            "sampler": "piflow",
            "steps": int(self.steps),
            # 服务端启动参数固定 checkpoint/dwd-adapter/quant/vram；请求侧显式重申 pi-Flow 参数
            "options": ["spark=on", "shift=12/3"],
        }
        if self._is_ref2va_mode(req):
            # Ref2VA uses the loaded service profile. pi-H3 DWD sampling does not apply.
            payload.pop("sampler")
            payload["steps"] = REF2VA_DEFAULT_STEPS
            payload["options"] = ["spark=on"]
            refs = list(req.extra.get("ref_paths") or [])
            if refs:
                payload["refs"] = [file_to_data_uri(Path(p)) for p in refs]
        audio_ref = req.extra.get("audio_ref")
        if audio_ref and Path(str(audio_ref)).is_file():
            # 声音先行：把本镜真实对白混音轨作为 forced audio + 音频引用交给 Ref2VA
            payload["audio"] = "forced"
            refs = list(payload.get("refs") or [])
            refs.append(file_to_data_uri(audio_ref))
            payload["refs"] = refs
        if req.extra.get("negative_prompt"):
            payload["prompt_neg"] = req.extra["negative_prompt"]
        if req.first_frame is not None:
            payload["first_frame"] = file_to_data_uri(req.first_frame)
        if req.last_frame is not None:
            payload["last_frame"] = file_to_data_uri(req.last_frame)
        return payload

    def _render_http(self, req: RenderRequest) -> RenderResult:
        out_dir = Path(req.extra.get("out_dir", "./out/tela"))
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{req.shot.shot_id}_{uuid.uuid4().hex[:12]}.mp4"
        client = self.http_client()
        if req.extra.get("require_dwd") and not getattr(self, "_ref2va_active", False) and not (
            self.dwd_adapter and resolve_dwd_adapter(
                self.dwd_adapter, Path(self.models_dir) if self.models_dir else None
            )
        ):
            return RenderResult(
                shot_id=req.shot.shot_id, backend=self.name,
                error=f"要求 pi-H3 1.5 DWD，但未找到 adapter: {self.dwd_adapter}",
            )
        ready, detail = client.readyz(timeout_s=4.0)
        if not ready:
            reason = detail.get("error") or f"status={detail.get('status', 'unknown')}"
            return RenderResult(
                shot_id=req.shot.shot_id, backend=self.name,
                error=f"Tela HTTP 服务未就绪（{self.api_url} /readyz）：{reason}；"
                      f"不会改走独立 tela render 或降级静态图（mode=http）",
            )
        try:
            health = client.health(timeout_s=4.0)
            profile = local_service_profile(self.api_url)
            if profile.get("verified"):
                loaded = profile.get("checkpoint")
                requested = str(req.extra.get("engine") or "")
                if requested in {"fl2va", "pi_h3"} and "ref2va" in str(loaded):
                    raise TelaHttpError("当前服务加载 Ref2VA，不能将本请求标记为 FL2VA 推理")
                self.checkpoint = loaded or self.checkpoint
                if "ref2va" in self.checkpoint:
                    self._ref2va_active = True
                    self.dwd_adapter = ""
                    self.steps = profile.get("steps") or REF2VA_DEFAULT_STEPS
            payload = self.build_http_payload(req)
            from storyvision.core.director import prompt_manifest
            path = out.with_suffix(".prompt.json")
            manifest = prompt_manifest.for_tela_http(
                shot_id=req.shot.shot_id, payload=payload, model_version=health.get("version"))
            prompt_manifest.write(path, manifest)
            t0 = time.monotonic()
            progress_log: list[tuple[int, str]] = []
            peak_used_mb = 0

            def _progress(pct: int, st: str) -> None:
                nonlocal peak_used_mb
                progress_log.append((pct, st))
                # 用 Tela /health 的 vram_total/vram_free 实时采样显存峰值（真实读数）
                try:
                    h = client.health(timeout_s=2.0)
                    free_mb, total_mb = h.get("vram_free_mb"), h.get("vram_total_mb")
                    if isinstance(free_mb, (int, float)) and isinstance(total_mb, (int, float)):
                        peak_used_mb = max(peak_used_mb, int(total_mb - free_mb))
                except TelaHttpError:
                    pass

            def _submitted(job_id):
                manifest.update(status="submitted", job_id=job_id)
                prompt_manifest.write(path, manifest)

            info = client.render_video(
                payload, out, timeout_s=req.extra.get("timeout_s", self.api_timeout_s),
                on_progress=_progress, on_submitted=_submitted,
            )
            elapsed = time.monotonic() - t0
            manifest.update(status="completed", job_id=info.get("job_id"), output_file=out.name)
            prompt_manifest.write(path, manifest)
            final_job = info.get("job") or {}
            meta = {
                "transport": "http",
                "service_url": self.api_url,
                "service_version": health.get("version"),
                "service_gpu": health.get("gpu"),
                "job_id": info.get("job_id"),
                "tela_elapsed_s": final_job.get("elapsed_s"),
                "checkpoint": self.checkpoint,
                "dwd_adapter": Path(self.dwd_adapter).name if self.dwd_adapter else None,
                "steps": self.steps,
                "requested_steps": payload["steps"],
                "prompt_manifest": path.name,
                "sampler": payload.get("sampler", "service_default"),
                "cfg": payload["cfg"],
                "shift": "service_default" if self._is_ref2va_mode(req) else "12/3",
                "seed": int(req.extra.get("seed", -1)),
                "frames": payload["frames"],
                "width": payload["width"],
                "height": payload["height"],
                "audio_mode": payload["audio"],
                "residency": health.get("residency"),
                "peak_vram_used_mb": peak_used_mb or None,
            }
            return RenderResult(
                shot_id=req.shot.shot_id, backend=self.name, output=out,
                elapsed_s=elapsed, peak_vram_mb=float(peak_used_mb) if peak_used_mb else None, meta=meta,
            )
        except TelaHttpError as e:
            out.unlink(missing_ok=True)
            return RenderResult(
                shot_id=req.shot.shot_id, backend=self.name, error=str(e),
                meta={"transport": "http", "service_url": self.api_url},
            )
        except OSError as e:
            out.unlink(missing_ok=True)
            return RenderResult(shot_id=req.shot.shot_id, backend=self.name, error=str(e),
                                meta={"transport": "http", "service_url": self.api_url})

    def render(self, req: RenderRequest) -> RenderResult:
        if not self.supports_first_last_frame and (req.first_frame or req.last_frame):
            raise ValueError("后端不支持首尾帧，拒绝静默丢帧")
        if req.first_frame is None and req.last_frame is None and not self._is_ref2va_mode(req):
            raise ValueError("tela FL2VA 需要至少一个关键帧（first/last frame）")
        if self.mode == "http":
            return self._render_http(req)
        if not self.health():
            return RenderResult(
                shot_id=req.shot.shot_id, backend=self.name,
                error=f"tela 二进制不存在: {self.tela_bin}（安装见 README）",
            )

        out_dir = Path(req.extra.get("out_dir", "./out/tela"))
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{req.shot.shot_id}_{uuid.uuid4().hex[:12]}.mp4"
        cmd = self._build_cmd(req, out)

        if req.extra.get("require_dwd") and "--dwd-adapter" not in cmd:
            return RenderResult(shot_id=req.shot.shot_id, backend=self.name,
                                error="要求 pi-H3 DWD，但 adapter 未找到")
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, errors="replace", env=self._env(),
                timeout=req.extra.get("timeout_s", 3600),
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            out.unlink(missing_ok=True)
            return RenderResult(shot_id=req.shot.shot_id, backend=self.name, error=str(e),
                                elapsed_s=time.monotonic() - t0)
        elapsed = time.monotonic() - t0
        if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
            out.unlink(missing_ok=True)
            return RenderResult(
                shot_id=req.shot.shot_id, backend=self.name, elapsed_s=elapsed,
                error=(proc.stderr or proc.stdout or "unknown")[-2000:],
            )
        log = (proc.stdout or "") + (proc.stderr or "")
        m = _VRAM_RE.search(log)
        return RenderResult(
            shot_id=req.shot.shot_id, backend=self.name, output=out, elapsed_s=elapsed,
            peak_vram_mb=float(m.group(1)) * 1024 if m else None,
            meta={"checkpoint": self.checkpoint,
                  "dwd_adapter": Path(cmd[cmd.index("--dwd-adapter") + 1]).name if "--dwd-adapter" in cmd else None,
                  "steps": self.steps, "seed": req.extra.get("seed", -1),
                  "peak_vram_mib": round(float(m.group(1)) * 1024, 2) if m else None,
                  "elapsed_s": round(elapsed, 2),
                  "dwd_log_detected": bool(re.search(r"DWD|SolH3DWDHead|DWD adapter", log, re.I))},
        )