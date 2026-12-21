"""把一次 E2E 产物整理成交付包。

产出目录：`artifacts/final_acceptance/delivery/`

- `final_1080p.mp4` 交付成片（1080×1920）
- `final_480p_native.mp4` 原生生成母版（未超分，无字幕）
- `cast/` 角色定妆图、`keyframes/` 关键帧、`clips/` 分段视频
- `audio/` 配音、配乐、拟音、环境音、混音母带
- `subtitles/` ASS + SRT
- `qc/` QC 报告 + 分辨率报告
- `logs/` 生产报告、混音报告、性能、成本台账
- `MANIFEST.json` 全量文件清单（大小 + sha256 前 16 位）
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path("artifacts/final_acceptance")
RUN = ROOT / "run"
OUT = ROOT / "delivery"


def sha16(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def copy_glob(src: Path, dst: Path, patterns: tuple[str, ...], *, limit: int | None = None):
    dst.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    for pat in patterns:
        files.extend(sorted(src.glob(pat)))
    for f in (files[:limit] if limit else files):
        if f.is_file() and f.stat().st_size > 0:
            shutil.copy2(f, dst / f.name)


def main() -> None:
    if not (RUN / "final").exists():
        raise SystemExit(f"没有生产产物：{RUN}")
    OUT.mkdir(parents=True, exist_ok=True)

    # 成片
    finals = sorted((RUN / "final").glob("*.mp4"))
    for f in finals:
        shutil.copy2(f, OUT / f.name)

    copy_glob(RUN / "characters", OUT / "cast", ("*.png",))
    copy_glob(RUN / "scenes", OUT / "scenes", ("*.png",))
    copy_glob(RUN / "keyframes", OUT / "keyframes", ("*.png",))
    copy_glob(RUN / "generated_clips", OUT / "clips", ("*.mp4",))
    copy_glob(RUN / "subtitles", OUT / "subtitles", ("*.ass", "*.srt"))
    copy_glob(RUN / "qc", OUT / "qc", ("*.json", "*.md", "*.jpg"))
    copy_glob(RUN / "logs", OUT / "logs", ("*.json", "*.md"))
    copy_glob(RUN / "cost", OUT / "cost", ("*.json", "*.md"))

    # 音频：只收成品轨，避免把中间 wav 也搬进来
    audio_dir = OUT / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    for name in ("final_mix.wav", "voice_only.wav"):
        p = RUN / "audio" / name
        if p.exists():
            shutil.copy2(p, audio_dir / name)
    mp3s = sorted((RUN / "audio").glob("*.mp3"))
    if mp3s:
        d = audio_dir / "voice_clips"
        d.mkdir(parents=True, exist_ok=True)
        for p in mp3s:
            shutil.copy2(p, d / p.name)
    for sub, dst in (("ambience", "ambience_h3_native"),
                     ("music", "music_synth"), ("sfx", "sfx")):
        files = sorted((RUN / "audio" / sub).glob("*.wav"))
        if files:
            d = audio_dir / dst
            d.mkdir(parents=True, exist_ok=True)
            for p in files:
                shutil.copy2(p, d / p.name)

    # 一致性对比
    cons = ROOT / "consistency"
    if cons.exists():
        copy_glob(cons, OUT / "consistency", ("*.jpg", "*.png", "*.json"))

    manifest = []
    for f in sorted(OUT.rglob("*")):
        if f.is_file():
            manifest.append({
                "path": str(f.relative_to(OUT)),
                "bytes": f.stat().st_size,
                "sha256_16": sha16(f),
            })
    (OUT / "MANIFEST.json").write_text(
        json.dumps({"files": manifest, "count": len(manifest),
                    "total_bytes": sum(m["bytes"] for m in manifest)},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"打包完成：{OUT}　文件 {len(manifest)} 个，"
          f"合计 {sum(m['bytes'] for m in manifest) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
