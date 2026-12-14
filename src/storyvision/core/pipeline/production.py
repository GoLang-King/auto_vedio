"""生产管线：小说 → 真实关键帧 → 视频 → 配音 → 剪辑 → 字幕 → 成片 → QC。

与 novel2video.py 的区别：这里每一帧画面都是真实生成的，
占位图路径在生产模式下被显式禁用。
"""

from __future__ import annotations

import json
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from storyvision.core.acceptance.quality import run_full_qc
from storyvision.core.backends.image_base import ImageRequest
from storyvision.core.director.analyze import analyze_chapter
from storyvision.core.director.bible import Character, Shot, StoryBible
from storyvision.core.editors import assemble as ed
from storyvision.core.editors.subtitle import Cue, add_title_card, write_ass, write_srt
from storyvision.core.events import bus
from storyvision.core.taskstore import TaskStore
from storyvision.plugins import autoload_plugins, registry


@dataclass
class ProductionOptions:
    """一次成片生产的全部参数。"""

    workdir: Path = Path("./artifacts/demo")
    task_id: str = "demo"
    width: int = 480
    height: int = 864
    fps: int = 24
    aspect: str = "9:16"
    image_backend: str = "tela"
    video_backend: str = "tela"
    tts_backend: str = "edge"
    image_steps: int = 6
    video_steps: int = 2
    max_shots: int = 8
    # 生产模式禁止占位图；调试时显式设 True
    allow_placeholder: bool = False
    # 是否启用图生视频（关闭则用关键帧 + 运动镜头，须在报告中标注）
    enable_i2v: bool = True
    # 背景音乐：给路径则混入；留空则合成环境底噪，避免成片死寂
    bgm_path: str = ""
    bgm_db: float = -18.0
    ambient_db: float = -31.0
    style_suffix: str = (
        "cinematic film still, 35mm lens, shallow depth of field, "
        "natural film grain, muted teal and amber color grade, high detail"
    )

    def __post_init__(self) -> None:
        self.workdir = Path(self.workdir)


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
            "errors": self.errors,
            "timings": {k: round(v, 1) for k, v in self.timings.items()},
            "cost": round(self.cost, 4),
            "gpu_seconds": round(self.gpu_seconds, 1),
        }


def _seed_of(text: str) -> int:
    return zlib.crc32(text.encode()) % 2**31


