"""生产管线：小说 → 真实关键帧 → 视频 → 配音 → 剪辑 → 字幕 → 成片 → QC。

与 novel2video.py 的区别：这里每一帧画面都是真实生成的，
占位图路径在生产模式下被显式禁用。
"""

from __future__ import annotations

import json
import subprocess
from contextlib import contextmanager
from urllib.parse import urlsplit
import time
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from storyvision.core.file_lock import lock_fd
from storyvision.core.acceptance import delivery_gate
from storyvision.core.acceptance.quality import run_full_qc
from storyvision.core.audio import AudioDirector, ShotTiming, write_report as write_mix_report
from storyvision.core.backends.image_base import ImageRequest
from storyvision.core.config import load_config
from storyvision.core.cost import BudgetExceeded, CostManager, UNIT_TOKEN_IN, UNIT_TOKEN_OUT, UNIT_TTS_CHAR
from storyvision.core.director.analyze import analyze_chapter
from storyvision.core.director.bible import Character, Shot, StoryBible
from storyvision.core.director.identity import IdentityRegistry
from storyvision.core.editors import assemble as ed
from storyvision.core.editors.handoff import export_handoff
from storyvision.core.editors.subtitle import (
    Cue,
    add_title_card,
    enforce_non_overlapping_cues,
    split_cue_to_lines,
    write_ass,
    write_srt,
)
from storyvision.core.events import bus
from storyvision.core.postprocess import upscale as up
from storyvision.core.taskstore import TaskStore
from storyvision.plugins import autoload_plugins, registry


@dataclass
class ProductionOptions:
    """一次成片生产的全部参数。"""

    workdir: Path = Path("./artifacts/demo")
    task_id: str = "demo"
    # 生成尺寸（模型侧，32 的倍数；8GB 显存实测稳定值）
    width: int = 480
    height: int = 864
    # 输出档位：480p / 720p / 1080p（720p/1080p 由后处理重采样，非原生）
    profile: str = "480p"
    fps: int = 24
    target_duration_s: float | None = None
    aspect: str = "9:16"
    image_backend: str = "tela"
    video_backend: str = "tela"
    tts_backend: str = "edge"
    image_steps: int = 6
    video_steps: int | None = None
    config_path: str | None = None
    rework_shot: str = ""
    reuse_only: bool = False
    stop_after: str = ""  # keyframes or clips, otherwise full production
    reviewed_plan: bool = False
    prompt_only: bool = False
    reference_style: dict | None = None
    private_reference_sources: dict[str, str] = field(default_factory=dict)
    palette_guide: bool = False
    local_visual_inputs: list[str] = field(default_factory=list)
    visual_medium: dict | None = None
    strict_generated_assets: bool = False
    force_seed: int | None = None
    preview_seed_shot: str = ""
    shot_seeds: dict[str, int] = field(default_factory=dict)
    toonflow_json: str = ""
    max_shots: int = 8
    # 生产模式禁止占位图；调试时显式设 True
    allow_placeholder: bool = False
    # 是否启用图生视频（关闭则用关键帧 + 运动镜头，须在报告中标注）
    enable_i2v: bool = True
    # 角色身份：prompt（只进编码器）/ latent（进潜空间）/ refmod（角色修饰器）
    ref_mode: str = "refmod"
    refmod_strength: float = 0.8
    use_identity: bool = True
    # 音频导演：BGM / SFX / Ambience 分轨
    enable_audio_director: bool = True
    bgm_path: str = ""
    music_dir: str = ""
    allow_synth_music: bool = True
    duck_db: float = -9.0
    # 预算（元）；None 用 storyvision.yaml 的 pricing.budget_cny
    budget_cny: float | None = None
    # 渲染加速模式：tela_full（全镜 Tela+pi-H3 1.5 甜点时长）/ hybrid（核心镜 Tela+pi-H3 1.5 + 过渡空镜 2.5D 电影运镜）/ fast_25d（全镜 2.5D 极速）
    render_mode: str = "tela_full"
    # 关键帧后端：tela（默认 Tela+pi-H3 1.5）/ comfyui（本机 ComfyUI SDXL 1280x704 高清关键帧）
    keyframe_backend: str = "tela"
    # V11 视觉画质增强策略：auto / urban_live / anime_2d / art_film / off
    visual_quality_style: str = "auto"
    # 超分引擎：auto（AI 可用则走 Spandrel 超分，否则自动降级 ffmpeg）/ ai / ffmpeg
    visual_quality_engine: str = "auto"
    # 与口型同步联动：默认保护嘴部区域，避免超分改写已同步口型
    preserve_mouth_region: bool = True
    # 原生高清生产模式（16:9 走 1280x704，9:16 走 704x1280；显存不足时自动降级回 864x480 / 480x864）
    native_hd: bool = False
    # 长片混动模式下，最多选取多少个高潮核心镜走 Tela + pi-H3 1.5 真动态（短片 <=16 镜仍保持至少半数走 Tela）
    hero_tela_max: int = 12
    # 实时子阶段进度回调：(substage, pct, eta_s, detail)
    progress_cb: Any = None
    style_suffix: str = (
        "cinematic film still, 35mm lens, shallow depth of field, "
        "natural film grain, muted teal and amber color grade, high detail"
    )

    def __post_init__(self) -> None:
        self.workdir = Path(self.workdir).resolve()


@dataclass
class ProductionReport:
    task_id: str
    workdir: Path
    bible: StoryBible | None = None
    keyframes: dict[str, Path] = field(default_factory=dict)
    clips: dict[str, Path] = field(default_factory=dict)
    final: Path | None = None
    cover: Path | None = None
    ass: Path | None = None
    srt: Path | None = None
    qc_ok: bool = False
    qc_json: Path | None = None
    errors: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    cost: float = 0.0
    gpu_seconds: float = 0.0
    # 新增：音频 / 身份 / 分辨率 / 成本明细
    mix_path: Path | None = None
    mix_report: dict | None = None
    identity: dict | None = None
    resolution: dict | None = None
    edit_bundle: bool = False
    cost_totals: dict | None = None
    vram_peak_gib: float = 0.0
    clip_sources: dict = field(default_factory=dict)

    def summary(self) -> dict:
        return {
            "task_id": self.task_id,
            "title": self.bible.title if self.bible else "",
            "shots": len(self.bible.shots) if self.bible else 0,
            "keyframes": len(self.keyframes),
            "clips": len(self.clips),
            "final": str(self.final) if self.final else None,
            "cover": str(self.cover) if self.cover else None,
            "qc": "PASS" if self.qc_ok else "FAIL",
            "content_review": "needs_review" if self.final else "not_available",
            "errors": self.errors,
            "timings": {k: round(v, 1) for k, v in self.timings.items()},
            "cost": round(self.cost, 4),
            "gpu_seconds": round(self.gpu_seconds, 1),
            "mix": str(self.mix_path) if self.mix_path else None,
            "resolution": self.resolution,
            "edit_bundle": self.edit_bundle,
            "identity": self.identity,
            "cost_totals": self.cost_totals,
            "clip_sources": self.clip_sources,
        }


def _seed_of(text: str) -> int:
    return zlib.crc32(text.encode()) % 2**31


def _normalize_zh_text(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum())


def _is_redundant_narration(narration: str, dialogue: list) -> bool:
    """判断同镜旁白是否与本镜对白高度重复，避免出现旁白复读台词。"""
    n = _normalize_zh_text(narration)
    if not n or not dialogue:
        return False
    for dl in dialogue:
        line = _normalize_zh_text(getattr(dl, "line", "") or "")
        if not line:
            continue
        if n in line or line in n:
            return True
        overlap = sum(1 for ch in set(n) if ch in set(line))
        if overlap / max(1, len(set(n))) >= 0.65:
            return True
    return False


