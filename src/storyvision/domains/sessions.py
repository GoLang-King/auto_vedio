"""StoryVision V11.4 工作台会话隔离与「重新开始」持久化管理器。

核心保证：
1. 三个工作台（novel / materials / production）分别维护独立的 active session_id。
2. 点击「重新开始」时，原子生成新 session_id、递增 epoch、标记旧 session 为 invalidated，
   同时清空当前工作台内存态上下文/参考绑定/分镜草稿/活跃订阅，但绝不删除历史项目与原始素材。
3. 任何携带旧 session_id 的异步任务回调或事件都会被 accept_callback() 明确拒绝，
   确保跨项目污染次数为 0。
4. 使用 SQLite WAL 模式持久化，支持服务重启后状态恢复与多线程安全并发读写。
"""

from __future__ import annotations

import json
import os
import queue
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

VALID_WORKBENCHES: tuple[str, ...] = ("novel", "materials", "production")

SESSION_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS workbench_sessions (
    session_id TEXT PRIMARY KEY,
    workbench TEXT NOT NULL,
    epoch INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active',
    project_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    draft_json TEXT NOT NULL DEFAULT '{}',
    llm_context_json TEXT NOT NULL DEFAULT '[]',
    asset_refs_json TEXT NOT NULL DEFAULT '[]',
    storyboard_json TEXT NOT NULL DEFAULT '[]',
    prompt_state_json TEXT NOT NULL DEFAULT '{}',
    timeline_json TEXT NOT NULL DEFAULT '[]',
    preview_url TEXT NOT NULL DEFAULT '',
    active_task_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    invalidated_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_ws_workbench_status
    ON workbench_sessions(workbench, status, epoch DESC);

CREATE TABLE IF NOT EXISTS session_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    workbench TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_se_session_id ON session_events(session_id, id);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _new_session_id(workbench: str) -> str:
    return f"sess_{workbench}_{uuid4().hex[:16]}"


@dataclass
class SessionSnapshot:
    session_id: str
    workbench: str
    epoch: int
    status: str
    project_id: str = ""
    title: str = ""
    draft: dict[str, Any] = field(default_factory=dict)
    llm_context: list[dict[str, Any]] = field(default_factory=list)
    asset_refs: list[dict[str, Any]] = field(default_factory=list)
    storyboard: list[dict[str, Any]] = field(default_factory=list)
    prompt_state: dict[str, Any] = field(default_factory=dict)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    preview_url: str = ""
    active_task_id: str = ""
    created_at: str = ""
    updated_at: str = ""
    invalidated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "workbench": self.workbench,
            "epoch": self.epoch,
            "status": self.status,
            "project_id": self.project_id,
            "title": self.title,
            "draft": self.draft,
            "llm_context": self.llm_context,
            "asset_refs": self.asset_refs,
            "storyboard": self.storyboard,
            "prompt_state": self.prompt_state,
            "timeline": self.timeline,
            "preview_url": self.preview_url,
            "active_task_id": self.active_task_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "invalidated_at": self.invalidated_at,
        }


