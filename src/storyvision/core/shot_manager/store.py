"""SQLite 存储：镜头记录、候选、预算全部落盘，支持杀掉进程后恢复。

首版单文件 SQLite + 产物目录；多机长任务上线后再评估 Temporal。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from storyvision.core.shot_manager.shot import ShotCard, ShotRecord, ShotStatus

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    source_path TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS shots (
    shot_id TEXT PRIMARY KEY,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id),
    card_json TEXT NOT NULL,          -- ShotCard 全文
    record_json TEXT NOT NULL,        -- ShotRecord 全文
    input_asset_version TEXT NOT NULL DEFAULT '',
    model_version TEXT NOT NULL DEFAULT '',
    workflow_version TEXT NOT NULL DEFAULT '',
    updated_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shot_id TEXT NOT NULL REFERENCES shots(shot_id),
    path TEXT NOT NULL,
    backend TEXT NOT NULL DEFAULT '',
    accepted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS budget (
    shot_id TEXT PRIMARY KEY REFERENCES shots(shot_id),
    retries INTEGER NOT NULL DEFAULT 0,
    cost_estimate REAL NOT NULL DEFAULT 0.0
);
"""


class Store:
    def __init__(self, db_path: str | Path = "storyvision.db"):
        self.db_path = str(db_path)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        self.conn.commit()

    # ---- chapter ----
    def create_chapter(self, title: str, source_path: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO chapters(title, source_path) VALUES (?, ?)", (title, source_path)
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # ---- shot ----
    def upsert_shot(self, chapter_id: int, card: ShotCard, record: ShotRecord | None = None) -> str:
        record = record or ShotRecord(shot_id=card.shot_id)
        self.conn.execute("BEGIN IMMEDIATE")
        existing = self.conn.execute("SELECT chapter_id FROM shots WHERE shot_id=?", (card.shot_id,)).fetchone()
        key = card.shot_id if not existing or existing["chapter_id"] == chapter_id else f"{chapter_id}/{card.shot_id}"
        self.conn.execute(
            """INSERT INTO shots(shot_id, chapter_id, card_json, record_json,
                                 input_asset_version, model_version, workflow_version, updated_at)
               VALUES (?,?,?,?,?,?,?, datetime('now'))
               ON CONFLICT(shot_id) DO UPDATE SET
                 card_json=excluded.card_json, record_json=excluded.record_json,
                 input_asset_version=excluded.input_asset_version,
                 model_version=excluded.model_version,
                 workflow_version=excluded.workflow_version,
                 updated_at=datetime('now')""",
            (
                key, chapter_id, card.model_dump_json(), record.model_dump_json(),
                record.input_asset_version, record.model_version, record.workflow_version,
            ),
        )
        self.conn.commit()
        return key

    def get_shot(self, shot_id: str) -> tuple[ShotCard, ShotRecord] | None:
        row = self.conn.execute(
            "SELECT card_json, record_json FROM shots WHERE shot_id=?", (shot_id,)
        ).fetchone()
        if row is None:
            return None
        return ShotCard.model_validate_json(row["card_json"]), ShotRecord.model_validate_json(row["record_json"])

    def list_shots(self, chapter_id: int) -> list[tuple[ShotCard, ShotRecord]]:
        rows = self.conn.execute(
            "SELECT card_json, record_json FROM shots WHERE chapter_id=? ORDER BY shot_id",
            (chapter_id,),
        ).fetchall()
        return [(ShotCard.model_validate_json(r["card_json"]), ShotRecord.model_validate_json(r["record_json"])) for r in rows]

    def set_status(self, shot_id: str, status: ShotStatus, backend: str = "") -> None:
        pair = self.get_shot(shot_id)
        if pair is None:
            raise KeyError(shot_id)
        card, record = pair
        record.status = status
        if backend:
            record.backend = backend
        self.conn.execute(
            "UPDATE shots SET record_json=?, updated_at=datetime('now') WHERE shot_id=?",
            (record.model_dump_json(), shot_id),
        )
        self.conn.commit()

    # ---- candidates ----
    def add_candidate(self, shot_id: str, path: str, backend: str = "", accepted: bool = False) -> int:
        cur = self.conn.execute(
            "INSERT INTO candidates(shot_id, path, backend, accepted) VALUES (?,?,?,?)",
            (shot_id, path, backend, int(accepted)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def accept_candidate(self, shot_id: str, candidate_id: int) -> None:
        """选定候选：同一镜头其余候选归零，其余镜头不受影响（镜头级返工核心）。"""
        row = self.conn.execute("SELECT path FROM candidates WHERE id=? AND shot_id=?",
                                (candidate_id, shot_id)).fetchone()
        if not row:
            raise ValueError("候选不属于该镜头或已不存在")
        self.conn.execute("UPDATE candidates SET accepted=0 WHERE shot_id=?", (shot_id,))
        self.conn.execute("UPDATE candidates SET accepted=1 WHERE id=? AND shot_id=?", (candidate_id, shot_id))
        pair = self.get_shot(shot_id)
        if pair:
            _, record = pair
            row = self.conn.execute("SELECT path FROM candidates WHERE id=?", (candidate_id,)).fetchone()
            record.selected = Path(row["path"]) if row else None
            record.status = ShotStatus.ACCEPTED
            self.conn.execute(
                "UPDATE shots SET record_json=?, updated_at=datetime('now') WHERE shot_id=?",
                (record.model_dump_json(), shot_id),
            )
        self.conn.commit()

    def candidates_of(self, shot_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, path, backend, accepted FROM candidates WHERE shot_id=? ORDER BY id",
            (shot_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ---- budget ----
    def bump_retry(self, shot_id: str, cost: float = 0.0) -> int:
        self.conn.execute(
            """INSERT INTO budget(shot_id, retries, cost_estimate) VALUES (?,1,?)
               ON CONFLICT(shot_id) DO UPDATE SET
                 retries=retries+1, cost_estimate=cost_estimate+excluded.cost_estimate""",
            (shot_id, cost),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT retries FROM budget WHERE shot_id=?", (shot_id,)).fetchone()
        return int(row["retries"])

    def budget_report(self) -> list[dict]:
        rows = self.conn.execute(
            """SELECT b.shot_id, b.retries, b.cost_estimate, s.record_json
               FROM budget b JOIN shots s ON s.shot_id=b.shot_id"""
        ).fetchall()
        out = []
        for r in rows:
            rec = ShotRecord.model_validate_json(r["record_json"])
            out.append({
                "shot_id": r["shot_id"], "retries": r["retries"],
                "cost": r["cost_estimate"], "status": rec.status.value,
            })
        return out

    def close(self) -> None:
        self.conn.close()