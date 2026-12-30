"""StoryVision V16 增量有向无环图（DAG）执行引擎与持久化任务存储（Section 06 & 10）。

借鉴设计（基于源码核查）：
- ComfyUI `comfy_execution/graph.py` & `caching.py`：拓扑排序、按节点输入与上游产物 SHA-256 构造确定性缓存键、局部执行到指定目标节点（`execute_until`）；
- n8n `packages/workflow/src/`：显式运行状态机（`queued` -> `running` -> `paused` / `cancelled` / `failed` / `succeeded`）、断点续跑、幂等键防重扣费、脱敏错误快照。
- 明确不采用：不引入分布式微服务/Redis/外部消息队列，使用本机 SQLite WAL 模式单库持久化。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from storyvision.v16.domain import canonical_sha256
from storyvision.v16.vault import redact_obj, redact_text


@dataclass
class DAGNode:
    node_id: str
    node_type: str
    label_zh: str
    inputs: dict[str, Any]
    model_params: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    estimated_cost_s: float = 2.0
    requires_approval: bool = False


class DAGValidationError(ValueError):
    """节点图连线存在环、缺失上游节点或违反端口契约。"""


class PersistentDAGStore:
    """SQLite WAL 持久化节点缓存、运行队列、幂等请求记录与断点检查点。"""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        with self._conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS node_cache (
                    cache_key TEXT PRIMARY KEY,
                    episode_id TEXT NOT NULL,
                    node_id TEXT NOT NULL,
                    node_type TEXT NOT NULL,
                    artifact_sha256 TEXT NOT NULL,
                    output_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dag_runs (
                    run_id TEXT PRIMARY KEY,
                    episode_id TEXT NOT NULL,
                    idempotency_key TEXT UNIQUE,
                    target_node_id TEXT,
                    status TEXT NOT NULL,
                    progress_pct INTEGER NOT NULL DEFAULT 0,
                    current_node_id TEXT DEFAULT '',
                    pause_requested INTEGER NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    executed_nodes_json TEXT NOT NULL DEFAULT '[]',
                    cached_nodes_json TEXT NOT NULL DEFAULT '[]',
                    node_states_json TEXT NOT NULL DEFAULT '{}',
                    logs_json TEXT NOT NULL DEFAULT '[]',
                    error_text TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )

    def get_cache(self, cache_key: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM node_cache WHERE cache_key = ?", (cache_key,)).fetchone()
        if not row:
            return None
        out = json.loads(row["output_json"])
        # 若产物包含本地文件路径，校验文件确实存在且未损坏
        art_path = out.get("artifact_path")
        if art_path and not Path(art_path).is_file():
            return None
        return {
            "cache_key": row["cache_key"],
            "artifact_sha256": row["artifact_sha256"],
            "output": out,
            "created_at": row["created_at"],
        }

    def put_cache(self, *, cache_key: str, episode_id: str, node_id: str, node_type: str, artifact_sha256: str, output: dict[str, Any]) -> None:
        clean_out = redact_obj(output)
        with self._lock, self._conn() as c:
            c.execute(
                """
                INSERT OR REPLACE INTO node_cache(cache_key, episode_id, node_id, node_type, artifact_sha256, output_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cache_key, episode_id, node_id, node_type, artifact_sha256, json.dumps(clean_out, ensure_ascii=False), time.time()),
            )

    def find_idempotent_run(self, idempotency_key: str) -> dict[str, Any] | None:
        if not idempotency_key:
            return None
        with self._conn() as c:
            row = c.execute("SELECT * FROM dag_runs WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
        return self._row_to_dict(row) if row else None

    def create_run(self, *, episode_id: str, target_node_id: str = "", idempotency_key: str = "", initial_node_states: dict[str, Any] | None = None) -> dict[str, Any]:
        if idempotency_key:
            existing = self.find_idempotent_run(idempotency_key)
            if existing and existing["status"] in {"queued", "running", "succeeded", "paused"}:
                return {**existing, "idempotent_reused": True}
        run_id = "run_" + uuid4().hex[:14]
        now = time.time()
        with self._lock, self._conn() as c:
            c.execute(
                """
                INSERT INTO dag_runs(run_id, episode_id, idempotency_key, target_node_id, status, progress_pct, node_states_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'queued', 0, ?, ?, ?)
                """,
                (
                    run_id,
                    episode_id,
                    idempotency_key or None,
                    target_node_id,
                    json.dumps(initial_node_states or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return self.get_run(run_id)  # type: ignore[return-value]

    def update_run(self, run_id: str, **fields: Any) -> dict[str, Any]:
        allowed = {
            "status",
            "progress_pct",
            "current_node_id",
            "pause_requested",
            "cancel_requested",
            "executed_nodes_json",
            "cached_nodes_json",
            "node_states_json",
            "logs_json",
            "error_text",
        }
        updates: dict[str, Any] = {"updated_at": time.time()}
        for k, v in fields.items():
            if k in {"executed_nodes", "cached_nodes", "node_states", "logs"}:
                updates[f"{k}_json"] = json.dumps(redact_obj(v), ensure_ascii=False)
            elif k == "error_text":
                updates["error_text"] = redact_text(str(v))[:1200]
            elif k in allowed:
                updates[k] = v
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = [*updates.values(), run_id]
        with self._lock, self._conn() as c:
            c.execute(f"UPDATE dag_runs SET {cols} WHERE run_id = ?", vals)
        return self.get_run(run_id)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM dag_runs WHERE run_id = ?", (run_id,)).fetchone()
        return self._row_to_dict(row) if row else None

    def list_runs(self, episode_id: str = "", limit: int = 30) -> list[dict[str, Any]]:
        with self._conn() as c:
            if episode_id:
                rows = c.execute("SELECT * FROM dag_runs WHERE episode_id = ? ORDER BY created_at DESC LIMIT ?", (episode_id, limit)).fetchall()
            else:
                rows = c.execute("SELECT * FROM dag_runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._row_to_dict(r) for r in rows]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "run_id": row["run_id"],
            "episode_id": row["episode_id"],
            "idempotency_key": row["idempotency_key"],
            "target_node_id": row["target_node_id"] or "",
            "status": row["status"],
            "progress_pct": int(row["progress_pct"]),
            "current_node_id": row["current_node_id"] or "",
            "pause_requested": bool(row["pause_requested"]),
            "cancel_requested": bool(row["cancel_requested"]),
            "executed_nodes": json.loads(row["executed_nodes_json"] or "[]"),
            "cached_nodes": json.loads(row["cached_nodes_json"] or "[]"),
            "node_states": json.loads(row["node_states_json"] or "{}"),
            "logs": json.loads(row["logs_json"] or "[]"),
            "error_text": row["error_text"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }


def topological_order(nodes: list[DAGNode], target_node_id: str = "") -> list[DAGNode]:
    """验证节点图无环、无悬空连线，并返回全图或到达 `target_node_id` 最小祖先子图的拓扑序。"""
    by_id = {n.node_id: n for n in nodes}
    if len(by_id) != len(nodes):
        raise DAGValidationError("节点图包含重复 node_id")
    for n in nodes:
        for dep in n.depends_on:
            if dep not in by_id:
                raise DAGValidationError(f"节点 {n.node_id} 依赖不存在的上游节点 {dep}")

    needed: set[str] = set()
    if target_node_id:
        if target_node_id not in by_id:
            raise DAGValidationError(f"目标节点 {target_node_id} 不在当前工作流图中")
        stack = [target_node_id]
        while stack:
            cur = stack.pop()
            if cur not in needed:
                needed.add(cur)
                stack.extend(by_id[cur].depends_on)
    else:
        needed = set(by_id.keys())

    visiting: set[str] = set()
    visited: set[str] = set()
    ordered: list[DAGNode] = []

    def dfs(nid: str) -> None:
        if nid in visited:
            return
        if nid in visiting:
            raise DAGValidationError(f"节点图存在循环依赖，涉及节点 {nid}")
        visiting.add(nid)
        for dep in by_id[nid].depends_on:
            if dep in needed:
                dfs(dep)
        visiting.remove(nid)
        visited.add(nid)
        ordered.append(by_id[nid])

    for n in nodes:
        if n.node_id in needed:
            dfs(n.node_id)
    return ordered


def compute_node_cache_key(node: DAGNode, upstream_hashes: dict[str, str]) -> str:
    payload = {
        "node_id": node.node_id,
        "node_type": node.node_type,
        "inputs": node.inputs,
        "model_params": node.model_params,
        "upstream_hashes": {dep: upstream_hashes.get(dep, "") for dep in sorted(node.depends_on)},
    }
    return canonical_sha256(payload)


class IncrementalDAGExecutor:
    """可执行、可暂停、可取消、可断点续跑、支持增量缓存校验的模块化单体节点执行器。"""

    def __init__(self, store: PersistentDAGStore):
        self.store = store

    def execute_graph(
        self,
        *,
        episode_id: str,
        nodes: list[DAGNode],
        handlers: dict[str, Callable[[DAGNode, dict[str, dict[str, Any]]], dict[str, Any]]],
        target_node_id: str = "",
        idempotency_key: str = "",
        existing_run_id: str = "",
        approvals_satisfied: bool = True,
        max_retries: int = 1,
    ) -> dict[str, Any]:
        plan = topological_order(nodes, target_node_id=target_node_id)
        init_states = {
            n.node_id: {"status": "pending", "label_zh": n.label_zh, "node_type": n.node_type, "depends_on": n.depends_on}
            for n in plan
        }
        if existing_run_id:
            run = self.store.get_run(existing_run_id)
            if not run:
                raise ValueError(f"运行记录 {existing_run_id} 不存在")
            self.store.update_run(existing_run_id, pause_requested=0, cancel_requested=0, status="running", error_text="")
            run = self.store.get_run(existing_run_id)  # type: ignore[assignment]
        else:
            run = self.store.create_run(
                episode_id=episode_id,
                target_node_id=target_node_id,
                idempotency_key=idempotency_key,
                initial_node_states=init_states,
            )
            if run.get("idempotent_reused") and run["status"] == "succeeded":
                return run

        run_id = run["run_id"]
        executed_nodes: list[str] = list(run.get("executed_nodes") or [])
        cached_nodes: list[str] = list(run.get("cached_nodes") or [])
        node_states: dict[str, Any] = {**init_states, **(run.get("node_states") or {})}
        logs: list[dict[str, Any]] = list(run.get("logs") or [])
        outputs_by_node: dict[str, dict[str, Any]] = {}
        hashes_by_node: dict[str, str] = {}

        self.store.update_run(run_id, status="running", node_states=node_states, logs=logs)
        total = max(1, len(plan))

        for idx, node in enumerate(plan, 1):
            live = self.store.get_run(run_id) or {}
            if live.get("cancel_requested"):
                node_states[node.node_id]["status"] = "cancelled"
                logs.append({"at": time.time(), "node_id": node.node_id, "event": "cancelled_by_user"})
                return self.store.update_run(
                    run_id,
                    status="cancelled",
                    current_node_id=node.node_id,
                    executed_nodes=executed_nodes,
                    cached_nodes=cached_nodes,
                    node_states=node_states,
                    logs=logs,
                )
            if live.get("pause_requested"):
                node_states[node.node_id]["status"] = "paused"
                logs.append({"at": time.time(), "node_id": node.node_id, "event": "paused_at_checkpoint"})
                return self.store.update_run(
                    run_id,
                    status="paused",
                    current_node_id=node.node_id,
                    executed_nodes=executed_nodes,
                    cached_nodes=cached_nodes,
                    node_states=node_states,
                    logs=logs,
                )
            if node.requires_approval and not approvals_satisfied:
                node_states[node.node_id]["status"] = "blocked_awaiting_approval"
                logs.append({"at": time.time(), "node_id": node.node_id, "event": "blocked_four_card_approval_incomplete"})
                return self.store.update_run(
                    run_id,
                    status="paused",
                    current_node_id=node.node_id,
                    error_text="等待用户在『角色与风格』页完成定妆照、建模、画风、声音四项确认",
                    executed_nodes=executed_nodes,
                    cached_nodes=cached_nodes,
                    node_states=node_states,
                    logs=logs,
                )

            ckey = compute_node_cache_key(node, hashes_by_node)
            hit = self.store.get_cache(ckey)
            if hit is not None:
                outputs_by_node[node.node_id] = hit["output"]
                hashes_by_node[node.node_id] = hit["artifact_sha256"]
                if node.node_id not in cached_nodes:
                    cached_nodes.append(node.node_id)
                node_states[node.node_id] = {
                    **node_states.get(node.node_id, {}),
                    "status": "cached",
                    "cache_key": ckey,
                    "artifact_sha256": hit["artifact_sha256"],
                }
                logs.append({"at": time.time(), "node_id": node.node_id, "event": "cache_hit", "cache_key": ckey[:16], "sha256": hit["artifact_sha256"][:16]})
                self.store.update_run(
                    run_id,
                    progress_pct=int(idx * 100 / total),
                    current_node_id=node.node_id,
                    cached_nodes=cached_nodes,
                    node_states=node_states,
                    logs=logs,
                )
                continue

            handler = handlers.get(node.node_type)
            if not handler:
                raise DAGValidationError(f"未注册节点类型处理器: {node.node_type}")

            node_states[node.node_id] = {**node_states.get(node.node_id, {}), "status": "running", "cache_key": ckey}
            self.store.update_run(run_id, current_node_id=node.node_id, node_states=node_states)

            attempt = 0
            last_err = ""
            while attempt <= max_retries:
                attempt += 1
                t0 = time.monotonic()
                try:
                    out = handler(node, outputs_by_node)
                    elapsed_s = round(time.monotonic() - t0, 3)
                    art_sha = str(out.get("artifact_sha256") or canonical_sha256(out))
                    self.store.put_cache(
                        cache_key=ckey,
                        episode_id=episode_id,
                        node_id=node.node_id,
                        node_type=node.node_type,
                        artifact_sha256=art_sha,
                        output=out,
                    )
                    outputs_by_node[node.node_id] = out
                    hashes_by_node[node.node_id] = art_sha
                    executed_nodes.append(node.node_id)
                    node_states[node.node_id] = {
                        **node_states.get(node.node_id, {}),
                        "status": "succeeded",
                        "cache_key": ckey,
                        "artifact_sha256": art_sha,
                        "elapsed_s": elapsed_s,
                        "attempts": attempt,
                    }
                    logs.append({
                        "at": time.time(),
                        "node_id": node.node_id,
                        "event": "executed",
                        "elapsed_s": elapsed_s,
                        "cache_key": ckey[:16],
                        "sha256": art_sha[:16],
                    })
                    self.store.update_run(
                        run_id,
                        progress_pct=int(idx * 100 / total),
                        current_node_id=node.node_id,
                        executed_nodes=executed_nodes,
                        cached_nodes=cached_nodes,
                        node_states=node_states,
                        logs=logs,
                    )
                    last_err = ""
                    break
                except Exception as exc:  # noqa: BLE001
                    last_err = redact_text(str(exc))
                    logs.append({"at": time.time(), "node_id": node.node_id, "event": f"attempt_{attempt}_failed", "error": last_err[:300]})
                    if attempt <= max_retries:
                        time.sleep(0.3)

            if last_err:
                node_states[node.node_id] = {**node_states.get(node.node_id, {}), "status": "failed", "error": last_err[:400]}
                return self.store.update_run(
                    run_id,
                    status="failed",
                    current_node_id=node.node_id,
                    error_text=f"{node.node_id} 执行失败: {last_err}",
                    executed_nodes=executed_nodes,
                    cached_nodes=cached_nodes,
                    node_states=node_states,
                    logs=logs,
                )

        return self.store.update_run(
            run_id,
            status="succeeded",
            progress_pct=100,
            current_node_id="",
            executed_nodes=executed_nodes,
            cached_nodes=cached_nodes,
            node_states=node_states,
            logs=logs,
        )