class SessionManager:
    """三工作台会话隔离与 SSE 事件总线。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        default_dir = Path(os.environ.get("STORYVISION_WEB_DIR", "./artifacts/web"))
        self.db_path = Path(db_path) if db_path else (default_dir / "sessions_v114.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[queue.Queue[dict[str, Any] | None]]] = {}
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(SESSION_SCHEMA)
                conn.commit()
            finally:
                conn.close()

    def _validate_workbench(self, workbench: str) -> str:
        wb = workbench.strip().lower()
        if wb not in VALID_WORKBENCHES:
            raise ValueError(f"不支持的工作台标识: {workbench!r}，可选: {VALID_WORKBENCHES}")
        return wb

    def _row_to_snapshot(self, row: sqlite3.Row) -> SessionSnapshot:
        return SessionSnapshot(
            session_id=row["session_id"],
            workbench=row["workbench"],
            epoch=int(row["epoch"]),
            status=row["status"],
            project_id=row["project_id"],
            title=row["title"],
            draft=json.loads(row["draft_json"] or "{}"),
            llm_context=json.loads(row["llm_context_json"] or "[]"),
            asset_refs=json.loads(row["asset_refs_json"] or "[]"),
            storyboard=json.loads(row["storyboard_json"] or "[]"),
            prompt_state=json.loads(row["prompt_state_json"] or "{}"),
            timeline=json.loads(row["timeline_json"] or "[]"),
            preview_url=row["preview_url"],
            active_task_id=row["active_task_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            invalidated_at=row["invalidated_at"],
        )

    def get_active(self, workbench: str) -> SessionSnapshot:
        wb = self._validate_workbench(workbench)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """SELECT * FROM workbench_sessions
                       WHERE workbench=? AND status='active'
                       ORDER BY epoch DESC LIMIT 1""",
                    (wb,),
                ).fetchone()
                if row:
                    return self._row_to_snapshot(row)
                return self._create_session_locked(conn, wb, epoch=1)
            finally:
                conn.close()

    def get_by_id(self, session_id: str) -> SessionSnapshot | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM workbench_sessions WHERE session_id=?",
                    (session_id,),
                ).fetchone()
                return self._row_to_snapshot(row) if row else None
            finally:
                conn.close()

    def _create_session_locked(
        self, conn: sqlite3.Connection, workbench: str, *, epoch: int
    ) -> SessionSnapshot:
        sid = _new_session_id(workbench)
        now = _utc_now()
        conn.execute(
            """INSERT INTO workbench_sessions (
                   session_id, workbench, epoch, status, project_id, title,
                   draft_json, llm_context_json, asset_refs_json, storyboard_json,
                   prompt_state_json, timeline_json, preview_url, active_task_id,
                   created_at, updated_at, invalidated_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sid, workbench, epoch, "active", "", "", "{}", "[]", "[]", "[]", "{}", "[]", "", "", now, now, ""),
        )
        conn.commit()
        return SessionSnapshot(
            session_id=sid,
            workbench=workbench,
            epoch=epoch,
            status="active",
            created_at=now,
            updated_at=now,
        )

    def update_state(
        self,
        session_id: str,
        *,
        project_id: str | None = None,
        title: str | None = None,
        draft: dict[str, Any] | None = None,
        llm_context: list[dict[str, Any]] | None = None,
        asset_refs: list[dict[str, Any]] | None = None,
        storyboard: list[dict[str, Any]] | None = None,
        prompt_state: dict[str, Any] | None = None,
        timeline: list[dict[str, Any]] | None = None,
        preview_url: str | None = None,
        active_task_id: str | None = None,
    ) -> SessionSnapshot:
        """更新活跃会话状态；若会话已被重新开始作废，则直接拒绝，防止跨项目污染。"""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM workbench_sessions WHERE session_id=?",
                    (session_id,),
                ).fetchone()
                if not row:
                    raise KeyError(f"会话不存在: {session_id}")
                if row["status"] != "active":
                    raise PermissionError(
                        f"会话 {session_id} 已作废（status={row['status']}），拒绝写入以防止跨项目污染"
                    )
                snap = self._row_to_snapshot(row)
                now = _utc_now()
                conn.execute(
                    """UPDATE workbench_sessions SET
                           project_id=?, title=?, draft_json=?, llm_context_json=?,
                           asset_refs_json=?, storyboard_json=?, prompt_state_json=?,
                           timeline_json=?, preview_url=?, active_task_id=?, updated_at=?
                       WHERE session_id=?""",
                    (
                        snap.project_id if project_id is None else project_id,
                        snap.title if title is None else title,
                        json.dumps(snap.draft if draft is None else draft, ensure_ascii=False),
                        json.dumps(snap.llm_context if llm_context is None else llm_context, ensure_ascii=False),
                        json.dumps(snap.asset_refs if asset_refs is None else asset_refs, ensure_ascii=False),
                        json.dumps(snap.storyboard if storyboard is None else storyboard, ensure_ascii=False),
                        json.dumps(snap.prompt_state if prompt_state is None else prompt_state, ensure_ascii=False),
                        json.dumps(snap.timeline if timeline is None else timeline, ensure_ascii=False),
                        snap.preview_url if preview_url is None else preview_url,
                        snap.active_task_id if active_task_id is None else active_task_id,
                        now,
                        session_id,
                    ),
                )
                conn.commit()
                updated = conn.execute(
                    "SELECT * FROM workbench_sessions WHERE session_id=?",
                    (session_id,),
                ).fetchone()
                return self._row_to_snapshot(updated)
            finally:
                conn.close()

    def restart(self, workbench: str, *, reason: str = "user_restart") -> dict[str, Any]:
        """执行「重新开始」：作废旧会话、关闭旧订阅、创建全新隔离 session_id，保留历史项目。"""
        wb = self._validate_workbench(workbench)
        with self._lock:
            conn = self._connect()
            try:
                old_rows = conn.execute(
                    "SELECT session_id, epoch, project_id FROM workbench_sessions WHERE workbench=? AND status='active'",
                    (wb,),
                ).fetchall()
                max_epoch_row = conn.execute(
                    "SELECT COALESCE(MAX(epoch), 0) AS m FROM workbench_sessions WHERE workbench=?",
                    (wb,),
                ).fetchone()
                next_epoch = int(max_epoch_row["m"]) + 1
                now = _utc_now()
                invalidated_ids: list[str] = []
                preserved_projects: list[str] = []
                for r in old_rows:
                    invalidated_ids.append(r["session_id"])
                    if r["project_id"]:
                        preserved_projects.append(r["project_id"])
                if invalidated_ids:
                    conn.execute(
                        """UPDATE workbench_sessions
                           SET status='invalidated', invalidated_at=?, updated_at=?
                           WHERE workbench=? AND status='active'""",
                        (now, now, wb),
                    )
                    conn.commit()

                # 关闭旧会话的 SSE 订阅队列
                for sid in invalidated_ids:
                    for q in self._subscribers.pop(sid, []):
                        try:
                            q.put_nowait({
                                "event": "session_invalidated",
                                "session_id": sid,
                                "reason": reason,
                            })
                            q.put_nowait(None)
                        except Exception:
                            pass

                fresh = self._create_session_locked(conn, wb, epoch=next_epoch)
                self._append_event_locked(
                    conn,
                    fresh.session_id,
                    wb,
                    "session_restarted",
                    {
                        "reason": reason,
                        "previous_session_ids": invalidated_ids,
                        "preserved_projects": preserved_projects,
                        "epoch": fresh.epoch,
                    },
                )
                return {
                    "workbench": wb,
                    "session": fresh.to_dict(),
                    "invalidated_session_ids": invalidated_ids,
                    "preserved_projects": preserved_projects,
                    "history_deleted": False,
                }
            finally:
                conn.close()

    def accept_callback(
        self,
        session_id: str,
        workbench: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """校验异步任务回调是否属于当前活跃会话；迟到的旧会话回调会被严格拒收。"""
        wb = self._validate_workbench(workbench)
        with self._lock:
            active = self.get_active(wb)
            if active.session_id != session_id:
                return {
                    "accepted": False,
                    "reason": "stale_session_callback_rejected",
                    "callback_session_id": session_id,
                    "active_session_id": active.session_id,
                    "workbench": wb,
                }
            conn = self._connect()
            try:
                self._append_event_locked(conn, session_id, wb, event_type, payload or {})
            finally:
                conn.close()
            event_obj = {
                "event": event_type,
                "session_id": session_id,
                "workbench": wb,
                "payload": payload or {},
                "ts": _utc_now(),
            }
            for q in list(self._subscribers.get(session_id, [])):
                try:
                    q.put_nowait(event_obj)
                except Exception:
                    pass
            return {
                "accepted": True,
                "session_id": session_id,
                "workbench": wb,
                "event_type": event_type,
            }

    def _append_event_locked(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        workbench: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        conn.execute(
            """INSERT INTO session_events (session_id, workbench, event_type, payload_json, created_at)
               VALUES (?,?,?,?,?)""",
            (session_id, workbench, event_type, json.dumps(payload, ensure_ascii=False), _utc_now()),
        )
        conn.commit()

    def list_events(self, session_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """SELECT id, session_id, workbench, event_type, payload_json, created_at
                       FROM session_events WHERE session_id=?
                       ORDER BY id DESC LIMIT ?""",
                    (session_id, max(1, min(500, limit))),
                ).fetchall()
                return [
                    {
                        "id": r["id"],
                        "session_id": r["session_id"],
                        "workbench": r["workbench"],
                        "event_type": r["event_type"],
                        "payload": json.loads(r["payload_json"] or "{}"),
                        "created_at": r["created_at"],
                    }
                    for r in reversed(rows)
                ]
            finally:
                conn.close()

    def subscribe(self, session_id: str) -> queue.Queue[dict[str, Any] | None]:
        q: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=128)
        with self._lock:
            self._subscribers.setdefault(session_id, []).append(q)
        return q

    def unsubscribe(self, session_id: str, q: queue.Queue[dict[str, Any] | None]) -> None:
        with self._lock:
            lst = self._subscribers.get(session_id)
            if lst and q in lst:
                lst.remove(q)

    def stream_sse(self, session_id: str, *, max_seconds: float = 25.0) -> Iterator[str]:
        """生成标准 Server-Sent Events 流；会话失效时自动结束流。"""
        q = self.subscribe(session_id)
        deadline = time.monotonic() + max_seconds
        try:
            yield f"event: connected\ndata: {json.dumps({'session_id': session_id, 'ts': _utc_now()})}\n\n"
            while time.monotonic() < deadline:
                snap = self.get_by_id(session_id)
                if not snap or snap.status != "active":
                    yield f"event: session_closed\ndata: {json.dumps({'session_id': session_id})}\n\n"
                    break
                try:
                    item = q.get(timeout=1.0)
                except queue.Empty:
                    yield f": heartbeat {int(time.time())}\n\n"
                    continue
                if item is None:
                    break
                ev = item.get("event", "message")
                yield f"event: {ev}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
        finally:
            self.unsubscribe(session_id, q)


_DEFAULT_MANAGER: SessionManager | None = None
_DEFAULT_LOCK = threading.Lock()


def get_session_manager(db_path: str | Path | None = None) -> SessionManager:
    global _DEFAULT_MANAGER
    if db_path is not None:
        return SessionManager(db_path)
    with _DEFAULT_LOCK:
        if _DEFAULT_MANAGER is None:
            _DEFAULT_MANAGER = SessionManager()
        return _DEFAULT_MANAGER
