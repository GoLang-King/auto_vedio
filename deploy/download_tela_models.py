#!/usr/bin/env python3
"""分块并行下载 Tela/StoryVision 所需权重（ModelScope 镜像，直连）。

- 每个 64 MiB 分块使用全新 HTTP Range 连接（镜像对长连接会限速）
- 支持断点续传、失败重试、整文件 SHA256 校验
- 已有完整文件自动跳过；旧的连续 `.part` 前缀可直接复用

用法：python3 deploy/download_tela_models.py [--jobs 10]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

MODELS_DIR = Path(os.environ.get("TELA_MODELS", Path.home() / ".tela" / "models"))
CHUNK = 64 * 1024 * 1024

# (ModelScope repo, repo 内路径, 模型根目录下相对路径, 字节数, sha256)
FILES = [
    ("Comfy-Org/minimax-H3", "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
     "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors", 20970379616,
     "e889202c41dafb67b10d67b97f0d8541508036a6090af23425a5c2615d03c47a"),
    ("Comfy-Org/minimax-H3", "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
     "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors", 27141342152,
     "bc2ced0fbea64757fa9acddccfc0b3f4819d1dcf1da6c124d690d368be283923"),
    ("Comfy-Org/minimax-H3", "vae/minimax_h3_video_vae_int8_convrot.safetensors",
     "vae/minimax_h3_video_vae_int8_convrot.safetensors", 2811065184,
     "52a2c8c73583c86e4f41cdcce3a6ad0ea562987bc0bf3d60a0cef5f5c8e60c0e"),
    ("Comfy-Org/minimax-H3", "vae/minimax_h3_audio_vae_fp32.safetensors",
     "vae/minimax_h3_audio_vae_fp32.safetensors", 605254808,
     "8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48"),
    ("Lakonik/pi-H3", "pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors",
     "loras/pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors", 2192176240,
     "486ec7a69badeafadc12876c6a45321f83dcbfb55775dd4f222e04657a3a9a5c"),
    ("ostris/ostris_h3_image_vae", "ostris_h3_image_vae_fp16.safetensors",
     "vae/ostris_h3_image_vae_fp16.safetensors", 1168505512,
     "4df6e2d4f36682c1c3c61bb11fcf862467a1ac261033cd520ec9a873d73a029c"),
]

_print_lock = threading.Lock()


def log(msg: str) -> None:
    with _print_lock:
        print(time.strftime("[%H:%M:%S]"), msg, flush=True)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def good_file(p: Path, size: int, sha: str) -> bool:
    return p.is_file() and p.stat().st_size == size and sha256_file(p) == sha


def chunk_dir(base: Path) -> Path:
    d = base.parent / (".chunks_" + base.name)
    d.mkdir(parents=True, exist_ok=True)
    return d


def fetch_chunk(url: str, start: int, end: int, out: Path) -> None:
    expected = end - start + 1
    if out.is_file() and out.stat().st_size == expected:
        return
    tmp = out.with_suffix(out.suffix + ".now")
    env = {k: v for k, v in os.environ.items()
           if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")}
    last = ""
    for attempt in range(1, 13):
        if tmp.exists():
            tmp.unlink()
        cmd = [
            "curl", "-sS", "-L", "--fail", "--connect-timeout", "20",
            "--max-time", "420", "--speed-limit", "500000", "--speed-time", "40",
            "-r", f"{start}-{end}", "-o", str(tmp), url,
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, env=env)
        if p.returncode == 0 and tmp.is_file() and tmp.stat().st_size == expected:
            tmp.replace(out)
            return
        last = (p.stderr or "").strip()[-200:]
        time.sleep(min(3 * attempt, 15))
    raise RuntimeError(f"chunk {start}-{end} failed after retries: {last}")


def assemble(prefix: Path, chunks: list[tuple[int, int, Path]], target: Path) -> None:
    tmp = target.with_suffix(target.suffix + ".assembling")
    with tmp.open("wb") as out, prefix.open("rb") as src:
        shutil.copyfileobj(src, out, 16 * 1024 * 1024)
        for start, end, cp in chunks:
            if out.tell() != start:
                raise RuntimeError(f"assembly offset mismatch at {start}, got {out.tell()}")
            with cp.open("rb") as cfp:
                shutil.copyfileobj(cfp, out, 16 * 1024 * 1024)
            if out.tell() != end + 1:
                raise RuntimeError(f"chunk size mismatch at {start}")
    tmp.replace(target)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--chunk-mb", type=int, default=64)
    args = ap.parse_args()
    global CHUNK
    CHUNK = args.chunk_mb * 1024 * 1024
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("diffusion_models", "text_encoders", "vae", "loras"):
        (MODELS_DIR / name).mkdir(parents=True, exist_ok=True)
    # 清理旧版下载器留下的锁文件
    for lock in MODELS_DIR.glob(".*.lock"):
        lock.unlink(missing_ok=True)

    tasks: list[tuple[str, str, int, int, Path]] = []
    plans = []
    for repo, repo_path, rel, size, sha in FILES:
        target = MODELS_DIR / rel
        if good_file(target, size, sha):
            log(f"[skip] 已校验 {rel}")
            continue
        part = target.with_suffix(target.suffix + ".part")
        prefix = part.stat().st_size if part.is_file() else 0
        if prefix > size:
            prefix = 0
            part.unlink(missing_ok=True)
        url = f"https://modelscope.cn/models/{repo}/resolve/master/{repo_path}"
        cdir = chunk_dir(target)
        chunks: list[tuple[int, int, Path]] = []
        start = prefix
        while start < size:
            end = min(start + CHUNK - 1, size - 1)
            cp = cdir / f"{start:013d}-{end:013d}.bin"
            chunks.append((start, end, cp))
            if not (cp.is_file() and cp.stat().st_size == end - start + 1):
                tasks.append((url, rel, start, end, cp))
            start = end + 1
        plans.append((rel, target, part, prefix, size, sha, chunks, cdir))
        log(f"[plan] {rel}: total={size/2**30:.2f}GiB prefix={prefix/2**30:.2f}GiB chunks={len(chunks)}")

    if not plans:
        log("所有模型已就绪并通过 SHA256 校验")
        return 0

    total = sum(t[3] - t[2] + 1 for t in tasks)
    done = 0
    t0 = time.monotonic()
    failures: list[str] = []

    def run(task):
        url, rel, start, end, cp = task
        try:
            fetch_chunk(url, start, end, cp)
            return rel, start, end, True, ""
        except Exception as e:  # noqa: BLE001
            return rel, start, end, False, str(e)

    if tasks:
        log(f"待下载 {total/2**30:.2f}GiB / {len(tasks)} 个分块，并发 {args.jobs}")
        with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
            futs = {ex.submit(run, t): t for t in tasks}
            last_report = 0.0
            for fut in cf.as_completed(futs):
                rel, start, end, ok, err = fut.result()
                if not ok:
                    failures.append(f"{rel}@{start}: {err}")
                    log(f"[fail] {rel} chunk {start}: {err}")
                    continue
                done += end - start + 1
                now = time.monotonic()
                if now - last_report > 20 or done == total:
                    last_report = now
                    el = max(now - t0, 0.001)
                    log(f"[dl] {done/2**30:.2f}/{total/2**30:.2f} GiB "
                        f"({(done/el)/2**20:.1f} MiB/s, {len(failures)} failed)")
        if failures:
            log(f"有 {len(failures)} 个分块失败，保留已完成分块；重跑本脚本可续传")
            return 1

    rc = 0
    for rel, target, part, prefix, size, sha, chunks, cdir in plans:
        for s, e, cp in chunks:
            if not cp.is_file() or cp.stat().st_size != e - s + 1:
                log(f"[incomplete] {rel} 缺少分块 {s}-{e}")
                rc = 1
                break
        else:
            if prefix:
                if not part.is_file() or part.stat().st_size != prefix:
                    log(f"[error] {rel} 前缀文件丢失")
                    return 1
                assemble(part, chunks, target)
            else:
                if len(chunks) == 1 and chunks[0][0] == 0 and chunks[0][1] == size - 1:
                    chunks[0][2].replace(target)
                else:
                    part.touch()
                    assemble(part, chunks, target)
                    part.unlink(missing_ok=True)
            if not good_file(target, size, sha):
                log(f"[error] SHA256 校验失败: {rel}")
                target.unlink(missing_ok=True)
                return 1
            part.unlink(missing_ok=True)
            shutil.rmtree(cdir, ignore_errors=True)
            log(f"[done] {rel} 校验通过")
    if rc == 0:
        log("全部模型就绪 ✅")
    return rc


if __name__ == "__main__":
    sys.exit(main())