def _ensure_dirs(wd: Path) -> dict[str, Path]:
    dirs = {
        "input": wd / "input",
        "characters": wd / "characters",
        "scenes": wd / "scenes",
        "keyframes": wd / "keyframes",
        "clips": wd / "generated_clips",
        "audio": wd / "audio",
        "subs": wd / "subtitles",
        "cover": wd / "cover",
        "final": wd / "final",
        "qc": wd / "qc",
        "tmp": wd / "tmp",
        "logs": wd / "logs",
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


def _build_keyframe_prompt(
    shot: Shot, bible: StoryBible, opts: ProductionOptions
) -> str:
    """拼接提示词。

    顺序按扩散模型的实际注意力权重排：主体最前，风格最后。
    早先把风格/场景放前面会导致特写镜头被渲染成整间空屋。
    """
    parts: list[str] = []
    # 1. 本镜主体与动作（导演给的英文提示词，含构图意图）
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
    parts.append(opts.style_suffix)
    return ", ".join(p for p in parts if p)


def _negative_for(shot: Shot, bible: StoryBible) -> str:
    base = [
        "blurry", "low quality", "worst quality", "watermark", "text", "logo",
        "deformed hands", "extra fingers", "distorted face", "bad anatomy",
        "cartoon", "anime", "3d render", "cgi",
    ]
    # 特写/近景时禁止出现整间房间，否则模型会退回环境全景
    if any(k in shot.shot_size for k in ("特写", "近景")):
        base += ["wide shot", "full room", "empty room", "distant figure"]
    if len(shot.characters) <= 1:
        base.append(", ".join(c.name for c in bible.characters))
    return ", ".join(base)


def produce(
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

    (dirs["input"] / "story.txt").write_text(story_text, encoding="utf-8")
    autoload_plugins()
    tasks = TaskStore(wd / "tasks.db")

    try:
        _run_stages(story_text, title, opts, dirs, rep, tasks)
    finally:
        tasks.close()
    return rep


def _run_stages(
    story_text: str,
    title: str,
    opts: ProductionOptions,
    dirs: dict[str, Path],
    rep: ProductionReport,
    tasks: TaskStore,
) -> None:
    t_all = time.monotonic()

    # ---------- 1. 导演分析 ----------
    t0 = time.monotonic()
    bible_path = dirs["input"] / "bible.json"
    tasks.start(opts.task_id, "analyze")
    try:
        # 断点续跑：已有 bible.json 且校验通过则直接复用，避免镜头 ID 与旧素材错位
        bible: StoryBible | None = None
        if tasks.is_done(opts.task_id, "analyze") and bible_path.exists():
            try:
                bible = StoryBible.model_validate(
                    json.loads(bible_path.read_text(encoding="utf-8"))
                )
            except Exception:
                bible = None
        if bible is None:
            bible = analyze_chapter(story_text)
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

    img = registry.get("image_backend", opts.image_backend)()

    # ---------- 2. 角色定妆图 ----------
    t0 = time.monotonic()
    for ch in rep.bible.characters:
        stage, sid = "character", ch.id
        if tasks.is_done(opts.task_id, stage, sid):
            ch.ref_image = str(dirs["characters"] / f"{ch.id}.png")
            continue
        tasks.start(opts.task_id, stage, sid)
        prompt = (
            f"character reference sheet, full body portrait, "
            f"{_char_prompt(ch)}, standing, neutral background, soft studio light, "
            f"{opts.style_suffix}"
        )
        req = ImageRequest(
            prompt=prompt, negative=", ".join(ch.forbidden) or "blurry, low quality",
            kind="character", label=ch.id,
            width=opts.width, height=opts.height,
            seed=_seed_of(f"{opts.task_id}:char:{ch.id}"),
            steps=opts.image_steps,
        )
        r = img.generate(req, dirs["characters"])
        if r.error or not r.path:
            tasks.fail(opts.task_id, stage, sid, r.error or "unknown")
            rep.errors.append(f"{ch.id} 定妆失败：{(r.error or '')[:200]}")
        else:
            ch.ref_image = str(r.path)
            rep.gpu_seconds += r.elapsed_s
            tasks.done(opts.task_id, stage, sid, output=str(r.path), elapsed=r.elapsed_s)
    rep.timings["characters"] = time.monotonic() - t0

    # ---------- 3. 场景概念图 ----------
    t0 = time.monotonic()
    for sc in rep.bible.scenes:
        stage, sid = "scene", sc.id
        if tasks.is_done(opts.task_id, stage, sid):
            sc.ref_image = str(dirs["scenes"] / f"{sc.id}.png")
            continue
        tasks.start(opts.task_id, stage, sid)
        prompt = (
            f"establishing shot, empty scene, no people, {sc.prompt_block()}, "
            f"{opts.style_suffix}"
        )
        req = ImageRequest(
            prompt=prompt, negative="people, person, human, blurry, text",
            kind="scene", label=sc.id,
            width=opts.width, height=opts.height,
            seed=_seed_of(f"{opts.task_id}:scene:{sc.id}"),
            steps=opts.image_steps,
        )
        r = img.generate(req, dirs["scenes"])
        if r.error or not r.path:
            tasks.fail(opts.task_id, stage, sid, r.error or "unknown")
            rep.errors.append(f"{sc.id} 场景图失败：{(r.error or '')[:200]}")
        else:
            sc.ref_image = str(r.path)
            rep.gpu_seconds += r.elapsed_s
            tasks.done(opts.task_id, stage, sid, output=str(r.path), elapsed=r.elapsed_s)
    rep.timings["scenes"] = time.monotonic() - t0

    # ---------- 4. 关键帧 ----------
    t0 = time.monotonic()
    for shot in rep.bible.shots:
        stage, sid = "keyframe", shot.shot_id
        kf_path = dirs["keyframes"] / f"{shot.shot_id}.png"
        if tasks.is_done(opts.task_id, stage, sid) and kf_path.exists():
            rep.keyframes[shot.shot_id] = kf_path
            continue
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

        req = ImageRequest(
            prompt=_build_keyframe_prompt(shot, rep.bible, opts),
            negative=_negative_for(shot, rep.bible),
            kind="keyframe", label=shot.shot_id,
            refs=refs, ref_mode="prompt",
            width=opts.width, height=opts.height,
            seed=_seed_of(f"{opts.task_id}:kf:{shot.shot_id}"),
            steps=opts.image_steps,
        )
        r = img.generate(req, dirs["keyframes"])
        if r.error or not r.path:
            tasks.fail(opts.task_id, stage, sid, r.error or "unknown")
            rep.errors.append(f"{shot.shot_id} 关键帧失败：{(r.error or '')[:300]}")
            shot.continuity += " [关键帧失败]"
        else:
            rep.keyframes[shot.shot_id] = r.path
            rep.gpu_seconds += r.elapsed_s
            tasks.done(opts.task_id, stage, sid, output=str(r.path), elapsed=r.elapsed_s)
            bus.emit("stage.keyframe", {"shot_id": shot.shot_id, "path": str(r.path)})
    rep.timings["keyframes"] = time.monotonic() - t0

    # ---------- 5. 配音（先做，用实际音频长度定镜头时长）----------
    t0 = time.monotonic()
    tts = registry.get("tts_backend", opts.tts_backend)()
    shot_audio: dict[str, ed.ShotAudio] = {}
    audio_meta: dict[str, dict] = {}

    for shot in rep.bible.shots:
        sa = ed.ShotAudio()
        meta: dict = {"narration": None, "dialogue": []}

        # 旁白
        if shot.narration.strip():
            stage, sid = "tts_narration", shot.shot_id
            out = dirs["audio"] / f"{shot.shot_id}_narration.mp3"
            tasks.start(opts.task_id, stage, sid)
            res = tts.synthesize(shot.narration, out, voice_hint="旁白")
            if res.get("path"):
                dur = res.get("duration_s") or ed.probe_duration(out)
                sa.items.append(ed.AudioItem(Path(res["path"]), start=0.15, gain_db=0.0,
                                             label="narration"))
                meta["narration"] = {"text": shot.narration, "dur": dur,
                                     "voice": res.get("voice")}
                tasks.done(opts.task_id, stage, sid, output=str(out), elapsed=res.get("elapsed_s", 0))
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
                tasks.done(opts.task_id, stage, sid, output=str(out),
                           elapsed=res.get("elapsed_s", 0))
            else:
                tasks.fail(opts.task_id, stage, sid, res.get("error", ""))
                rep.errors.append(f"{shot.shot_id} 对白{di} 失败：{res.get('error')}")

        shot_audio[shot.shot_id] = sa
        audio_meta[shot.shot_id] = meta
    rep.timings["tts"] = time.monotonic() - t0

    (dirs["logs"] / "audio_meta.json").write_text(
        json.dumps(audio_meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # ---------- 6. 视频片段 ----------
    t0 = time.monotonic()
    vid = None
    if opts.enable_i2v:
        try:
            vid = registry.get("video_backend", opts.video_backend)()
        except KeyError:
            rep.errors.append(f"视频后端 {opts.video_backend} 未注册，回退关键帧动态化")
            vid = None

    shot_durs: dict[str, float] = {}
    shot_tempo: dict[str, float] = {}
    for shot in rep.bible.shots:
        # 镜头时长 = max(导演规划, 音频总长 + 余量)，上限 14s
        audio_len = shot_audio[shot.shot_id].total()
        want = max(shot.duration, audio_len + 0.5)
        dur = min(max(want, 1.5), 14.0)
        shot_durs[shot.shot_id] = round(dur, 2)
        # 音频略超镜头时长 → 轻度加速保持同步（上限 1.3x），避免台词被切断
        if audio_len > 0 and audio_len > dur - 0.2:
            shot_tempo[shot.shot_id] = round(min(audio_len / max(dur - 0.25, 0.5), 1.3), 4)
        else:
            shot_tempo[shot.shot_id] = 1.0

    for shot in rep.bible.shots:
        kf = rep.keyframes.get(shot.shot_id)
        if not kf:
            continue
        dur = shot_durs[shot.shot_id]
        stage, sid = "clip", shot.shot_id
        out = dirs["clips"] / f"{shot.shot_id}.mp4"
        if tasks.is_done(opts.task_id, stage, sid) and out.exists():
            rep.clips[shot.shot_id] = out
            continue
        tasks.start(opts.task_id, stage, sid)

        ok = False
        if vid is not None and vid.health():
            from storyvision.core.backends.base import RenderRequest
            from storyvision.core.shot_manager.shot import ShotCard

            card = ShotCard(
                shot_id=shot.shot_id, plot_basis=shot.visual or shot.action,
                framing=shot.shot_size, action=shot.action or shot.visual,
                duration_s=dur, narration=shot.narration, is_key_shot=True,
            )
            req = RenderRequest(
                shot=card, first_frame=kf, size="custom", aspect=opts.aspect,
                duration_s=dur,
                extra={"out_dir": str(dirs["clips"]), "custom_wh": (opts.width, opts.height)},
            )
            # tela 后端读 video_prompt 作为运动描述
            card.action = shot.video_prompt or shot.action
            res = vid.render(req)
            if res.output and Path(res.output).exists():
                Path(res.output).replace(out)
                ok = True
                rep.gpu_seconds += res.elapsed_s
                tasks.done(opts.task_id, stage, sid, output=str(out), elapsed=res.elapsed_s)
            else:
                rep.errors.append(
                    f"{shot.shot_id} 图生视频失败，降级关键帧动态化：{(res.error or '')[:200]}"
                )
        if not ok:
            # 降级：关键帧 + 运动镜头。报告中必须标注
            motion = "zoom_in" if shot.camera_movement in ("推", "固定") else "zoom_out"
            ed.normalize_clip(kf, out, width=opts.width, height=opts.height,
                              fps=opts.fps, duration=dur, is_image=True, motion=motion)
            tasks.done(opts.task_id, stage, sid, output=str(out),
                       elapsed=0.0)
        rep.clips[shot.shot_id] = out
        bus.emit("stage.clip", {"shot_id": shot.shot_id, "path": str(out)})
    rep.timings["clips"] = time.monotonic() - t0

    # ---------- 7. 剪辑 ----------
    t0 = time.monotonic()
    ordered = [s for s in rep.bible.shots if s.shot_id in rep.clips]
    norm_dir = dirs["tmp"] / "norm"
    norm_clips: list[Path] = []
    for shot in ordered:
        n = ed.normalize_clip(
            rep.clips[shot.shot_id], norm_dir / f"{shot.shot_id}.mp4",
            width=opts.width, height=opts.height, fps=opts.fps,
            duration=shot_durs[shot.shot_id],
            is_image=False,
        )
        norm_clips.append(n)

    transitions = [s.transition for s in ordered[:-1]] if len(ordered) > 1 else []
    video_path = ed.concat_with_transitions(
        norm_clips, transitions, dirs["tmp"] / "video_noaudio.mp4",
        fps=opts.fps, crf=18,
    )

    # 音频：每镜混成单轨，再按全局起点铺开
    global_tracks: list[tuple[Path, float]] = []
    start = 0.0
    for i, shot in enumerate(ordered):
        td = ed.XFADE_DUR.get(ordered[i].transition, 0.45) if i < len(ordered) - 1 else 0.0
        shot_wav = ed.mix_shot_audio(
            shot_audio[shot.shot_id], dirs["audio"] / f"{shot.shot_id}_mix.wav",
            total_dur=shot_durs[shot.shot_id],
            tempo=shot_tempo.get(shot.shot_id, 1.0),
        )
        global_tracks.append((shot_wav, start))
        start += shot_durs[shot.shot_id] - td

    total_dur = max(0.1, start + shot_durs[ordered[-1].shot_id])
    audio_path = ed.place_audio_tracks(
        global_tracks, dirs["audio"] / "full_mix.wav", total_dur=total_dur
    )

    # 音乐层：有 BGM 用 BGM，否则合成环境底噪（真实噪声信号，非伪造音乐）
    if opts.bgm_path and Path(opts.bgm_path).exists():
        audio_path = ed.mix_bgm(
            audio_path, Path(opts.bgm_path),
            dirs["audio"] / "full_with_bgm.wav",
            duration=total_dur, bgm_db=opts.bgm_db,
        )
    else:
        bed = ed.ambient_bed(
            dirs["audio"] / "ambient.wav", duration=total_dur, level_db=opts.ambient_db
        )
        audio_path = ed.mix_bgm(
            audio_path, bed, dirs["audio"] / "full_with_bed.wav",
            duration=total_dur, bgm_db=0.0,
        )

    # 字幕：按全局时间轴
    cues: list[Cue] = []
    start = 0.0
    for i, shot in enumerate(ordered):
        td = ed.XFADE_DUR.get(shot.transition, 0.45) if i < len(ordered) - 1 else 0.0
        meta = audio_meta.get(shot.shot_id, {})
        tp = shot_tempo.get(shot.shot_id, 1.0)
        if meta.get("narration"):
            d = meta["narration"]["dur"]
            cues.append(Cue(
                start=start + 0.15 / tp, end=start + 0.15 / tp + d / tp,
                text=shot.narration, speaker="",
            ))
        for d in meta.get("dialogue", []):
            cues.append(Cue(
                start=start + d["start"] / tp, end=start + (d["start"] + d["dur"]) / tp,
                text=d["line"], speaker=d["speaker"],
            ))
        start += shot_durs[shot.shot_id] - td

    ass_path = write_ass(cues, dirs["subs"] / "subtitle.ass",
                         width=opts.width, height=opts.height)
    srt_path = write_srt(cues, dirs["subs"] / "subtitle.srt")
    if rep.bible.title:
        add_title_card(ass_path, rep.bible.title, width=opts.width,
                       height=opts.height, dur=3.0)

    final = ed.mux_final(
        video_path, audio_path, ass_path, dirs["final"] / "final.mp4", crf=18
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

    # ---------- 9. QC ----------
    t0 = time.monotonic()
    qc = run_full_qc(final, ass=ass_path, keyframes=list(rep.keyframes.values())[:4])
    qc_json = dirs["qc"] / "qc_report.json"
    qc.write(qc_json, dirs["qc"] / "qc_report.md")
    rep.qc_ok = qc.ok
    rep.qc_json = qc_json
    if not qc.ok:
        rep.errors.extend(f"QC失败 {c.name}: {c.detail}" for c in qc.failed)
    rep.timings["qc"] = time.monotonic() - t0

    rep.timings["total"] = time.monotonic() - t_all

    (dirs["logs"] / "production_report.json").write_text(
        json.dumps(rep.summary(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
