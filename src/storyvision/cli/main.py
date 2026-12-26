"""CLI 入口：storyvision novel2video / check / shots。

首版 CLI 优先（PRD 4.2）：开发快、易自动化。
"""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from storyvision.core.acceptance.technical import technical_check
from storyvision.core.shot_manager.shot import ShotCard, ShotRecord, ShotStatus
from storyvision.core.shot_manager.store import Store

app = typer.Typer(help="StoryVision —— 本地优先的小说短片制作工具", no_args_is_help=True)
from storyvision.cli.workflow import app as workflow_app
app.add_typer(workflow_app, name="workflow")
console = Console()


@app.command("resources")
def resources_cmd():
    """读取当前主机 RAM、Swap、PSI 与 GPU 资源。"""
    from storyvision.core.resources import host_resources
    from storyvision.visual_quality.gpu_lock import inspect_gpu
    console.print_json(data={"host": host_resources(), "gpu": inspect_gpu().to_dict()})


@app.command("analyze-video")
def analyze_video_cmd(video: Path, out: Path, vision: bool = False):
    """本地测量视频切点和动作候选，可显式调用已授权的视觉模型。"""
    from storyvision.core.director.reference import analyze_reference
    out.mkdir(parents=True, exist_ok=True)
    result = analyze_reference(video, out / "frames", use_vision=vision)
    path = out / "analysis.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", "utf-8")
    console.print_json(data={"analysis": str(path.resolve()), "frames": len(result["frames"]),
                             "mode": result["mode"], "vision_warning": result["vision_warning"]})


@app.command("prompt-context")
def prompt_context(manifest: Path, frame: int = typer.Option(..., min=0),
                   stop: int | None = typer.Option(None, min=1)):
    """Read shot-local actual controls at a frame or half-open frame interval."""
    from storyvision.core.director.prompt_manifest import context_at_frame
    data = json.loads(manifest.read_text("utf-8"))
    if data.get("status") != "completed":
        raise typer.BadParameter("Manifest is not a completed inference request")
    try:
        first = context_at_frame(data, frame)
        if stop is None:
            row = first
        else:
            if stop <= frame:
                raise typer.BadParameter("Stop is exclusive and must follow start")
            last = context_at_frame(data, stop - 1)
            row = {"first": first, "last_time": last["shot_local_time"],
                   "stop_exclusive": stop, "single_shot_request": True}
    except IndexError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(row, ensure_ascii=False, indent=2))


@app.command("storyboard")
def storyboard(
    video: Path,
    out: Path = typer.Option(..., help="本地分镜输出目录"),
    level: str = typer.Option("medium"),
    reviewed_csv: Path | None = typer.Option(None, help="人工复核，含景别/运镜/观察的 CSV"),
):
    from storyvision.core.director.local_storyboard import analyze
    if level not in {"low", "medium", "high"}:
        raise typer.BadParameter("支持 low、medium、high")
    result = analyze(video, out, level, reviewed_csv)
    console.print(f"{len(result['candidates'])} candidate cuts, review={result['review_state']}")


@app.command()
def init_db(db: str = typer.Option("storyvision.db", help="SQLite 路径")):
    """初始化项目数据库。"""
    Store(db)
    console.print(f"[green]initialized {db}[/green]")


@app.command("add-shot")
def add_shot(
    chapter_id: int = typer.Option(..., help="章节 ID"),
    db: str = typer.Option("storyvision.db"),
    card_json: str = typer.Option(..., help="ShotCard JSON 文件路径或内联 JSON"),
):
    """写入一张镜头卡（Instructor 结构化输出产物）。"""
    store = Store(db)
    p = Path(card_json)
    data = json.loads(p.read_text()) if p.exists() else json.loads(card_json)
    card = ShotCard.model_validate(data)
    store.upsert_shot(chapter_id, card)
    console.print(f"[green]shot {card.shot_id} saved[/green]")


@app.command("shots")
def list_shots(
    chapter_id: int = typer.Option(...),
    db: str = typer.Option("storyvision.db"),
):
    """列出章节镜头单。"""
    store = Store(db)
    table = Table(title=f"Chapter {chapter_id}")
    table.add_column("shot_id")
    table.add_column("status")
    table.add_column("backend")
    table.add_column("framing")
    table.add_column("key")
    table.add_column("narration", max_width=40)
    for card, rec in store.list_shots(chapter_id):
        table.add_row(
            card.shot_id, rec.status.value, rec.backend or "-",
            card.framing, "★" if card.is_key_shot else "", card.narration[:40],
        )
    console.print(table)


