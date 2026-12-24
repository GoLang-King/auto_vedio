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

    # A storyboard is not a video deliverable. Never manufacture still-frame
    # clips or mark a shot accepted before a real provider result exists.
    if not opts.render_key_shots:
        report.errors.append("当前仅保存分镜计划，未运行真实视频推理；没有生成视频或可导出的预览。")
        return report

    # Render key shots through the configured provider. A preview is possible
    # only when every planned shot has a real, decodable provider result.
    rendered: dict[str, Path] = {}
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
        req = _render_request(card, opts, {"out_dir": str(opts.out_dir / "tela")})
        result = backend.render(req)
        guard.record(key)
        if result.error and fallback and guard.can_retry(key):
            result = fallback.render(req)
            guard.record(key)
        output = result.output
        if result.error or not output or not Path(output).is_file() or Path(output).stat().st_size == 0:
            error = result.error or "视频 Provider 没有返回有效文件"
            store.set_status(key, ShotStatus.FAILED, result.backend)
            report.errors.append(f"{card.shot_id}: {error}")
            bus.emit("shot.failed", {"shot_id": card.shot_id, "error": error})
            continue
        try:
            from storyvision.core.acceptance.technical import probe
            streams = probe(output).get("streams", [])
            if not any(stream.get("codec_type") == "video" for stream in streams):
                raise ValueError("产物没有可解码的视频流")
        except Exception as exc:
            store.set_status(key, ShotStatus.FAILED, result.backend)
            report.errors.append(f"{card.shot_id}: 视频质量门禁失败: {exc}")
            bus.emit("shot.failed", {"shot_id": card.shot_id, "error": str(exc)})
            continue
        cand_id = store.add_candidate(key, str(output), result.backend)
        store.set_status(key, ShotStatus.CANDIDATES, result.backend)
        rendered[card.shot_id] = Path(output)
        bus.emit("shot.candidates", {"shot_id": card.shot_id, "candidate_id": cand_id})

    if len(rendered) == len(cards) and cards:
        preview = opts.out_dir / f"ch{chapter_id:04d}" / "preview.mp4"
        preview.parent.mkdir(parents=True, exist_ok=True)
        _make_preview([rendered[card.shot_id] for card in cards], [], preview)
        from storyvision.core.acceptance.technical import probe
        if any(stream.get("codec_type") == "video" for stream in probe(preview).get("streams", [])):
            report.preview = preview
        else:
            preview.unlink(missing_ok=True)
            report.errors.append("成片预览质量门禁失败：没有可解码的视频流")
    elif cards:
        report.errors.append(
            f"仅有 {len(rendered)}/{len(cards)} 个镜头取得有效真实视频；缺失镜头不会用占位片段填充，未导出预览。"
        )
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

    # Only caller-provided or previously generated real frames may condition a render.
    first = card.first_frame_ref
    last = card.last_frame_ref

    return RenderRequest(
        shot=card, size=opts.size, aspect=opts.aspect,
        duration_s=card.duration_s,
        first_frame=Path(first) if first else None,
        last_frame=Path(last) if last else None,
        extra=extra,
    )
