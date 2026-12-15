"""预算控制：每镜重试上限、每章成本上限，超限发事件而非静默继续。"""

from __future__ import annotations

from dataclasses import dataclass

from storyvision.core.events import bus
from storyvision.core.shot_manager.store import Store


@dataclass
class BudgetPolicy:
    max_retries_per_shot: int = 3
    max_cost_per_chapter: float = 1.0  # 元


class BudgetGuard:
    def __init__(self, store: Store, policy: BudgetPolicy | None = None):
        self.store = store
        self.policy = policy or BudgetPolicy()

    def can_retry(self, shot_id: str) -> bool:
        row = self.store.conn.execute(
            "SELECT retries FROM budget WHERE shot_id=?", (shot_id,)
        ).fetchone()
        current = int(row["retries"]) if row else 0
        if current >= self.policy.max_retries_per_shot:
            bus.emit("budget.over", {"shot_id": shot_id, "kind": "retries", "value": current})
            return False
        total = self._chapter_total(shot_id)
        if total > 0 and total >= self.policy.max_cost_per_chapter:
            bus.emit("budget.over", {"shot_id": shot_id, "kind": "cost", "value": total})
            return False
        return True

    def _chapter_total(self, shot_id: str) -> float:
        return float(self.store.conn.execute(
            """SELECT COALESCE(SUM(b.cost_estimate),0) FROM shots s
               JOIN budget b USING(shot_id)
               WHERE s.chapter_id=(SELECT chapter_id FROM shots WHERE shot_id=?)""", (shot_id,)
        ).fetchone()[0])

    def record(self, shot_id: str, cost: float = 0.0) -> int:
        retries = self.store.bump_retry(shot_id, cost)
        total = self._chapter_total(shot_id)
        if total > self.policy.max_cost_per_chapter:
            bus.emit("budget.over", {"shot_id": shot_id, "kind": "cost", "value": total})
        return retries