@app.command("accept")
def accept(
    shot_id: str = typer.Option(...),
    candidate: int = typer.Option(..., help="候选 ID（shots 命令查看）"),
    db: str = typer.Option("storyvision.db"),
):
    """选定候选片段（其余镜头不受影响）。"""
    store = Store(db)
    store.accept_candidate(shot_id, candidate)
    console.print(f"[green]{shot_id} accepted candidate #{candidate}[/green]")


@app.command("novel2video")
def novel2video(
    chapter: str = typer.Argument(..., help="章节文本文件路径"),
    title: str = typer.Option("", help="章节标题（默认取文件名）"),
    db: str = typer.Option("", help="SQLite 路径（默认取 storyvision.yaml 的 storage.db）"),
    out: str = typer.Option("", help="产物目录（默认取 storyvision.yaml 的 storage.artifacts）"),
    backend: str = typer.Option("", help="关键镜头视频后端：tela / wan（默认取配置）"),
    render_key_shots: bool = typer.Option(False, help="是否实渲染关键镜头视频（默认只出预览）"),
    config: str = typer.Option("", help="storyvision.yaml 路径（默认 cwd 下查找）"),
):
    """小说章节 → 镜头单 → 预览成片（MP4）。"""
    from pathlib import Path as _P

    from storyvision.core.pipeline.novel2video import PipelineOptions, run

    text = _P(chapter).read_text(encoding="utf-8")
    opts = PipelineOptions.from_config(
        db=db or None,
        out_dir=_P(out) if out else None,
        video_backend=backend or None,
        render_key_shots=render_key_shots,
        config_path=config or None,
    )
    with console.status("生成镜头单 + 预览…"):
        report = run(text, title=title or _P(chapter).stem, opts=opts)
    console.print(f"[green]chapter {report.chapter_id}[/green] "
                  f"shots={report.shots} key={report.key_shots}")
    if report.preview:
        console.print(f"preview: {report.preview}")
    for err in report.errors:
        console.print(f"[red]error[/red] {err}")


@app.command("check")
def check(
    video: str = typer.Argument(..., help="待检 MP4"),
):
    """FFmpeg 技术检查：黑帧 / 异常静音。"""
    report = technical_check(video)
    if report.ok:
        console.print("[green]PASS[/green] 无黑帧/静音问题")
        raise typer.Exit(0)
    for issue in report.issues:
        console.print(f"[red]{issue.kind}[/red] @{issue.time_s:.2f}s {issue.detail}")
    raise typer.Exit(1)


@app.command("qc")
def qc_cmd(
    video: str = typer.Argument(..., help="待检 MP4"),
    ass: str = typer.Option("", help="字幕 ASS 路径（可选）"),
    out: str = typer.Option("./qc", help="报告输出目录"),
):
    """内容级质检：占位图 / 冻结 / 音频电平 / 音画同步 / 字幕。"""
    from storyvision.core.acceptance.quality import run_full_qc

    rep = run_full_qc(Path(video), ass=Path(ass) if ass else None)
    d = Path(out)
    rep.write(d / "qc_report.json", d / "qc_report.md")
    console.print(f"结论：[{'green' if rep.ok else 'red'}]{'PASS' if rep.ok else 'FAIL'}[/]")
    for c in rep.checks:
        color = {"PASS": "green", "WARN": "yellow", "FAIL": "red"}[c.status]
        console.print(f"  [{color}]{c.status}[/] {c.name}: {c.detail}")
    raise typer.Exit(0 if rep.ok else 1)


