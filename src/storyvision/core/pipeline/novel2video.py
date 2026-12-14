"""novel2video 流水线：章节文本 → 镜头单 → 关键帧 → 预览成片。

首版路线（PRD 3.2）：完整预览 = 关键帧 + 旁白 + 轻微推拉；
只有 is_key_shot 的镜头才走视频后端（Tela/Wan）。
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from storyvision.core.events import bus
from storyvision.core.models.llm import chapter_to_shot_cards
from storyvision.core.shot_manager.shot import ShotCard, ShotRecord, ShotStatus
from storyvision.core.shot_manager.store import Store
from storyvision.plugins import registry


@dataclass
class PipelineOptions:
    db: str = "storyvision.db"
    out_dir: Path = Path("./out")
    video_backend: str = "tela"     # 默认后端（配置可覆盖）
    render_key_shots: bool = False  # 首版默认只出预览，不实渲染视频
    size: str = "480p"
    aspect: str = "9:16"

    def __post_init__(self) -> None:
        self.out_dir = Path(self.out_dir)


@dataclass
class PipelineReport:
    chapter_id: int
    shots: int
    key_shots: int
    preview: Path | None = None
    errors: list[str] = field(default_factory=list)


def _make_preview(clips: list[Path], narration_tracks: list[Path], out: Path) -> Path:
    """拼接片段 + 混入旁白轨（有则混，无则纯视频）。"""
    list_file = out.with_suffix(".txt")
    list_file.write_text("\n".join(f"file '{c.resolve()}'" for c in clips))
    cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file)]
    if narration_tracks:
        for n in narration_tracks:
            cmd += ["-i", str(n)]
        filter_parts = "".join(
            f"[{i + 1}:a]adelay={int(i * 3000)}|{int(i * 3000)}[a{i}];" for i in range(len(narration_tracks))
        )
        amix = "".join(f"[a{i}]" for i in range(len(narration_tracks)))
        cmd += ["-filter_complex", f"{filter_parts}{amix}amix=inputs={len(narration_tracks)}[vo]",
                "-map", "0:v", "-map", "[vo]"]
    cmd += ["-c:v", "copy", "-c:a", "aac", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    list_file.unlink(missing_ok=True)
    return out


def run(chapter_text: str, title: str = "未命名", opts: PipelineOptions | None = None) -> PipelineReport:
    opts = opts or PipelineOptions()
    store = Store(opts.db)
    chapter_id = store.create_chapter(title)
    report = PipelineReport(chapter_id=chapter_id, shots=0, key_shots=0)

    # 1. 章节 → 镜头单（廉价 LLM，Instructor 风格 JSON + 修复重试）
    cards = chapter_to_shot_cards(chapter_text)
    report.shots = len(cards)
    report.key_shots = sum(1 for c in cards if c.is_key_shot)

    # 2. 镜头单落盘
    for card in cards:
        store.upsert_shot(chapter_id, card, ShotRecord(shot_id=card.shot_id))
        bus.emit("shot.keyframe_ready", {"shot_id": card.shot_id})

    # 3. 预览片段（首版：每镜 3s 静帧占位 → Ken Burns；关键帧图就绪后替换）
    from storyvision.core.acceptance.technical import ken_burns_still

    clips: list[Path] = []
    seg_dir = opts.out_dir / f"ch{chapter_id:04d}" / "segments"
    seg_dir.mkdir(parents=True, exist_ok=True)
    for card in cards:
        store.set_status(card.shot_id, ShotStatus.PENDING)
        # 占位静帧：真实流程中此处是 Qwen-Image-2.1 定妆/关键帧产物
        placeholder = seg_dir / f"{card.shot_id}_frame.png"
        if not placeholder.exists():
            _placeholder_frame(card, placeholder)
        clip = seg_dir / f"{card.shot_id}.mp4"
        ken_burns_still(placeholder, card.duration_s, clip)
        clips.append(clip)
        cand_id = store.add_candidate(card.shot_id, str(clip), "preview", accepted=True)
        store.accept_candidate(card.shot_id, cand_id)  # 同步 record.selected
        store.set_status(card.shot_id, ShotStatus.ACCEPTED)
        bus.emit("shot.accepted", {"shot_id": card.shot_id, "path": str(clip)})

    # 4. 关键镜头视频生成（可选；默认关，Sprint 2 打开）
    if opts.render_key_shots:
        backend_cls = registry.get("video_backend", opts.video_backend)
        backend = backend_cls()
        for card in cards:
            if not card.is_key_shot:
                continue
            req_kwargs: dict = {}
            result = backend.render(_render_request(card, opts, req_kwargs))
            if result.error:
                report.errors.append(f"{card.shot_id}: {result.error}")
                bus.emit("shot.failed", {"shot_id": card.shot_id, "error": result.error})
            else:
                store.add_candidate(card.shot_id, str(result.output), backend.name)
                bus.emit("shot.candidates", {"shot_id": card.shot_id})

    # 5. 拼接预览
    preview = opts.out_dir / f"ch{chapter_id:04d}" / "preview.mp4"
    preview.parent.mkdir(parents=True, exist_ok=True)
    _make_preview(clips, [], preview)
    report.preview = preview
    return report


def _render_request(card: ShotCard, opts: PipelineOptions, extra: dict) -> "object":
    from storyvision.core.backends.base import RenderRequest

    return RenderRequest(
        shot=card, size=opts.size, aspect=opts.aspect,
        duration_s=card.duration_s, extra=extra,
    )


def _placeholder_frame(card: ShotCard, out: Path) -> None:
    """灰底 + 镜头信息的占位帧（关键帧生成接入前的替身）。"""
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi",
         "-i", f"color=c=0x303030:s=480x854:d=0.04",
         "-vf", f"drawtext=text='{card.shot_id} {card.framing}':fontsize=28:fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2",
         "-frames:v", "1", str(out)],
        check=True, capture_output=True,
    )