def _file_sha256(path: Path | None) -> str:
    if path is None or not path.is_file():
        return ""
    from hashlib import sha256

    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _clip_cache_fingerprint(
    *,
    backend: str,
    prompt_sha256: str,
    motion_sha256: str,
    first_frame: Path,
    last_frame: Path | None,
    duration_s: float,
    width: int,
    height: int,
    fps: int,
    seed: int,
    sampler: str,
    steps: int,
    checkpoint: str,
    dwd_adapter: str,
) -> tuple[str, dict]:
    from hashlib import sha256

    payload = {
        "mode": backend,
        "prompt_sha256": prompt_sha256,
        "motion_sha256": motion_sha256,
        "first_frame_sha256": _file_sha256(first_frame),
        "last_frame_sha256": _file_sha256(last_frame),
        "duration_s": round(float(duration_s), 2),
        "width": int(width),
        "height": int(height),
        "fps": int(fps),
        "seed": int(seed),
        "sampler": str(sampler or ""),
        "steps": int(steps),
        "checkpoint": str(checkpoint or ""),
        "dwd_adapter": str(dwd_adapter or ""),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return sha256(raw).hexdigest(), payload


def _ensure_dirs(wd: Path) -> dict[str, Path]:
    dirs = {
        "input": wd / "input",
        "characters": wd / "characters",
        "scenes": wd / "scenes",
        "props": wd / "props",
        "keyframes": wd / "keyframes",
        "clips": wd / "generated_clips",
        "audio": wd / "audio",
        "music": wd / "audio" / "music",
        "sfx": wd / "audio" / "sfx",
        "ambience": wd / "audio" / "ambience",
        "subs": wd / "subtitles",
        "cover": wd / "cover",
        "final": wd / "final",
        "qc": wd / "qc",
        "tmp": wd / "tmp",
        "logs": wd / "logs",
        "cost": wd / "cost",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


def _char_prompt(ch: Character) -> str:
    bits = [f"{ch.name}"]
    if ch.age:
        bits.append(f"{ch.age} years old")
    for v in (ch.appearance, ch.hair, ch.costume):
        if v:
            bits.append(v)
    return ", ".join(bits)


def _record_keyframe_refs(logs: Path, *, wd_root: Path, sid: str, refs: list[Path], seed: int) -> None:
    """记录本镜关键帧实际使用的定妆/场景参考版本，供资产影响图判断哪些镜头已过期。"""
    from storyvision.core.pipeline.takes import file_sha

    path = logs / "keyframe_refs.json"
    try:
        data = json.loads(path.read_text("utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        data = {}
    root = wd_root.resolve()
    used: dict[str, str] = {}
    for ref in refs:
        try:
            rel = Path(ref).resolve().relative_to(root).as_posix()
            used[rel] = file_sha(Path(ref))
        except (OSError, ValueError):
            continue
    data[sid] = {"refs": used, "seed": seed, "at": time.time()}
    logs.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)


def _locked_medium(prompt: str, opts: ProductionOptions) -> str:
    route = opts.visual_medium or {}
    if route.get("medium"):
        return prompt + f"\nRequired visual medium: {route['medium']}. Keep it throughout; never switch medium."
    return prompt


def _build_keyframe_prompt(
    shot: Shot, bible: StoryBible, opts: ProductionOptions
) -> str:
    """拼接提示词。

    顺序按扩散模型的实际注意力权重排：主体最前，风格最后。
    早先把风格/场景放前面会导致特写镜头被渲染成整间空屋。
    """
    parts: list[str] = []
    # 1. 本镜主体与动作（导演给的英文提示词，含构图意图）
    if opts.reviewed_plan:
        return _locked_medium(shot.image_prompt, opts)
    if shot.image_prompt:
        parts.append(shot.image_prompt)
    elif shot.visual:
        parts.append(shot.visual)
    # 2. 景别与机位：紧跟主体，强化构图
    parts.append(f"{shot.shot_size} shot, {shot.camera_angle} angle")
    # 3. 出场角色外观（跨镜头一致性锚点）
    for cid in shot.characters:
        ch = bible.char(cid)
        if ch:
            parts.append(_char_prompt(ch))
    # 4. 场景只保留名称与光线，避免长描述压过主体
    sc = bible.scene(shot.scene_id)
    if sc:
        parts.append(sc.name)
        if shot.lighting:
            parts.append(shot.lighting)
        elif sc.lighting:
            parts.append(sc.lighting)
    # 5. 全片风格放最后
    if bible.style:
        parts.append(bible.style)
    if bible.look and bible.look.prompt():
        parts.append(bible.look.prompt())
    parts.append(opts.style_suffix)
    return ", ".join(p for p in parts if p)


def _negative_for(shot: Shot, bible: StoryBible) -> str:
    base = [
        "blurry", "low quality", "worst quality", "watermark", "text", "logo",
        "deformed hands", "extra fingers", "distorted face", "bad anatomy",
    ]
    # 特写/近景时禁止出现整间房间，否则模型会退回环境全景
    if any(k in shot.shot_size for k in ("特写", "近景")):
        base += ["wide shot", "full room", "empty room", "distant figure"]
    base.extend(ch.negative_block() for cid in shot.characters if (ch := bible.char(cid)) and ch.forbidden)
    return ", ".join(base)


@contextmanager
def job_lock(workdir: Path):
    workdir.mkdir(parents=True, exist_ok=True)
    with (workdir / ".production.lock").open("a") as lock:
        try:
            lock_fd(lock.fileno(), blocking=False)
        except BlockingIOError as exc:
            raise RuntimeError("该制作目录已有任务运行，请等待完成。") from exc
        yield


def produce(story_text: str, opts: ProductionOptions | None = None, *, title: str = "") -> ProductionReport:
    opts = opts or ProductionOptions()
    with job_lock(opts.workdir):
        return _produce(story_text, opts, title=title)


def _produce(
    story_text: str,
    opts: ProductionOptions | None = None,
    *,
    title: str = "",
) -> ProductionReport:
    """执行完整生产链路。"""
    opts = opts or ProductionOptions()
    wd = opts.workdir
    dirs = _ensure_dirs(wd)
    rep = ProductionReport(task_id=opts.task_id, workdir=wd)

    source = dirs["input"] / "story.txt"
    if source.exists() and source.read_text("utf-8") != story_text and (wd / "tasks.db").exists():
        raise ValueError("该制作目录已有别的原文，使用新目录制作新故事")
    source.write_text(story_text, encoding="utf-8")
    options_path = dirs["input"] / "production_options.json"
    parameters = {k: v for k, v in asdict(opts).items() if k not in ("workdir", "rework_shot", "force_seed", "reuse_only", "stop_after", "preview_seed_shot", "shot_seeds", "progress_cb")}
    if options_path.exists():
        old = json.loads(options_path.read_text("utf-8"))
        for key in ("task_id", "width", "height", "aspect", "ref_mode", "image_backend", "video_backend",
                    "tts_backend", "image_steps", "video_steps", "profile", "enable_i2v", "style_suffix", "toonflow_json", "reviewed_plan", "reference_style", "prompt_only"):
            if old.get(key, False if key == "reviewed_plan" else None) != parameters.get(key):
                raise ValueError(f"制作配置 {key} 已改变，请使用新目录以免复用旧素材")
    options_path.write_text(json.dumps(parameters, ensure_ascii=False, indent=2), "utf-8")
    (dirs["logs"] / "delivery_gate.json").unlink(missing_ok=True)
    autoload_plugins()
    tasks = TaskStore(wd / "tasks.db")

    cfg = load_config(opts.config_path)
    prices = dict(cfg.get("pricing") or {})
    if opts.budget_cny is not None:
        prices["budget_cny"] = opts.budget_cny
    cm = CostManager(prices, ledger=dirs["cost"] / "cost_ledger.json",
                     project_id=opts.task_id)

    cm.restore()
    try:
        _run_stages(story_text, title, opts, dirs, rep, tasks, cm, cfg)
    finally:
        cm.write(dirs["cost"] / "cost_ledger.json", dirs["cost"] / "COST_REPORT.md")
        tasks.close()
    return rep


def _run_stages(
    story_text: str,
    title: str,
    opts: ProductionOptions,
    dirs: dict[str, Path],
    rep: ProductionReport,
    tasks: TaskStore,
    cm: CostManager,
    cfg: dict,
) -> None:
    t_all = time.monotonic()

    # ---------- 1. 导演分析 ----------
    t0 = time.monotonic()
    bible_path = dirs["input"] / "bible.json"
    try:
        # 断点续跑：先判 done，再 start。顺序反了会把 done 覆盖成 running，
        # 导致每次重跑都重新调 LLM、镜头数还会漂移。
        bible: StoryBible | None = None
        if tasks.is_done(opts.task_id, "analyze") and bible_path.exists():
            try:
                bible = StoryBible.model_validate(
                    json.loads(bible_path.read_text(encoding="utf-8"))
                )
            except Exception:
                bible = None
        if bible is None:
            if opts.reuse_only:
                raise RuntimeError("缺少原有分镜，停止无推理重剪")
            tasks.start(opts.task_id, "analyze")
            def loopback(settings):
                return urlsplit(settings["base_url"]).hostname in {"127.0.0.1", "localhost", "::1"}

            def before_call(messages, max_tokens, settings):
                if loopback(settings) or cm.budget_cny is None:
                    return
                i = cm.unit_price("llm", UNIT_TOKEN_IN)
                o = cm.unit_price("llm", UNIT_TOKEN_OUT)
                if i is None or o is None or (cfg.get("pricing") or {}).get("llm_price_endpoint") != settings["base_url"]:
                    raise BudgetExceeded("为当前 LLM 端点配置对应价格后再进行付费请求")
                # UTF-8 字节数作为保守输入上界；输出由 max_tokens 限制。
                cm.require_budget(len(json.dumps(messages, ensure_ascii=False).encode()) * i
                                  + 128 * i + max_tokens * o, what="导演分析")

            def after_call(usage, settings):
                if loopback(settings):
                    for key, unit in (("prompt_tokens", UNIT_TOKEN_IN), ("completion_tokens", UNIT_TOKEN_OUT)):
                        cm.record(stage="analyze", service="llm_relay", model=usage["model"],
                                  bucket="remote", units=usage[key], unit=unit, price=None,
                                  note="回环 relay 可能转发外部上游；未配单价记 UNKNOWN，不计为零")
                else:
                    cm.tokens("analyze", "llm", model=usage.get("model", ""),
                              prompt_tokens=usage["prompt_tokens"], completion_tokens=usage["completion_tokens"])
                cm.write(dirs["cost"] / "cost_ledger.json", dirs["cost"] / "COST_REPORT.md")

            if opts.reviewed_plan:
                from storyvision.core.director.atelier import validate_plan
                bible = StoryBible.model_validate_json((dirs["input"] / "approved.json").read_text("utf-8"))
                validate_plan(bible, story_text, prompt_only=opts.prompt_only, max_shots=max(180, opts.max_shots),
                              target_duration_s=opts.target_duration_s)
            elif opts.toonflow_json:
                from storyvision.adapters.toonflow import import_storyboard
                bible = import_storyboard(json.loads(Path(opts.toonflow_json).read_text("utf-8")),
                                          story_text, title=title)
            else:
                bible = analyze_chapter(story_text, config_path=opts.config_path,
                                        before_call=before_call, after_call=after_call)
        if title:
            bible.title = title
        if len(bible.shots) > opts.max_shots:
            # 超量截断会丢叙事完整性，宁可保留全部但记录
            rep.errors.append(
                f"镜头数 {len(bible.shots)} 超过 max_shots={opts.max_shots}，已全部保留"
            )
        bible_path.write_text(
            json.dumps(bible.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        rep.bible = bible
        tasks.done(opts.task_id, "analyze", output=str(bible_path),
                   elapsed=time.monotonic() - t0)
        bus.emit("stage.analyze", {"shots": len(bible.shots), "chars": len(bible.characters)})
    except Exception as e:
        tasks.fail(opts.task_id, "analyze", error=str(e))
        rep.errors.append(f"导演分析失败：{e}")
        raise
    rep.timings["analyze"] = time.monotonic() - t0

    tela_cfg = cfg.get("tela", {})
    tela_common = dict(tela_bin=tela_cfg.get("bin"), models_dir=tela_cfg.get("models_dir"),
                       checkpoint=tela_cfg.get("checkpoint"),
                       api_url=tela_cfg.get("api_url"), mode=tela_cfg.get("mode"),
                       api_timeout_s=tela_cfg.get("api_timeout_s"))
    use_comfy_kf = (opts.keyframe_backend or "tela").strip().lower() == "comfyui"
    if use_comfy_kf:
        from storyvision.core.workflow.comfy_runner import probe_comfy_server, render_keyframe_via_comfy
        if not probe_comfy_server(timeout=2.5).get("reachable"):
            rep.errors.append("本地 ComfyUI 服务未启动，关键帧自动回退到 Tela + pi-H3 1.5")
            use_comfy_kf = False

    img = None
    if not use_comfy_kf:
        image_cls = registry.get("image_backend", opts.image_backend)
        img = image_cls(**tela_common) if opts.image_backend == "tela" else image_cls()
        if getattr(img, "mode", "") == "http" and not img.health():
            st = img.http_client().service_status(include_jobs=False) if hasattr(img, "http_client") else {}
            raise RuntimeError(
                f"Tela 推理服务未就绪（{st.get('url', getattr(img, 'api_url', ''))}）："
                f"{st.get('error') or st.get('status', '不可用')}；拒绝生成（不会切换其他后端或静帧）"
            )

    global_look = (rep.bible.look.prompt() if rep.bible.look else "") or rep.bible.style or opts.style_suffix
    global_look = _locked_medium(global_look, opts)
    # 若本机同时运行了空闲 ComfyUI，且当前关键帧走 Tela，则先礼貌释放 ComfyUI 缓存显存
    if not use_comfy_kf and (opts.image_backend == "tela" or opts.video_backend == "tela"):
        try:
            from storyvision.core.workflow.comfy_runner import release_comfy_vram
            release_comfy_vram(timeout=1.5)
        except Exception:
            pass

    # ---------- 2. 角色定妆图 ----------
    t0 = time.monotonic()
    for ch in ([] if use_comfy_kf else rep.bible.characters):
        stage, sid = "character", ch.id
        if tasks.is_done(opts.task_id, stage, sid):
            ch.ref_image = str(dirs["characters"] / f"{ch.id}.png")
            continue
        if opts.reuse_only:
            raise RuntimeError(f"缺少既有character {sid}，停止无推理重剪")
        tasks.start(opts.task_id, stage, sid)
        is_female = any(k in str(ch.gender or "").lower() for k in ("女", "female", "woman", "girl"))
        gender_guard = "feminine face, smooth beardless chin, " if is_female else ""
        neg_guard = ", beard, mustache, goatee, facial hair" if is_female else ""
        prompt = (
            f"character reference sheet, full body portrait, {gender_guard}"
            f"{_char_prompt(ch)}, standing, neutral background, soft studio light, "
            f"{global_look}"
        )
        req = ImageRequest(
            prompt=prompt, negative=(", ".join(ch.forbidden) or "blurry, low quality") + neg_guard,
            kind="character", label=ch.id,
            width=opts.width, height=opts.height,
            seed=opts.shot_seeds.get(f"character:{ch.id}", _seed_of(f"{opts.task_id}:char:{ch.id}")),
            steps=opts.image_steps,
        )
        r = img.generate(req, dirs["characters"])
        if r.error or not r.path:
            tasks.fail(opts.task_id, stage, sid, r.error or "unknown")
            rep.errors.append(f"{ch.id} 定妆失败：{(r.error or '')[:200]}")
        else:
            ch.ref_image = str(r.path)
            rep.gpu_seconds += r.elapsed_s
            rep.vram_peak_gib = max(rep.vram_peak_gib, (r.peak_vram_mb or 0) / 1024)
            cm.local_gpu("character", "tela", seconds=r.elapsed_s, model="h3_int8",
                         note=f"定妆图 {ch.id}")
            tasks.done(opts.task_id, stage, sid, output=str(r.path), elapsed=r.elapsed_s)
    rep.timings["characters"] = time.monotonic() - t0

    # ---------- 2b. 角色视觉档案 + refmod ----------
    t0 = time.monotonic()
    if opts.use_identity and not use_comfy_kf:
        ident = IdentityRegistry(dirs["characters"].parent).load()
        ident.sync(rep.bible.characters, rep.bible.shots)
        if getattr(img, "mode", "") == "http":
            if rep.bible.characters and opts.ref_mode == "refmod":
                ident.notes.append(
                    "HTTP 常驻服务模式下跳过独立 tela refmod 子进程（避免抢占 8GB 显存），关键帧通过 HTTP refs 携带角色定妆图参考"
                )
        else:
            ident.ensure_refmods(tela_bin=getattr(img, "tela_bin", ""), namespace=opts.task_id)
        ident.save()
        rep.identity = ident.summary()
        ready = sum(1 for s in ident.sheets.values() if s.refmod_status == "ready")
        if ready == 0 and rep.bible.characters and opts.ref_mode == "refmod" and getattr(img, "mode", "") != "http":
            rep.errors.append(
                "refmod 全部构建失败，关键帧回退到 --ref:prompt 模式（脸部一致性会下降）"
            )
        for note in ident.notes:
            rep.errors.append(note)
    else:
        ident = None
    rep.timings["identity"] = time.monotonic() - t0

    # ---------- 3. 场景概念图 ----------
    t0 = time.monotonic()
    for sc in ([] if use_comfy_kf else rep.bible.scenes):
        stage, sid = "scene", sc.id
        if tasks.is_done(opts.task_id, stage, sid):
            sc.ref_image = str(dirs["scenes"] / f"{sc.id}.png")
            continue
        if opts.reuse_only:
            raise RuntimeError(f"缺少既有scene {sid}，停止无推理重剪")
        tasks.start(opts.task_id, stage, sid)
        prompt = (
            f"establishing shot, empty scene, no people, {sc.prompt_block()}, "
            f"{global_look}"
        )
        req = ImageRequest(
            prompt=prompt, negative="people, person, human, blurry, text",
            kind="scene", label=sc.id,
            width=opts.width, height=opts.height,
            seed=opts.shot_seeds.get(f"scene:{sc.id}", _seed_of(f"{opts.task_id}:scene:{sc.id}")),
            steps=opts.image_steps,
        )
        r = img.generate(req, dirs["scenes"])
        if r.error or not r.path:
            tasks.fail(opts.task_id, stage, sid, r.error or "unknown")
            rep.errors.append(f"{sc.id} 场景图失败：{(r.error or '')[:200]}")
        else:
            sc.ref_image = str(r.path)
            rep.gpu_seconds += r.elapsed_s
            rep.vram_peak_gib = max(rep.vram_peak_gib, (r.peak_vram_mb or 0) / 1024)
            cm.local_gpu("scene", "tela", seconds=r.elapsed_s, model="h3_int8",
                         note=f"场景概念图 {sc.id}")
            tasks.done(opts.task_id, stage, sid, output=str(r.path), elapsed=r.elapsed_s)
    rep.timings["scenes"] = time.monotonic() - t0

    # Generate only props actually bound to planned shots; keep their visual anchors local.
    prop_paths = {}
    if opts.strict_generated_assets and any(s.props for s in rep.bible.shots):
        used = {pid for s in rep.bible.shots for pid in s.props}
        for prop in rep.bible.props:
            if prop.id not in used:
                continue
            path = dirs["props"] / f"{prop.id}.png"
            if not (tasks.is_done(opts.task_id, "prop", prop.id) and path.is_file()):
                if opts.reuse_only or img is None:
                    raise RuntimeError(f"{prop.id} 缺道具底图")
                tasks.start(opts.task_id, "prop", prop.id)
                req = ImageRequest(
                    prompt=f"Single object on a neutral surface, object reference sheet without labels. "
                           f"{prop.specification}. {global_look}",
                    negative="text, people, watermark, duplicate objects",
                    kind="prop", label=prop.id, width=opts.width, height=opts.height,
                    seed=_seed_of(f"{opts.task_id}:prop:{prop.id}"), steps=opts.image_steps,
                )
                result = img.generate(req, dirs["props"])
                if result.error or not result.path:
                    reason = result.error or "未返回道具图"
                    tasks.fail(opts.task_id, "prop", prop.id, reason[:300])
                    raise RuntimeError(f"{prop.id} 道具生成失败：{reason[:200]}")
                tasks.done(opts.task_id, "prop", prop.id, output=str(result.path), elapsed=result.elapsed_s)
                rep.gpu_seconds += result.elapsed_s
                cm.local_gpu("prop", "tela", seconds=result.elapsed_s, model="h3_int8",
                             note=f"道具定型 {prop.id}")
            if path.is_file():
                prop_paths[prop.id] = path
    # ---------- 4. 关键帧 ----------
    t0 = time.monotonic()
    palette_board = None
    if opts.palette_guide and opts.image_backend == "tela" and not use_comfy_kf and opts.ref_mode != "latent":
        from storyvision.core.director.palette_board import make_palette_board
        palette_board = make_palette_board(opts.reference_style, dirs["tmp"] / "style_guides")
    input_qc: dict[str, dict] = {}
    if opts.strict_generated_assets:
        from storyvision.core.acceptance.image_asset import inspect_image
        from storyvision.core.pipeline.takes import archive
        candidates = []
        for ch in rep.bible.characters:
            if ch.ref_image and Path(ch.ref_image).is_file():
                candidates.append(("character", ch.id, Path(ch.ref_image)))
        for scene in rep.bible.scenes:
            if scene.ref_image and Path(scene.ref_image).is_file():
                candidates.append(("scene", scene.id, Path(scene.ref_image)))
        candidates.extend(("prop", pid, path) for pid, path in prop_paths.items())
        candidates.extend(("source", "", Path(path)) for path in opts.local_visual_inputs[:4] if Path(path).is_file())
        bad_inputs = []
        # Keep the identity registry in ``ident``: this loop used to reuse the
        # same name for each asset id, which shadowed IdentityRegistry and made
        # every character-bearing production fail at the first keyframe with
        # "'str' object has no attribute 'refmod_for'".
        for kind, asset_id, path in candidates:
            rel = path.relative_to(opts.workdir).as_posix() if path.is_relative_to(opts.workdir) else path.name
            try:
                row = inspect_image(path)
            except (OSError, subprocess.TimeoutExpired):
                row = {"status": "fail", "detail": "图像质检超时或失败"}
            input_qc[rel] = row
            if row["status"] == "fail":
                bad_inputs.append(rel)
                if kind in {"character", "scene", "prop"} and path.parent == dirs[{"character":"characters", "scene":"scenes", "prop":"props"}[kind]]:
                    if kind in {"character", "scene"}:
                        archive(opts.workdir, kind, asset_id, reason="未通过素材图像质检")
                    else:
                        path.replace(dirs["tmp"] / f"failed-prop-{asset_id}-{time.time_ns()}.png")
                    path.unlink(missing_ok=True)
                    tasks.fail(opts.task_id, kind, asset_id, row["detail"])
        input_qc_path = dirs["logs"] / "production_input_qc.part"
        input_qc_path.write_text(json.dumps(input_qc, ensure_ascii=False, indent=2), "utf-8")
        input_qc_path.replace(dirs["logs"] / "production_input_qc.json")
        if bad_inputs:
            raise RuntimeError("入模图片未通过技术质检：" + "、".join(bad_inputs))
    for shot in rep.bible.shots:
        stage, sid = "keyframe", shot.shot_id
        kf_path = dirs["keyframes"] / f"{shot.shot_id}.png"
        if tasks.is_done(opts.task_id, stage, sid) and kf_path.exists():
            rep.keyframes[shot.shot_id] = kf_path
            continue
        if opts.reuse_only:
            raise RuntimeError(f"缺少既有keyframe {sid}，停止无推理重剪")
        tasks.start(opts.task_id, stage, sid)
        # 参考图：本镜出场角色 + 所属场景，保证外观不随机漂移
        refs: list[Path] = []
        for cid in shot.characters:
            ch = rep.bible.char(cid)
            if ch and ch.ref_image and Path(ch.ref_image).exists():
                refs.append(Path(ch.ref_image))
        sc = rep.bible.scene(shot.scene_id)
        if sc and sc.ref_image and Path(sc.ref_image).exists():
            refs.append(Path(sc.ref_image))

        refs.extend(prop_paths[pid] for pid in shot.props if pid in prop_paths)
        for source in opts.local_visual_inputs[:4]:
            source = Path(source)
            if source.is_file():
                refs.append(source)
        if palette_board is not None:
            refs.append(palette_board)
        # 角色身份锚点：refmod 走 tela 原生角色修饰器，其余走参考图
        refmods: list[str] = []
        if ident is not None and opts.ref_mode == "refmod":
            for cid in shot.characters:
                name = ident.refmod_for(cid)
                if name:
                    refmods.append(name)

        kf_seed = (
            opts.force_seed
            if opts.preview_seed_shot == sid and opts.force_seed is not None
            else opts.shot_seeds.get(f"keyframe:{sid}", opts.shot_seeds.get(sid, _seed_of(f"{opts.task_id}:kf:{sid}")))
        )
        if use_comfy_kf:
            is_land = (opts.aspect or "").replace(" ", "") in ("16:9", "landscape") or opts.width > opts.height
            cw, ch_px = (1024, 576) if is_land else (576, 1024)
            t_kf = time.monotonic()
            try:
                out_kf = render_keyframe_via_comfy(
                    _build_keyframe_prompt(shot, rep.bible, opts),
                    kf_path,
                    negative=_negative_for(shot, rep.bible),
                    seed=kf_seed,
                    width=cw,
                    height=ch_px,
                )
                dt_kf = time.monotonic() - t_kf
                _record_keyframe_refs(dirs["logs"], wd_root=dirs["input"].parent, sid=sid, refs=refs, seed=kf_seed)
                rep.keyframes[shot.shot_id] = out_kf
                rep.gpu_seconds += dt_kf
                cm.local_gpu("keyframe", "comfyui_sdxl_lcm", seconds=dt_kf, model="sdxl_base_1.0+lcm_lora",
                             note=f"ComfyUI SDXL-LCM 关键帧 {shot.shot_id} ({cw}x{ch_px})")
                tasks.done(opts.task_id, stage, sid, output=str(out_kf), elapsed=dt_kf)
                bus.emit("stage.keyframe", {"shot_id": shot.shot_id, "path": str(out_kf)})
            except Exception as exc:
                tasks.fail(opts.task_id, stage, sid, str(exc)[:300])
                rep.errors.append(f"{shot.shot_id} ComfyUI 关键帧失败：{str(exc)[:260]}")
                shot.continuity += " [关键帧失败]"
            continue

        req = ImageRequest(
            prompt=_build_keyframe_prompt(shot, rep.bible, opts),
            negative=_negative_for(shot, rep.bible),
            kind="keyframe", label=shot.shot_id,
            refs=refs,
            ref_mode="latent" if opts.ref_mode == "latent" else "prompt",
            width=opts.width, height=opts.height,
            seed=kf_seed,
            steps=opts.image_steps,
            extra={"refmods": refmods, "refmod_strength": opts.refmod_strength},
        )
        r = img.generate(req, dirs["keyframes"])
        if r.path and not r.error:
            _record_keyframe_refs(dirs["logs"], wd_root=dirs["input"].parent, sid=sid, refs=refs, seed=kf_seed)
        if r.error or not r.path:
            tasks.fail(opts.task_id, stage, sid, r.error or "unknown")
            rep.errors.append(f"{shot.shot_id} 关键帧失败：{(r.error or '')[:300]}")
            shot.continuity += " [关键帧失败]"
        else:
            rep.keyframes[shot.shot_id] = r.path
            rep.gpu_seconds += r.elapsed_s
            rep.vram_peak_gib = max(rep.vram_peak_gib, (r.peak_vram_mb or 0) / 1024)
            cm.local_gpu("keyframe", "tela", seconds=r.elapsed_s, model="h3_int8",
                         note=f"关键帧 {shot.shot_id} refmod={len(refmods)}")
            tasks.done(opts.task_id, stage, sid, output=str(r.path), elapsed=r.elapsed_s)
            bus.emit("stage.keyframe", {"shot_id": shot.shot_id, "path": str(r.path)})
    rep.timings["keyframes"] = time.monotonic() - t0

    if opts.strict_generated_assets:
        from storyvision.core.acceptance.image_asset import inspect_image
        from storyvision.core.pipeline.takes import archive
        qc = {}
        for sid, image in list(rep.keyframes.items()):
            try:
                status = inspect_image(image)
            except (OSError, subprocess.TimeoutExpired):
                status = {"status": "fail", "detail": "图像质检超时或失败"}
            qc[sid] = status
            if status["status"] != "pass":
                archive(opts.workdir, "shot", sid, reason="关键帧未通过图像技术质检")
                tasks.fail(opts.task_id, "keyframe", sid, status["detail"])
                (dirs["keyframes"] / f"{sid}.png").unlink(missing_ok=True)
                del rep.keyframes[sid]
        tmp_qc = dirs["logs"] / "production_image_qc.part"
        tmp_qc.write_text(json.dumps(qc, ensure_ascii=False, indent=2), "utf-8")
        tmp_qc.replace(dirs["logs"] / "production_image_qc.json")
        failed = [sid for sid, status in qc.items() if status["status"] == "fail"]
        if failed:
            raise RuntimeError("首帧技术质检未通过，已保留候选版本：" + "、".join(failed))
    if opts.stop_after == "keyframes":
        if len(rep.keyframes) != len(rep.bible.shots):
            raise RuntimeError("关键帧不完整：" + "; ".join(rep.errors[-4:]))
        return

    # ---------- 5. 配音（并发预合成，长片提速 8–10×；用实际音频长度定镜头时长）----------
    t0 = time.monotonic()
    tts = registry.get("tts_backend", opts.tts_backend)()
    shot_audio: dict[str, ed.ShotAudio] = {}
    audio_meta: dict[str, dict] = {}
    speech_findings: list[delivery_gate.Finding] = []

    if not opts.reuse_only and len(rep.bible.shots) >= 3:
        from concurrent.futures import ThreadPoolExecutor

        pending_tts: list[tuple[str, Path, str, str]] = []
        for shot in rep.bible.shots:
            eff_n = "" if _is_redundant_narration(shot.narration, shot.dialogue) else shot.narration.strip()
            if eff_n:
                out_n = dirs["audio"] / f"{shot.shot_id}_narration.mp3"
                if not (out_n.exists() and out_n.stat().st_size > 2000):
                    pending_tts.append((eff_n, out_n, "旁白", ""))
            for di, dl in enumerate(shot.dialogue):
                out_d = dirs["audio"] / f"{shot.shot_id}_d{di}.mp3"
                if not (out_d.exists() and out_d.stat().st_size > 2000):
                    ch = rep.bible.char(dl.speaker) or rep.bible.char_by_name(dl.speaker)
                    pending_tts.append((
                        dl.line, out_d,
                        ch.voice if ch else "",
                        f"{ch.gender} {ch.name} {ch.appearance}" if ch else "",
                    ))
        if len(pending_tts) >= 3:
            def _run_tts(item: tuple[str, Path, str, str]) -> None:
                txt, path_out, vh, gh = item
                try:
                    tts.synthesize(txt, path_out, voice_hint=vh, gender_hint=gh)
                except Exception:
                    pass

            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(_run_tts, pending_tts))

    for shot in rep.bible.shots:
        sa = ed.ShotAudio()
        meta: dict = {"narration": None, "dialogue": []}

        # 旁白（已生成且产物在则直接复用，避免每次重跑都走网络 TTS；与本镜对白高度重复则跳过避免复读）
        eff_narration = "" if _is_redundant_narration(shot.narration, shot.dialogue) else shot.narration.strip()
        if eff_narration:
            stage, sid = "tts_narration", shot.shot_id
            out = dirs["audio"] / f"{shot.shot_id}_narration.mp3"
            cached = tasks.is_done(opts.task_id, stage, sid) and out.exists()
            if cached:
                dur = ed.probe_duration(out)
                sa.items.append(ed.AudioItem(out, start=0.15, gain_db=0.0,
                                             label="narration"))
                meta["narration"] = {"text": eff_narration, "dur": dur,
                                     "voice": "cached"}
            else:
                if opts.reuse_only:
                    raise RuntimeError(f"缺少既有旁白 {sid}，停止无推理重剪")
                tasks.start(opts.task_id, stage, sid)
                res = tts.synthesize(eff_narration, out, voice_hint="旁白")
                if res.get("path"):
                    dur = res.get("duration_s") or ed.probe_duration(out)
                    sa.items.append(ed.AudioItem(Path(res["path"]), start=0.15,
                                                 gain_db=0.0, label="narration"))
                    meta["narration"] = {"text": eff_narration, "dur": dur,
                                         "voice": res.get("voice")}
                    cm.record(stage="tts", service="edge_tts",
                              model=str(res.get("voice") or "edge"),
                              bucket="remote", units=len(eff_narration),
                              unit=UNIT_TTS_CHAR, price=0.0,
                              note="edge-tts 公开免费接口，无计费",
                              elapsed_s=res.get("elapsed_s", 0))
                    tasks.done(opts.task_id, stage, sid, output=str(out),
                               elapsed=res.get("elapsed_s", 0))
                else:
                    tasks.fail(opts.task_id, stage, sid, res.get("error", ""))
                    rep.errors.append(f"{shot.shot_id} 旁白失败：{res.get('error')}")

        # 对白：按角色固定音色
        cursor = 0.0
        if meta["narration"]:
            cursor += meta["narration"]["dur"] + 0.25
        for di, dl in enumerate(shot.dialogue):
            stage, sid = "tts_dialogue", f"{shot.shot_id}_d{di}"
            ch = rep.bible.char(dl.speaker) or rep.bible.char_by_name(dl.speaker)
            out = dirs["audio"] / f"{shot.shot_id}_d{di}.mp3"
            if tasks.is_done(opts.task_id, stage, sid) and out.exists():
                dur = ed.probe_duration(out)
                sa.items.append(ed.AudioItem(out, start=cursor, gain_db=1.0,
                                             label=f"dlg{di}"))
                meta["dialogue"].append({
                    "speaker": dl.speaker, "line": dl.line, "dur": dur,
                    "voice": "cached", "start": cursor,
                })
                cursor += dur + 0.2
                continue
            if opts.reuse_only:
                raise RuntimeError(f"缺少既有对白 {sid}，停止无推理重剪")
            tasks.start(opts.task_id, stage, sid)
            res = tts.synthesize(
                dl.line, out,
                voice_hint=ch.voice if ch else "",
                gender_hint=f"{ch.gender} {ch.name} {ch.appearance}" if ch else "",
            )
            if res.get("path"):
                dur = res.get("duration_s") or ed.probe_duration(out)
                sa.items.append(ed.AudioItem(Path(res["path"]), start=cursor, gain_db=1.0,
                                             label=f"dlg{di}"))
                meta["dialogue"].append({
                    "speaker": dl.speaker, "line": dl.line, "dur": dur,
                    "voice": res.get("voice"), "start": cursor,
                })
                cursor += dur + 0.2
                cm.record(stage="tts", service="edge_tts", model=str(res.get("voice") or "edge"),
                          bucket="remote", units=len(dl.line), unit=UNIT_TTS_CHAR,
                          price=0.0, note="edge-tts 公开免费接口，无计费",
                          elapsed_s=res.get("elapsed_s", 0))
                tasks.done(opts.task_id, stage, sid, output=str(out),
                           elapsed=res.get("elapsed_s", 0))
            else:
                tasks.fail(opts.task_id, stage, sid, res.get("error", ""))
                rep.errors.append(f"{shot.shot_id} 对白{di} 失败：{res.get('error')}")

        if opts.reviewed_plan:
            shot_id = shot.shot_id
            expected = {"narration": ("旁白", "tts_narration", shot_id)} if eff_narration else {}
            expected.update({f"dlg{di}": (f"第 {di + 1} 条对白", "tts_dialogue", f"{shot_id}_d{di}")
                             for di in range(len(shot.dialogue))})
            sources = {item.label: item.path for item in sa.items}
            for label, (name, stage, task_shot) in expected.items():
                speech = sources.get(label)
                status = delivery_gate.speech_status(speech)
                if status == "ready":
                    continue
                why = "探测超时" if status == "timeout" else "缺失或无法读取"
                detail = f"{name}{why}，请重试配音"
                if speech is not None and status == "unavailable":
                    tasks.fail(opts.task_id, stage, task_shot, detail)
                speech_findings.append(delivery_gate.Finding(shot_id, f"speech_{status}", detail))
        shot_audio[shot.shot_id] = sa
        audio_meta[shot.shot_id] = meta
    rep.timings["tts"] = time.monotonic() - t0

    (dirs["logs"] / "audio_meta.json").write_text(
        json.dumps(audio_meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if speech_findings:
        delivery_gate.verdict(dirs["logs"] / "delivery_gate.json", phase="speech",
                              shot_count=len(rep.bible.shots), findings=speech_findings)

    # 若刚使用 ComfyUI 渲染关键帧，进入 Tela 视频阶段前先释放 ComfyUI 显存
    if use_comfy_kf and opts.video_backend == "tela" and opts.render_mode != "fast_25d":
        try:
            from storyvision.core.workflow.comfy_runner import release_comfy_vram
            release_comfy_vram(timeout=2.0)
        except Exception:
            pass

    # ---------- 6. 视频片段 ----------
    t0 = time.monotonic()
    vid = None
    strict_http = False
    if opts.enable_i2v:
        try:
            video_cls = registry.get("video_backend", opts.video_backend)
            vid = video_cls(**tela_common, dwd_adapter=tela_cfg.get("dwd_adapter"),
                            steps=opts.video_steps or int(tela_cfg.get("steps", 2))) if opts.video_backend == "tela" else video_cls()
            strict_http = getattr(vid, "mode", "") == "http"
            if not vid.health():
                if strict_http:
                    st = vid.http_client().service_status(include_jobs=False) if hasattr(vid, "http_client") else {}
                    raise RuntimeError(
                        f"Tela 推理服务未就绪（{st.get('url', getattr(vid, 'api_url', ''))}）："
                        f"{st.get('error') or st.get('status', '不可用')}；拒绝生成视频（不会切换 CLI/静态图/其他后端）"
                    )
                rep.errors.append(f"{opts.video_backend} 未就绪，视频将降级为图片运动")
        except KeyError:
            rep.errors.append(f"视频后端 {opts.video_backend} 未注册，回退关键帧动态化")
            vid = None

    def _emit_sub(substage: str, pct: int, eta_s: float | None, detail: str) -> None:
        if callable(opts.progress_cb):
            try:
                opts.progress_cb(substage, pct, eta_s, detail)
            except Exception:
                pass

    shot_durs: dict[str, float] = {}
    shot_tempo: dict[str, float] = {}
    for shot in rep.bible.shots:
        # 音频先行时间线（Audio-First）：严贴真实语音时长，不拉长造成空白死寂，也不强压长台词成加速播报！
        audio_len = shot_audio[shot.shot_id].total()
        if audio_len > 0:
            want = max(min(shot.duration, audio_len + 1.4), audio_len + 0.50)
            dur = min(max(want, 2.0), 12.0)
        else:
            # 纯氛围/无语音镜头控制在 2.0–4.2s 黄金节奏内
            dur = min(max(shot.duration, 2.0), 4.2)
        shot_durs[shot.shot_id] = round(dur, 2)
        # 仅当单条语音实在超过 12s 上限时轻度加速（上限 1.18x），平时保持 1.0 原声自然语速
        if audio_len > 0 and audio_len > dur - 0.18:
            shot_tempo[shot.shot_id] = round(min(audio_len / max(dur - 0.22, 0.5), 1.18), 4)
        else:
            shot_tempo[shot.shot_id] = 1.0

    if opts.target_duration_s is not None:
        ordered_shots = rep.bible.shots
        fitted = ed.fit_picture_duration(
            [s.duration for s in ordered_shots],
            [shot_audio[s.shot_id].total() for s in ordered_shots],
            [s.transition for s in ordered_shots[:-1]],
            opts.target_duration_s, opts.fps,
        )
        for sh, seconds in zip(ordered_shots, fitted):
            shot_durs[sh.shot_id] = seconds
            shot_tempo[sh.shot_id] = 1.0

    # Hybrid 智能混动分镜路由：核心人物/对白/动作/高潮镜由 Tela + pi-H3 1.5 真视频扩散渲染，
    # 过渡/叙事镜由 ComfyUI 风格 2.5D 电影运镜引擎极速渲染（提速 2–10× 且保持核心动态质感）。
    render_mode = (opts.render_mode or "tela_full").strip().lower()
    hybrid_tela_ids: set[str] = set()
    if render_mode == "hybrid":
        total_n = len(rep.bible.shots)
        if total_n <= 3:
            hybrid_tela_ids = {s.shot_id for s in rep.bible.shots}
        elif total_n > 20:
            # 长片模式（20–180 镜）：均匀分布精选 hero_tela_max 个（默认 12 个）高潮特写/关键动作镜交由 Tela + pi-H3 1.5，
            # 优先选时长 <= 7.5s 的镜头，配合平滑慢放彻底告别尾帧定格，同时让 15 分钟剧场版在 30 分钟内端到端出片！
            cap = max(4, min(total_n, int(opts.hero_tela_max or 12)))
            step = total_n / float(cap)
            for k in range(cap):
                lo = int(k * step)
                hi = min(total_n, max(lo + 1, int((k + 1) * step)))
                bucket = rep.bible.shots[lo:hi]
                # 优先挑本段内特写/近景/有对白且时长适中（<=7.5s）的高潮镜
                def _hero_score(sh: Shot) -> tuple[int, int, float]:
                    sz = str(sh.shot_size or "")
                    d_sh = shot_durs.get(sh.shot_id, 4.0)
                    short_ok = 1 if d_sh <= 7.5 else 0
                    drama = (2 if any(w in sz for w in ("特写", "近景", "close")) else 0) + (1 if sh.dialogue else 0)
                    return (short_ok, drama, -abs(d_sh - 5.0))
                pick = max(bucket, key=_hero_score)
                hybrid_tela_ids.add(pick.shot_id)
        else:
            for idx_s, s in enumerate(rep.bible.shots):
                size_s = str(s.shot_size or "")
                is_hero = (
                    idx_s == 0
                    or idx_s == total_n - 1
                    or bool(s.dialogue)
                    or any(k in size_s for k in ("特写", "近景", "close"))
                    or (idx_s % 2 == 0)
                )
                if is_hero:
                    hybrid_tela_ids.add(s.shot_id)
            # Ensure at least half of shots run on Tela + pi-H3 1.5 for short films
            for s in rep.bible.shots:
                if len(hybrid_tela_ids) >= (total_n + 1) // 2:
                    break
                hybrid_tela_ids.add(s.shot_id)

    if len(rep.keyframes) != len(rep.bible.shots):
        raise RuntimeError("关键帧不完整；已保留完成的镜头，可原地恢复，未导出缺镜成片")
    clip_sources_path = dirs["logs"] / "clip_sources.json"
    clip_sources = json.loads(clip_sources_path.read_text("utf-8")) if clip_sources_path.is_file() else {}
    from hashlib import sha256
    from storyvision.core.director.motion import compile_motion

    eff_steps = int(getattr(vid, "steps", None) or opts.video_steps or tela_cfg.get("steps", 2))
    eff_sampler = str(getattr(vid, "sampler", None) or "piflow")
    eff_checkpoint = str(getattr(vid, "checkpoint", None) or tela_cfg.get("checkpoint") or "")
    eff_dwd_raw = getattr(vid, "dwd_adapter", None)
    if eff_dwd_raw is None:
        eff_dwd_raw = tela_cfg.get("dwd_adapter") or ""
    eff_dwd = Path(str(eff_dwd_raw)).name if eff_dwd_raw else ""

    for shot in rep.bible.shots:
        kf = rep.keyframes[shot.shot_id]
        dur = shot_durs[shot.shot_id]
        stage, sid = "clip", shot.shot_id
        out = dirs["clips"] / f"{shot.shot_id}.mp4"
        tail_frame = tail if (tail := dirs["keyframes"] / f"{sid}_end.png").is_file() else None
        shot_seed = (
            opts.force_seed
            if opts.force_seed is not None and sid in {opts.rework_shot, opts.preview_seed_shot}
            else opts.shot_seeds.get(f"clip:{sid}", opts.shot_seeds.get(sid, _seed_of(f"{opts.task_id}:clip:{sid}")))
        )
        if opts.reviewed_plan and opts.rework_shot != sid:
            motion_text = _locked_medium(shot.video_prompt, opts)
            if tail_frame:
                motion_text += "\nLand on the supplied ending frame without changing identity or props."
        else:
            motion_text = compile_motion(
                shot, rep.bible, seconds=dur, tail=bool(tail_frame),
                override=opts.rework_shot == sid,
            )
        digest = sha256(shot.video_prompt.encode()).hexdigest()
        motion_digest = sha256(motion_text.encode()).hexdigest()
        fingerprint, fp_detail = _clip_cache_fingerprint(
            backend=opts.video_backend,
            prompt_sha256=digest,
            motion_sha256=motion_digest,
            first_frame=kf,
            last_frame=tail_frame,
            duration_s=dur,
            width=opts.width,
            height=opts.height,
            fps=opts.fps,
            seed=shot_seed,
            sampler=eff_sampler,
            steps=eff_steps,
            checkpoint=eff_checkpoint,
            dwd_adapter=eff_dwd,
        )
        if tasks.is_done(opts.task_id, stage, sid) and out.exists():
            rep.clips[shot.shot_id] = out
            clip_sources.setdefault(sid, {"mode": "cached_unverified"})
            prev_src = clip_sources[sid]
            if opts.reuse_only:
                continue
            prev_fp = prev_src.get("input_fingerprint")
            if prev_fp is not None:
                if prev_fp == fingerprint and prev_src.get("mode") == opts.video_backend:
                    continue
            elif not opts.reviewed_plan or (
                prev_src.get("mode") == opts.video_backend
                and prev_src.get("prompt_sha256") == digest
            ):
                continue
        if opts.reuse_only:
            raise RuntimeError(f"缺少既有视频 {sid}，停止无推理重剪")
        tasks.start(opts.task_id, stage, sid)

        ok = False
        use_fast_25d = (render_mode == "fast_25d") or (render_mode == "hybrid" and shot.shot_id not in hybrid_tela_ids)
        # 若使用 ComfyUI 1024x576 原生高清关键帧且交付 720p/1080p，2.5D 运镜直接渲染 720p 中间画布保留高锐度！
        is_land_out = (opts.aspect or "").replace(" ", "") in ("16:9", "landscape") or opts.width > opts.height
        canvas_w, canvas_h = (opts.width, opts.height)
        if use_comfy_kf and opts.profile in {"720p", "1080p"}:
            canvas_w, canvas_h = (1280, 720) if is_land_out else (720, 1280)
        if use_fast_25d:
            # ComfyUI-inspired 2.5D cinematic motion pass from crisp keyframe (sub-second render!)
            motion_map = {"推": "zoom_in", "缓推": "zoom_in", "拉": "zoom_out", "摇": "pan_left", "移": "pan_right", "跟": "drift"}
            motion = motion_map.get(str(shot.camera_movement or "").strip(), "drift" if (hash(sid) % 2) else "zoom_in")
            t_25d = time.monotonic()
            ed.normalize_clip(kf, out, width=canvas_w, height=canvas_h,
                              fps=opts.fps, duration=dur, is_image=True, motion=motion,
                              reference_style=opts.reference_style)
            dt_25d = time.monotonic() - t_25d
            ok = True
            clip_sources[sid] = {
                "mode": "hybrid_25d" if render_mode == "hybrid" else "fast_25d",
                "motion": motion,
                "prompt_sha256": digest,
                "input_fingerprint": fingerprint,
                "input_spec": fp_detail,
            }
            tasks.done(opts.task_id, stage, sid, output=str(out), elapsed=dt_25d)
        elif vid is not None and (strict_http or vid.health()):
            from storyvision.core.backends.base import RenderRequest
            from storyvision.core.shot_manager.shot import ShotCard

            # Keep Tela + pi-H3 1.5 inside its crisp 2.0-5.0s diffusion sweet spot
            # (3-4x faster and prevents late-frame drift or blackouts!)
            tela_dur = dur if opts.target_duration_s is not None else round(min(dur, 5.0), 2)
            card = ShotCard(
                shot_id=shot.shot_id, plot_basis=shot.visual or shot.action,
                framing=shot.shot_size, action=motion_text,
                duration_s=tela_dur, narration=shot.narration, is_key_shot=True,
            )
            req = RenderRequest(
                shot=card, first_frame=kf,
                last_frame=tail_frame,
                size="custom", aspect=opts.aspect,
                duration_s=tela_dur,
                extra={"out_dir": str(dirs["clips"]), "custom_wh": (opts.width, opts.height),
                       "seed": shot_seed,
                       "require_dwd": opts.video_backend == "tela", "audio_mode": "none"},
            )
            prompt_path = dirs["logs"] / f"{sid}_motion.txt"
            prompt_path.write_text(card.action, "utf-8")
            res = vid.render(req)
            if res.output and Path(res.output).exists():
                Path(res.output).replace(out)
                ok = True
                clip_sources[sid] = {
                    "mode": vid.name,
                    **res.meta,
                    "prompt_sha256": digest,
                    "input_fingerprint": fingerprint,
                    "input_spec": fp_detail,
                }
                rep.gpu_seconds += res.elapsed_s
                rep.vram_peak_gib = max(rep.vram_peak_gib, (res.peak_vram_mb or 0) / 1024)
                if vid.name == "tela":
                    cm.local_gpu("clip", "tela", seconds=res.elapsed_s,
                                 model="minimax_h3_fl2va_int8+pi_h3_1.5_dwd",
                                 note=f"图生视频 {shot.shot_id}")
                else:
                    cm.record(stage="clip", service=vid.name, units=dur, unit="video_second",
                              elapsed_s=res.elapsed_s, note=f"替代后端 {shot.shot_id}")
                tasks.done(opts.task_id, stage, sid, output=str(out), elapsed=res.elapsed_s)
            else:
                if strict_http:
                    tasks.fail(opts.task_id, stage, sid, res.error or "Tela 推理失败")
                    raise RuntimeError(
                        f"{shot.shot_id} Tela + pi-H3 1.5 推理失败：{res.error or '缺少可用视频'}"
                    )
                if opts.rework_shot == sid or opts.reviewed_plan:
                    tasks.fail(opts.task_id, stage, sid, res.error or "缺少可用视频")
                    raise RuntimeError(f"{sid} 返工失败：{res.error or '缺少可用视频'}")
                rep.errors.append(
                    f"{shot.shot_id} 图生视频失败，降级关键帧动态化：{(res.error or '')[:200]}"
                )
        if not ok:
            if strict_http:
                tasks.fail(opts.task_id, stage, sid, "Tela 推理服务未就绪")
                raise RuntimeError(f"{sid} 渲染失败：Tela 推理服务未就绪（拒绝降级静态图）")
            if opts.rework_shot == sid or opts.reviewed_plan:
                tasks.fail(opts.task_id, stage, sid, "视频后端未就绪")
                raise RuntimeError(f"{sid} 渲染失败：视频后端未就绪")
            clip_sources[sid] = {"mode": "ken_burns", "reason": "disabled_or_failed"}
            # 降级：关键帧 + 运动镜头。报告中必须标注
            motion = {"推": "zoom_in", "拉": "zoom_out"}.get(shot.camera_movement, "hold")
            ed.normalize_clip(kf, out, width=opts.width, height=opts.height,
                              fps=opts.fps, duration=dur, is_image=True, motion=motion)
            tasks.done(opts.task_id, stage, sid, output=str(out),
                       elapsed=0.0)
        clip_sources_path.write_text(json.dumps(clip_sources, ensure_ascii=False, indent=2), "utf-8")
        rep.clips[shot.shot_id] = out
        bus.emit("stage.clip", {"shot_id": shot.shot_id, "path": str(out)})
    rep.timings["clips"] = time.monotonic() - t0

    clip_sources_path.write_text(json.dumps(clip_sources, ensure_ascii=False, indent=2), "utf-8")
    rep.clip_sources = clip_sources

    # Don't show unplayable takes for approval or let the assembler silently omit one.
    ordered = rep.bible.shots
    picture_findings = delivery_gate.check_pictures(
        [shot.shot_id for shot in ordered], rep.clips, clip_sources,
        require_video_origin=opts.reviewed_plan,
        reference_hashes=set((opts.reference_style or {}).get("reference_only_sha256", [])),
        strict_render=opts.strict_generated_assets,
    )
    if opts.private_reference_sources:
        from storyvision.core.acceptance.reference_match import scan_clips
        blocked = {f.shot_id for f in picture_findings if f.severity == "block"}
        picture_findings.extend(scan_clips(
            {sid: p for sid, p in rep.clips.items() if sid not in blocked},
            {rid: Path(p) for rid, p in opts.private_reference_sources.items()},
            dirs["tmp"] / "reference_fingerprints"))
    for finding in picture_findings:
        if finding.needs_retake:
            tasks.fail(opts.task_id, "clip", finding.shot_id, finding.detail)
    delivery_gate.verdict(dirs["logs"] / "delivery_gate.json", phase="picture",
                          shot_count=len(ordered), findings=picture_findings)
    if opts.stop_after == "clips":
        return

    # Keep the speech decision independent of the image/encoding gates.
    # No lip worker is enabled until a provider is validated for this class.
    from storyvision.core.audio.lip_route import decide
    lip_rows = []
    for shot in ordered:
        def role_id(name: str) -> str:
            role = rep.bible.char(name) or rep.bible.char_by_name(name)
            return role.id if role else name
        decision = decide(
            dialogue_speakers=[role_id(line.speaker) for line in shot.dialogue],
            visible_roles=[role_id(name) for name in shot.characters],
            animation=opts.visual_quality_style == "anime_2d",
        )
        lip_rows.append({"shot": shot.shot_id, "action": decision.action, "reason": decision.reason})
    lip_tmp = dirs["logs"] / "lip_route.part"
    lip_tmp.write_text(json.dumps(lip_rows, ensure_ascii=False, indent=2), "utf-8")
    lip_tmp.replace(dirs["logs"] / "lip_route.json")

    # ---------- 7. 剪辑 ----------
    t0 = time.monotonic()
    # rplan is needed by the progress ETA hints below, before the final subtitle/export block.
    rplan = up.plan(opts.profile, opts.aspect)
    norm_dir = dirs["tmp"] / "norm"
    norm_clips: list[Path] = []
    is_land_out = (opts.aspect or "").replace(" ", "") in ("16:9", "landscape") or opts.width > opts.height
    norm_w, norm_h = (opts.width, opts.height)
    if (opts.keyframe_backend or "tela").strip().lower() == "comfyui" and opts.profile in {"720p", "1080p"}:
        norm_w, norm_h = (1280, 720) if is_land_out else (720, 1280)
    _emit_sub("normalize", 15, max(8.0, len(ordered) * 1.0), f"正在统一画幅、帧率与参考调色（0/{len(ordered)}）")
    for idx_n, shot in enumerate(ordered, 1):
        source = rep.clips[shot.shot_id]
        source_seconds = ed.probe_duration(source)
        duration = shot_durs[shot.shot_id]
        slack = source_seconds - duration
        # A native Tela clip with a real second endpoint should reach it.
        # Compress only the small 17k+5 rounding overshoot. Never pad longer
        # material to pretend the prescribed final action happened.
        tail = dirs["keyframes"] / f"{shot.shot_id}_end.png"
        preserve = (tail.is_file() and clip_sources.get(shot.shot_id, {}).get("mode") == "tela"
                    and opts.fps == 24 and ed.anchor_time_scale(source_seconds, duration, opts.fps) is not None)
        lead = 0.0 if preserve else min(.20, max(0., slack / 2))
        n = ed.normalize_clip(
            rep.clips[shot.shot_id], norm_dir / f"{shot.shot_id}.mp4",
            width=norm_w, height=norm_h, fps=opts.fps,
            duration=shot_durs[shot.shot_id], start=lead, grade="subtle", reference_style=opts.reference_style,
            is_image=False, preserve_anchors=preserve,
        )
        norm_clips.append(n)
        _emit_sub("normalize", 15 + int(idx_n / max(1, len(ordered)) * 25),
                  max(6.0, (len(ordered) - idx_n) * 0.9 + (16.0 if rplan.method == "upscale" else 8.0)),
                  f"正在统一画幅与参考调色（{idx_n}/{len(ordered)}）")

    _emit_sub("concat", 44, 14.0 if rplan.method == "upscale" else 7.0, f"正在拼接 {len(norm_clips)} 镜转场时间线…")
    transitions = [s.transition for s in ordered[:-1]]
    picture_durations = [ed.probe_duration(n) for n in norm_clips]
    # 只挪离屏旁白；可见对白保持画面内。字幕跟音频起点，不跟视觉切点。
    global_tracks: list[tuple[Path, float]] = []
    regions = []
    for sh in ordered:
        items = shot_audio[sh.shot_id].items
        tp = shot_tempo[sh.shot_id]
        regions.append((min((p.start for p in items), default=0.) / tp,
                        shot_audio[sh.shot_id].total() / tp) if items else None)
    transitions, starts, overlaps, total_dur, origins = ed.dialogue_safe_timeline(
        picture_durations, transitions, opts.fps, regions,
        [bool(sh.narration and not sh.dialogue) for sh in ordered],
        fixed_duration=opts.target_duration_s is not None,
    )
    video_path = ed.concat_with_transitions(
        norm_clips, transitions, dirs["tmp"] / "video_noaudio.mp4",
        fps=opts.fps, crf=18,
    )
    shot_starts = {sh.shot_id: t for sh, t in zip(ordered, starts)}
    speech_starts = {sh.shot_id: t for sh, t in zip(ordered, origins)}
    timeline_data = []
    for i, sh in enumerate(ordered):
        sid = sh.shot_id
        wa = ed.mix_shot_audio(
            shot_audio[sid], dirs["audio"] / f"{sid}_mix.wav",
            total_dur=max(shot_durs[sid], (regions[i] or (0., 0.))[1]+.04),
            tempo=shot_tempo[sid],
        )
        global_tracks.append((wa, origins[i]))
        timeline_data.append({"shot": sid, "picture_start": round(starts[i], 3),
                              "speech_start": round(origins[i] + regions[i][0], 3) if regions[i] else None,
                              "speech_offset_from_picture": round(origins[i] + regions[i][0] - starts[i], 3)
                              if regions[i] else None, "transition_out": transitions[i] if i < len(transitions) else None,
                              "overlap_s": round(overlaps[i], 3) if i < len(overlaps) else 0})
    (dirs["logs"] / "editorial_timeline.json").write_text(json.dumps(timeline_data, indent=2), "utf-8")
    final_voice_end = max((o+r[1] for o,r in zip(origins, regions) if r), default=0.)
    if final_voice_end > total_dur + .10:
        raise RuntimeError("对白/旁白超出画面时间线，请缩短文案或延长对应镜头")
    voice_path = ed.place_audio_tracks(
        global_tracks, dirs["audio"] / "voice_only.wav", total_dur=total_dur
    )

    # ---------- 7b. Audio Director：BGM / SFX / Ambience / 人声 分轨 ----------
    _emit_sub("audio_director", 58, 12.0 if rplan.method == "upscale" else 5.0, "正在合成配乐、环境音与语音闪避混音…")
    t_audio = time.monotonic()
    audio_path = voice_path
    if opts.enable_audio_director:
        director = AudioDirector(
            dirs["audio"].parent,
            bgm_path=opts.bgm_path,
            music_dir=opts.music_dir,
            duck_db=opts.duck_db,
            allow_synth_music=opts.allow_synth_music,
        )
        timings = [
            ShotTiming(
                shot_id=sh.shot_id, start=shot_starts[sh.shot_id],
                dur=shot_durs[sh.shot_id], emotion=sh.emotion,
                audio_text=sh.audio, transition_in=sh.transition,
                ambience_group=sh.scene_id,
            )
            for sh in ordered
        ]
        aplan = director.plan(timings)
        aplan.clamp(total_dur)
        mixed = director.render(aplan, voice_path, dirs["audio"] / "final_mix.wav")
        write_mix_report(mixed, dirs["logs"] / "mix_report.json",
                         dirs["logs"] / "mix_report.md")
        audio_path = dirs["audio"] / "final_mix.wav"
        rep.mix_path = audio_path
        rep.mix_report = mixed
        cm.local_cpu("audio_director", "synth", seconds=time.monotonic() - t_audio,
                     note="配乐/拟音/环境音合成与混音")
        if mixed["voice_to_bed_active_db"] < 6.0:
            rep.errors.append(
                f"人声与伴奏比 {mixed['voice_to_bed_active_db']}dB 低于 6dB 阈值，人声可能被压"
            )
        if mixed["synth_music_segments"] and not mixed["user_music_segments"]:
            rep.errors.append(
                "配乐全部为程序合成（音轨来源见混音报告）"
            )
    rep.timings["audio_director"] = time.monotonic() - t_audio

    # 字幕：按全局时间轴，自动拆分为电影单行短字幕（<=15 字）并严防重叠
    rplan = up.plan(opts.profile, opts.aspect)
    is_land_subs = rplan.out_width > rplan.out_height
    line_units = 32 if is_land_subs else 26
    cues: list[Cue] = []
    for i, shot in enumerate(ordered):
        start = speech_starts[shot.shot_id]
        meta = audio_meta.get(shot.shot_id, {})
        tp = shot_tempo.get(shot.shot_id, 1.0)
        if meta.get("narration"):
            d = meta["narration"]["dur"]
            cues.extend(split_cue_to_lines(
                start + 0.15 / tp, start + 0.15 / tp + d / tp,
                meta["narration"].get("text") or shot.narration, speaker="", max_units=line_units,
            ))
        for d in meta.get("dialogue", []):
            cues.extend(split_cue_to_lines(
                start + d["start"] / tp, start + (d["start"] + d["dur"]) / tp,
                d["line"], speaker=d["speaker"], max_units=line_units,
            ))
    cues = enforce_non_overlapping_cues(cues, min_gap=0.05)

    # 字幕按**交付分辨率**写 PlayRes：先烧后超分会把字糊掉
    from dataclasses import replace
    eff_out_w = norm_w if rplan.method == "native" else rplan.out_width
    eff_out_h = norm_h if rplan.method == "native" else rplan.out_height
    eff_scale = round(max(eff_out_w / norm_w, eff_out_h / norm_h), 3) if rplan.method != "native" else 1.0
    eff_note = (
        f"模型直接生成目标分辨率（{norm_w}x{norm_h}），无重采样"
        if rplan.method == "native"
        else f"生成 {norm_w}x{norm_h} → 重采样到 {eff_out_w}x{eff_out_h}（{eff_scale:.2f}x），非模型原生"
    )
    rplan = replace(rplan, gen_width=norm_w, gen_height=norm_h,
                    scale=eff_scale, out_width=eff_out_w, out_height=eff_out_h, note=eff_note)
    ass_path = write_ass(cues, dirs["subs"] / "subtitle.ass",
                         width=rplan.out_width, height=rplan.out_height)
    srt_path = write_srt(cues, dirs["subs"] / "subtitle.srt", max_units=line_units + 2)
    if rep.bible.title:
        title_dur = round(min(2.2, max(1.0, total_dur * 0.6)), 2)
        add_title_card(ass_path, rep.bible.title, width=rplan.out_width,
                       height=rplan.out_height, dur=title_dur)

    if rplan.method == "native":
        # 原生档：字幕直接烧进成片
        final = ed.mux_final(
            video_path, audio_path, ass_path, dirs["final"] / "final.mp4", crf=18
        )
    else:
        # 超分档：先出无字幕母版 → 超分 → 在目标分辨率上烧字幕
        final = ed.mux_final(
            video_path, audio_path, None, dirs["final"] / "final_master.mp4", crf=17
        )
    rep.final = final
    rep.ass = ass_path
    rep.srt = srt_path
    tasks.done(opts.task_id, "assemble", output=str(final),
               elapsed=time.monotonic() - t0)
    rep.timings["assemble"] = time.monotonic() - t0

    # ---------- 8. 封面 ----------
    t0 = time.monotonic()
    first_kf = next(iter(rep.keyframes.values()), None)
    if first_kf:
        cover = ed.make_cover(
            first_kf, rep.bible.title or "StoryVision",
            dirs["cover"] / "cover.jpg", width=opts.width, height=opts.height,
        )
        rep.cover = cover
    rep.timings["cover"] = time.monotonic() - t0

    # ---------- 8b. 分辨率：480p / 720p / 1080p（优先风格专用 AI 超分，不可用时自动降级 FFmpeg）----------
    t0 = time.monotonic()
    deliverable = final
    if rplan.method == "upscale":
        vq_engine = (opts.visual_quality_engine or "auto").strip().lower()
        vq_style = (opts.visual_quality_style or "auto").strip().lower()
        if vq_engine == "auto":
            try:
                import spandrel  # noqa: F401
                import torch  # noqa: F401
                vq_engine = "ai" if (vq_style != "off" and torch.cuda.is_available()) else "ffmpeg"
            except Exception:
                vq_engine = "ffmpeg"
        _emit_sub("upscale", 72, max(8.0, total_dur * 0.14), f"正在执行 {rplan.profile} 画质增强（引擎={vq_engine}, 风格={vq_style}）并烧录字幕…")
        hd = dirs["final"] / f"final_{rplan.profile}.mp4"
        try:
            up.upscale_video(
                final, hd, out_width=rplan.out_width, out_height=rplan.out_height,
                crf=16 if vq_engine == "ai" else 17, fps=opts.fps, ass_path=ass_path,
                engine=vq_engine, style=vq_style, preserve_mouth_region=opts.preserve_mouth_region,
            )
        except Exception as exc_ai:
            if vq_engine == "ai":
                rep.errors.append(f"AI 超分失败，已安全降级 FFmpeg：{exc_ai}")
                vq_engine = "ffmpeg"
                up.upscale_video(
                    final, hd, out_width=rplan.out_width, out_height=rplan.out_height,
                    crf=17, fps=opts.fps, ass_path=ass_path, engine="ffmpeg",
                )
            else:
                raise
        metrics = up.visual_metrics(final, hd, tmp=dirs["tmp"] / "metrics")
        up.write_resolution_report(
            rplan, final, hd, metrics,
            dirs["qc"] / "resolution_report.json",
            dirs["qc"] / "resolution_report.md",
        )
        deliverable = hd
        rep.resolution = {
            "profile": rplan.profile,
            "method": rplan.method,
            "engine": vq_engine,
            "style": vq_style,
            "gen": f"{rplan.gen_width}x{rplan.gen_height}",
            "out": f"{rplan.out_width}x{rplan.out_height}",
            "scale": rplan.scale,
            "sharpness_ratio": metrics.get("sharpness_ratio_mean"),
            "verdict": metrics.get("verdict"),
            "is_native": False,
        }
    else:
        rep.resolution = {
            "profile": rplan.profile, "method": "native",
            "gen": f"{rplan.gen_width}x{rplan.gen_height}",
            "out": f"{rplan.out_width}x{rplan.out_height}",
            "scale": 1.0, "is_native": True,
        }
    rep.timings["resolution"] = time.monotonic() - t0

    # ---------- 8c. 全链路真实分辨率追踪（基于 ffprobe，绝不伪造）----------
    try:
        from storyvision.visual_quality.encoding import probe_video as _vq_probe

        trace_stages: list[dict] = []
        if first_kf and first_kf.exists():
            kf_info = up.probe(first_kf)
            trace_stages.append({"stage": "keyframe_first", "path": str(first_kf), **kf_info})
        first_clip = next(iter(rep.clips.values()), None)
        if first_clip and first_clip.exists():
            trace_stages.append({"stage": "native_clip_first", "path": str(first_clip), **_vq_probe(first_clip).to_dict()})
        if final and final.exists():
            trace_stages.append({"stage": "assembled_native", "path": str(final), **_vq_probe(final).to_dict()})
        if deliverable and deliverable.exists() and deliverable != final:
            trace_stages.append({"stage": "deliverable_enhanced", "path": str(deliverable), **_vq_probe(deliverable).to_dict()})
        trace_payload = {
            "requested_profile": opts.profile,
            "native_hd": opts.native_hd,
            "configured_gen_size": f"{opts.width}x{opts.height}",
            "visual_quality_style": opts.visual_quality_style,
            "resolution_summary": rep.resolution,
            "stages": trace_stages,
        }
        (dirs["logs"] / "resolution_trace.json").write_text(
            json.dumps(trace_payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass

    # ---------- 9. QC（对交付版本做检查，不是对中间版本）----------
    _emit_sub("qc", 88, max(4.0, total_dur * 0.05), "正在执行音画技术质检与打包 OTIO 工程…")
    t0 = time.monotonic()
    has_voice = any(shot_audio[sh.shot_id].items for sh in ordered)
    allow_silent = (not opts.enable_audio_director) and (not has_voice)
    qc = run_full_qc(deliverable, ass=ass_path, keyframes=list(rep.keyframes.values())[:4], allow_silent=allow_silent)
    if opts.target_duration_s is not None:
        streams = ed.probe_streams(deliverable)
        video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        try:
            actual = float(video_stream["duration"])
        except (KeyError, TypeError, ValueError):
            actual = 0.
        target = opts.target_duration_s
        duration_ok = actual > 0 and abs(actual - target) <= (1 / opts.fps + 1e-6)
        qc.add("目标时长", "PASS" if duration_ok else "FAIL",
               f"目标 {target:.3f} s / 画面 {actual:.3f} s（误差上限一帧）")
    qc_json = dirs["qc"] / "qc_report.json"
    grounded = sum(bool(shot.source_text and shot.source_text in story_text) for shot in ordered)
    qc.add("内容审片", "WARN", "技术检查不覆盖动作完成、道具连续、表演或叙事，输出仍待内容审片")
    qc.add("原文引用", "PASS" if grounded == len(ordered) else "WARN",
           f"{grounded}/{len(ordered)} 镜有可精确定位的原文摘录")
    qc.write(qc_json, dirs["qc"] / "qc_report.md")
    rep.qc_ok = qc.ok
    rep.qc_json = qc_json
    if not qc.ok:
        rep.errors.extend(f"QC失败 {c.name}: {c.detail}" for c in qc.failed)
    rep.timings["qc"] = time.monotonic() - t0

    # The editable handoff is optional: a ZIP/disk error must not invalidate the MP4.
    try:
        export_handoff(
            opts.workdir, title=bible.title,
            shots=[(shot.shot_id, path, max(2, round(d * opts.fps)))
                   for shot, path, d in zip(ordered, norm_clips, picture_durations)],
            transitions=transitions, overlaps=[round(o * opts.fps) for o in overlaps],
            fps=opts.fps, audio=audio_path, srt=srt_path, ass=ass_path, qc_ok=rep.qc_ok,
        )
        rep.edit_bundle = True
    except (OSError, ValueError) as exc:
        rep.errors.append(f"剪辑工程包未生成：{exc}")

    # ---------- 10. 成本与性能报告 ----------
    try:
        wd = dirs["input"].parent
        nbytes = sum(f.stat().st_size for f in wd.rglob("*") if f.is_file())
        cm.storage("output", nbytes=nbytes, note=f"{bible.title or 'task'} 产物")
    except OSError:
        pass
    totals = cm.totals()
    cm.write(dirs["cost"] / "cost_ledger.json", dirs["cost"] / "COST_REPORT.md")
    rep.cost = float(totals["total_known_cost"])
    rep.cost_totals = totals
    ledger_gpu_s = float(totals.get("local_gpu_seconds") or 0.0)
    if ledger_gpu_s > rep.gpu_seconds:
        rep.gpu_seconds = ledger_gpu_s
    if totals["unknown_entries"]:
        rep.errors.append(
            f"{totals['unknown_entries']} 项服务价格未知（UNKNOWN），未计入金额"
        )
    if totals["budget_exceeded"]:
        rep.errors.append(f"远程 API 成本已超预算 {totals['budget_cny']} 元")

    rep.timings["total"] = time.monotonic() - t_all
    perf = {
        "task_id": opts.task_id,
        "stages_s": {k: round(v, 2) for k, v in rep.timings.items()},
        "gpu_seconds": round(rep.gpu_seconds, 1),
        "peak_vram_gib": round(rep.vram_peak_gib, 2),
        "shots": len(rep.bible.shots),
        "keyframes": len(rep.keyframes),
        "clips": len(rep.clips),
        "shot_durations": shot_durs,
        "timeline_total_s": round(total_dur, 3),
        "delivered_duration_s": round(up.probe(deliverable).get("duration") or 0.0, 3),
        "resolution": rep.resolution,
        "cost": totals,
    }
    (dirs["logs"] / "performance.json").write_text(
        json.dumps(perf, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rep.final = deliverable
    (dirs["logs"] / "production_report.json").write_text(
        json.dumps(rep.summary(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