@app.command("produce")
def produce_cmd(
    story: str = typer.Argument(..., help="故事文本文件路径"),
    title: str = typer.Option("", help="片名"),
    workdir: str = typer.Option("./artifacts/demo", help="产物根目录"),
    task_id: str = typer.Option("demo", help="任务 ID（断点续跑用）"),
    width: int = typer.Option(480, help="生成宽（自动对齐 32）"),
    height: int = typer.Option(864, help="生成高（自动对齐 32）"),
    profile: str = typer.Option("480p", help="输出档位：480p / 720p / 1080p"),
    fps: int = typer.Option(24),
    image_steps: int = typer.Option(6, help="关键帧采样步数"),
    no_i2v: bool = typer.Option(False, help="禁用图生视频，仅用关键帧动态化"),
    ref_mode: str = typer.Option("refmod", help="角色参考模式：prompt / latent / refmod"),
    bgm: str = typer.Option("", help="背景音乐文件（留空则按情绪程序合成）"),
    music_dir: str = typer.Option("", help="配乐素材目录（按情绪名匹配）"),
    budget: float = typer.Option(-1.0, help="预算上限（元），-1 用配置值"),
    fresh: bool = typer.Option(False, help="创建全新制作目录，不覆盖旧项目"),
    config: str = typer.Option("", help="配置文件"),
    video_steps: int = typer.Option(0, min=0, max=40, help="覆盖 Tela 采样步数"),
    toonflow: str = typer.Option("", help="导入 Toonflow 分镜 JSON（替换导演 LLM 步骤）"),
    backend: str = typer.Option("tela", help="视频后端"),
):
    """完整生产：分析 → 定妆 → 关键帧 → 配音 → 视频 → 混音 → 字幕 → 分辨率 → QC。"""
    from storyvision.core.pipeline.production import ProductionOptions, produce

    wd = Path(workdir)
    if fresh and wd.exists():
        from uuid import uuid4
        wd = wd.with_name(f"{wd.name}-{uuid4().hex[:6]}")
    text = Path(story).read_text(encoding="utf-8")
    opts = ProductionOptions(
        workdir=wd, task_id=task_id, width=width, height=height, fps=fps,
        image_steps=image_steps, enable_i2v=not no_i2v, bgm_path=bgm,
        music_dir=music_dir, profile=profile, ref_mode=ref_mode,
        budget_cny=None if budget < 0 else budget, config_path=config or None,
        video_steps=video_steps or None, video_backend=backend, toonflow_json=toonflow,
    )
    with console.status("生产进行中（真实关键帧 + 配音 + 混音 + 剪辑）…"):
        report = produce(text, opts, title=title or Path(story).stem)
    s = report.summary()
    console.print(f"[bold]{s['title'] or '未命名'}[/bold] 镜头 {s['shots']} "
                  f"关键帧 {s['keyframes']} 片段 {s['clips']}")
    console.print(f"成片：{s['final']}")
    console.print(f"封面：{s['cover']}")
    res = s.get("resolution") or {}
    if res:
        console.print(
            f"分辨率：{res.get('out')}（{res.get('method')}，"
            f"生成 {res.get('gen')}）"
        )
    mix = report.mix_report or {}
    if mix:
        console.print(
            f"混音：人声/伴奏 {mix.get('voice_to_bed_active_db')}dB　"
            f"配乐 {len(mix.get('music', []))} 段　拟音 {len(mix.get('sfx', []))} 条"
        )
    cost = s.get("cost_totals") or {}
    if cost:
        console.print(
            f"成本：远程 {cost.get('remote_api_cost')} {cost.get('currency')}　"
            f"GPU {cost.get('local_gpu_seconds')}s　未知价 {cost.get('unknown_entries')} 项"
        )
    console.print(f"QC：[{'green' if report.qc_ok else 'red'}]{s['qc']}[/]  {report.qc_json}")
    console.print(f"耗时：{s['timings'].get('total', 0)}s  GPU：{s['gpu_seconds']}s")
    for err in report.errors:
        console.print(f"[yellow]warn[/yellow] {err}")
    raise typer.Exit(0 if report.qc_ok else 1)


