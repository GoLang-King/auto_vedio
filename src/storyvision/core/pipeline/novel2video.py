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
from storyvision.core.shot_manager.budget import BudgetGuard, BudgetPolicy
from storyvision.core.shot_manager.shot import ShotCard, ShotRecord, ShotStatus
from storyvision.core.shot_manager.store import Store
from storyvision.plugins import autoload_plugins, registry


@dataclass
class PipelineOptions:
    db: str = "storyvision.db"
    out_dir: Path = Path("./out")
    video_backend: str = "tela"     # 默认后端（配置可覆盖）
    render_key_shots: bool = False  # 首版默认只出预览，不实渲染视频
    size: str = "480p"
    aspect: str = "9:16"
    config_path: str | None = None  # storyvision.yaml 路径；None 时按 cwd 查找

    def __post_init__(self) -> None:
        self.out_dir = Path(self.out_dir)

    @classmethod
    def from_config(cls, **overrides) -> "PipelineOptions":
        """从 storyvision.yaml + 环境变量构造；显式 overrides 优先级最高。"""
        from storyvision.core.config import load_config

        config_path = overrides.pop("config_path", None)
        cfg = load_config(config_path)
        defaults = dict(
            config_path=config_path,
            db=cfg["storage"]["db"],
            out_dir=Path(cfg["storage"]["artifacts"]),
            video_backend=cfg["video"]["default_backend"],
            size=cfg["video"]["size"],
            aspect=cfg["video"]["aspect"],
        )
        defaults.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**defaults)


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
    cards = chapter_to_shot_cards(chapter_text, config_path=opts.config_path)
    report.shots = len(cards)
    report.key_shots = sum(1 for c in cards if c.is_key_shot)

    # 2. 按章节隔离同名镜头
    if len({c.shot_id for c in cards}) != len(cards):
        raise ValueError("单章内出现重复镜头编号")
    keys = {}
    for card in cards:
        keys[card.shot_id] = store.upsert_shot(chapter_id, card, ShotRecord(shot_id=card.shot_id))
        bus.emit("shot.keyframe_ready", {"shot_id": card.shot_id})

    # 3. 预览片段（首版：每镜 3s 静帧占位 → Ken Burns；关键帧图就绪后替换）
    from storyvision.core.acceptance.technical import ken_burns_still

    clips: list[Path] = []
    seg_dir = opts.out_dir / f"ch{chapter_id:04d}" / "segments"
    seg_dir.mkdir(parents=True, exist_ok=True)
    frame_paths: dict[str, Path] = {}
    order: dict[str, int] = {}   # shot_id → 在 clips 中的下标，渲染成功后就地替换
    for card in cards:
        key = keys[card.shot_id]
        store.set_status(key, ShotStatus.PENDING)
        # 占位静帧：真实流程中此处是 Qwen-Image-2.1 定妆/关键帧产物
        placeholder = seg_dir / f"{card.shot_id}_frame.png"
        if not placeholder.exists():
            _placeholder_frame(card, placeholder)
        frame_paths[card.shot_id] = placeholder
        clip = seg_dir / f"{card.shot_id}.mp4"
        ken_burns_still(placeholder, card.duration_s, clip)
        order[card.shot_id] = len(clips)
        clips.append(clip)
        cand_id = store.add_candidate(key, str(clip), "preview", accepted=True)
        store.accept_candidate(key, cand_id)  # 同步 record.selected
        store.set_status(key, ShotStatus.ACCEPTED)
        bus.emit("shot.accepted", {"shot_id": card.shot_id, "path": str(clip)})

    # 4. 关键镜头视频生成（可选；默认关，Sprint 2 打开）
    rendered: dict[str, Path] = {}
    if opts.render_key_shots:
        backend = _make_backend(opts)
        from storyvision.core.config import load_config
        config = load_config(opts.config_path)
        budget = config["budget"]
        fallback_name = config["video"].get("fallback_backend")
        fallback = None
        if fallback_name and fallback_name != backend.name:
            from dataclasses import replace
            candidate = _make_backend(replace(opts, video_backend=fallback_name))
            if candidate.health():
                fallback = candidate
        guard = BudgetGuard(store, BudgetPolicy(int(budget["max_retries_per_shot"]),
                                                float(budget["max_cost_per_chapter"])))
        for card in cards:
            key = keys[card.shot_id]
            if not card.is_key_shot:
                continue
            if not guard.can_retry(key):
                report.errors.append(f"{card.shot_id}: 预算超限，跳过")
                continue
            store.set_status(key, ShotStatus.RENDERING, backend.name)
            req = _render_request(card, opts, {
                "out_dir": str(opts.out_dir / "tela"),
                "placeholder_frame": str(frame_paths.get(card.shot_id, "")),
            })
            result = backend.render(req)
            guard.record(key)
            if result.error and fallback and guard.can_retry(key):
                result = fallback.render(req)
                guard.record(key)
            if result.error:
                store.set_status(key, ShotStatus.FAILED, backend.name)
                report.errors.append(f"{card.shot_id}: {result.error}")
                bus.emit("shot.failed", {"shot_id": card.shot_id, "error": result.error})
            else:
                cand_id = store.add_candidate(key, str(result.output), result.backend)
                store.set_status(key, ShotStatus.CANDIDATES, result.backend)
                # 已渲染的关键镜头替换掉占位预览片段，成片里就是真视频
                rendered[card.shot_id] = result.output
                from storyvision.core.editors.assemble import normalize_clip
                normalized = seg_dir / f"{card.shot_id}-staged.mp4"
                normalize_clip(result.output, normalized, width=1080, height=1920, fps=25,
                               duration=card.duration_s)
                clips[order[card.shot_id]] = normalized
                bus.emit("shot.candidates", {"shot_id": card.shot_id, "candidate_id": cand_id})

    # 5. 拼接预览
    preview = opts.out_dir / f"ch{chapter_id:04d}" / "preview.mp4"
    preview.parent.mkdir(parents=True, exist_ok=True)
    _make_preview(clips, [], preview)
    report.preview = preview
    return report


def _make_backend(opts: PipelineOptions):
    """按配置实例化视频后端；tela 后端把 checkpoint/adapter/models_dir 传下去。"""
    from storyvision.core.config import load_config

    autoload_plugins()
    backend_cls = registry.get("video_backend", opts.video_backend)
    if backend_cls.name != "tela":
        return backend_cls()

    cfg = load_config(opts.config_path)["tela"]
    return backend_cls(
        tela_bin=cfg.get("bin"),
        models_dir=cfg.get("models_dir"),
        checkpoint=cfg.get("checkpoint"),
        dwd_adapter=cfg.get("dwd_adapter"),
        steps=int(cfg.get("steps", 2)),
        api_url=cfg.get("api_url"),
        mode=cfg.get("mode"),
        api_timeout_s=cfg.get("api_timeout_s"),
    )


def _render_request(card: ShotCard, opts: PipelineOptions, extra: dict) -> "object":
    from storyvision.core.backends.base import RenderRequest

    # 首尾帧：优先用镜头卡上的引用，其次用预览阶段生成的占位帧。
    # FL2VA 后端硬性要求至少一个关键帧，缺帧会在 render() 里抛错。
    first = card.first_frame_ref
    last = card.last_frame_ref
    if not first and not last:
        placeholder = extra.get("placeholder_frame")
        if placeholder and Path(placeholder).exists():
            first = str(placeholder)

    return RenderRequest(
        shot=card, size=opts.size, aspect=opts.aspect,
        duration_s=card.duration_s,
        first_frame=Path(first) if first else None,
        last_frame=Path(last) if last else None,
        extra=extra,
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