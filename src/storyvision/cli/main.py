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
console = Console()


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


if __name__ == "__main__":
    app()