@app.command("probe-res")
def probe_res_cmd(
    width: int = typer.Option(1080, help="探测宽"),
    height: int = typer.Option(1920, help="探测高"),
    out: str = typer.Option("./artifacts/probe", help="产物目录"),
    timeout_s: int = typer.Option(900),
):
    """实测某分辨率能否在 8GB 显存上原生出图（真实推理，非估算）。"""
    from storyvision.core.postprocess import probe_native_resolution

    d = Path(out)
    d.mkdir(parents=True, exist_ok=True)
    res = probe_native_resolution(width, height, out_dir=d, timeout_s=timeout_s)
    console.print_json(data=res)
    (d / f"probe_{width}x{height}.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    raise typer.Exit(0 if res.get("ok") else 1)


@app.command("tasks")
def tasks_cmd(
    workdir: str = typer.Option("./artifacts/demo"),
    task_id: str = typer.Option("demo"),
):
    """查看任务执行状态与断点。"""
    from storyvision.core.taskstore import TaskStore

    ts = TaskStore(Path(workdir) / "tasks.db")
    try:
        table = Table(title=f"task {task_id}")
        table.add_column("stage")
        table.add_column("shot")
        table.add_column("status")
        table.add_column("elapsed", justify="right")
        table.add_column("output", max_width=52)
        for r in ts.rows(task_id):
            table.add_row(r.stage, r.shot_id or "-", r.status,
                          f"{r.elapsed_s:.1f}s", r.output_path[-52:])
        console.print(table)
        console.print(json.dumps(ts.summary(task_id), ensure_ascii=False))
    finally:
        ts.close()


@app.command("remaster")
def remaster_cmd(
    source: str = typer.Argument(..., help="已有制作目录"),
    out: str = typer.Option(..., help="全新重剪目录"),
    profile: str = typer.Option("", help="交付档；留空继承"),
    no_music: bool = typer.Option(False, help="保留说话、环境与拟音，不使用配乐"),
):
    """复用逐镜视频和配音，按新时间线重剪，不重跑模型。"""
    from storyvision.core.pipeline.rework import remaster
    report = remaster(Path(source), Path(out), profile=profile or None, no_music=no_music)
    console.print_json(data=report)
    raise typer.Exit(0 if report["qc"] == "PASS" else 1)


@app.command("rework")
def rework_cmd(
    source: str = typer.Argument(..., help="已有制作工作目录"),
    shot: str = typer.Option(..., help="镜头 ID"),
    motion: str = typer.Option(..., help="新的视频动作提示词"),
    out: str = typer.Option(..., help="全新的修订目录"),
    seed: int = typer.Option(1234, min=0),
    profile: str = typer.Option("", help="交付档位；留空继承"),
):
    """仅重新渲染该镜；旧成片不改，其余片段按原文件复用。"""
    from storyvision.core.pipeline.rework import revise_shot
    report = revise_shot(Path(source), Path(out), shot, motion=motion, seed=seed, profile=profile or None)
    console.print_json(data=report)
    raise typer.Exit(0 if report["qc"] == "PASS" else 1)


@app.command("material-edit")
def material_edit_cmd(
    topic: str = typer.Argument("", help="剪辑主题（--brief 可代替）"),
    brief: str = typer.Option("", help="结构化分段计划 JSON"),
    workdir: str = typer.Option("./artifacts/material-edit"),
    library: str = typer.Option("", help="本地素材目录"),
    own: bool = typer.Option(False, help="声明库中无单独许可记录的素材为本人自有可用"),
    commons: bool = typer.Option(True, "--commons/--local-only"),
    planner: str = typer.Option("template", help="template / llm"),
    voice: bool = typer.Option(False, help="语音解说（调用 Edge TTS 服务）"),
):
    """从授权素材库检索并自动选镜、剪辑、配乐，交付 MP4 / SRT / EDL / 署名。"""
    from storyvision.core.pipeline.material_edit import EditBrief, edit_material, plan_edit

    plan = EditBrief.model_validate_json(Path(brief).read_text("utf-8")) if brief else plan_edit(topic, planner=planner)
    report = edit_material(plan, Path(workdir), local=Path(library) if library else None,
                           own=own, commons=commons, voice=voice)
    console.print_json(data=report)
    raise typer.Exit(0 if report["qc"] == "PASS" else 1)


@app.command("export-material")
def export_material_cmd(
    workdir: str = typer.Argument(..., help="已通过质检的素材剪辑目录"),
    out: str = typer.Option("./publication.zip", help="交付压缩文件"),
):
    """校验清单并打包 MP4、SRT、署名、时间线和质检报告。"""
    from storyvision.adapters.publisher.package import export_material
    console.print(str(export_material(Path(workdir), Path(out)).resolve()))


if __name__ == "__main__":
    app()
