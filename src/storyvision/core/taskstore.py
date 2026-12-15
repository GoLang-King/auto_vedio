"""任务持久化与断点续跑。

每条记录 = 一个可独立重跑的步骤（stage × shot）。
重跑时跳过 status=done 且产物仍存在的步骤。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL DEFAULT '',
    shot_id TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    retry_count INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    output_path TEXT NOT NULL DEFAULT '',
    cost REAL NOT NULL DEFAULT 0.0,
    elapsed_s REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (task_id, shot_id, stage)
);
CREATE INDEX IF NOT EXISTS idx_tasks_stage ON tasks(stage, status);
"""

DONE, FAILED, RUNNING, PENDING = "done", "failed", "running", "pending"


@dataclass
class TaskRow:
    task_id: str
    shot_id: str
    stage: str
    status: str
    output_path: str = ""
    error: str = ""
    elapsed_s: float = 0.0
    cost: float = 0.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TaskStore:
    def __init__(self, db_path: str | Path):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def start(self, task_id: str, stage: str, shot_id: str = "", chapter_id: str = "") -> None:
        now = _now()
        self.conn.execute(
            """INSERT INTO tasks (task_id, chapter_id, shot_id, stage, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(task_id, shot_id, stage) DO UPDATE SET
                 status=excluded.status, updated_at=excluded.updated_at""",
            (task_id, chapter_id, shot_id, stage, RUNNING, now, now),
        )
        self.conn.commit()

    def done(
        self, task_id: str, stage: str, shot_id: str = "",
        *, output: str = "", elapsed: float = 0.0, cost: float = 0.0,
    ) -> None:
        self.conn.execute(
            """UPDATE tasks SET status=?, output_path=?, elapsed_s=?, cost=?, error='', updated_at=?
               WHERE task_id=? AND shot_id=? AND stage=?""",
            (DONE, output, elapsed, cost, _now(), task_id, shot_id, stage),
        )
        self.conn.commit()

    def fail(self, task_id: str, stage: str, shot_id: str = "", error: str = "") -> None:
        self.conn.execute(
            """UPDATE tasks SET status=?, error=?, retry_count=retry_count+1, updated_at=?
               WHERE task_id=? AND shot_id=? AND stage=?""",
            (FAILED, error[:2000], _now(), task_id, shot_id, stage),
        )
        self.conn.commit()

    def is_done(self, task_id: str, stage: str, shot_id: str = "") -> bool:
        row = self.conn.execute(
            "SELECT status, output_path FROM tasks WHERE task_id=? AND shot_id=? AND stage=?",
            (task_id, shot_id, stage),
        ).fetchone()
        if not row or row["status"] != DONE:
            return False
        out = row["output_path"]
        # 产物若已被删除，视为未完成，重跑
        return not out or Path(out).exists()

    def rows(self, task_id: str) -> list[TaskRow]:
        cur = self.conn.execute(
            "SELECT * FROM tasks WHERE task_id=? ORDER BY stage, shot_id", (task_id,)
        )
        return [
            TaskRow(
                r["task_id"], r["shot_id"], r["stage"], r["status"],
                r["output_path"], r["error"], r["elapsed_s"], r["cost"],
            )
            for r in cur.fetchall()
        ]

    def summary(self, task_id: str) -> dict:
        rows = self.rows(task_id)
        stages: dict[str, dict[str, int]] = {}
        for r in rows:
            d = stages.setdefault(r.stage, {})
            d[r.status] = d.get(r.status, 0) + 1
        return {
            "total": len(rows),
            "done": sum(1 for r in rows if r.status == DONE),
            "failed": sum(1 for r in rows if r.status == FAILED),
            "elapsed_s": round(sum(r.elapsed_s for r in rows), 1),
            "cost": round(sum(r.cost for r in rows), 4),
            "by_stage": stages,
        }

    def close(self) -> None:
        self.conn.close()
