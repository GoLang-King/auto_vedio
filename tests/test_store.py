"""测试：Store（镜头级返工/预算）+ 技术检查模块导入。"""

import sqlite3

import pytest

from storyvision.core.shot_manager.shot import ShotCard, ShotRecord, ShotStatus
from storyvision.core.shot_manager.store import Store
from storyvision.core.shot_manager.budget import BudgetGuard, BudgetPolicy


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


def _card(shot_id: str) -> ShotCard:
    return ShotCard(
        shot_id=shot_id, plot_basis="原文片段", character_ids=["c1"],
        framing="中景", action="递出信封", duration_s=3.0,
        narration="她把红信封递了过去。", is_key_shot=True,
    )


def test_upsert_and_status(store):
    ch = store.create_chapter("第一章", "ch1.txt")
    store.upsert_shot(ch, _card("s01"))
    store.set_status("s01", ShotStatus.RENDERING, backend="tela")
    card, rec = store.get_shot("s01")
    assert rec.status == ShotStatus.RENDERING
    assert rec.backend == "tela"


def test_candidate_isolation(store):
    """镜头级返工核心：改第 4 镜只影响第 4 镜。"""
    ch = store.create_chapter("第一章")
    for sid in ("s01", "s02", "s03", "s04"):
        store.upsert_shot(ch, _card(sid))
        store.set_status(sid, ShotStatus.ACCEPTED)
        store.add_candidate(sid, f"/out/{sid}_v1.mp4", "tela", accepted=True)
    # 重做 s03：加新候选并选定（每个镜头各自从 id=1 开始计数）
    store.add_candidate("s03", "/out/s03_v2.mp4", "wan")
    new_id = store.candidates_of("s03")[-1]["id"]
    store.accept_candidate("s03", new_id)
    # s03 旧候选归零，其余镜头不动
    cands = {c["id"]: c for c in store.candidates_of("s03")}
    assert cands[new_id]["accepted"] == 1
    assert sum(1 for c in cands.values() if c["accepted"]) == 1
    for sid in ("s01", "s02", "s04"):
        assert store.candidates_of(sid)[0]["accepted"] == 1
    _, rec3 = store.get_shot("s03")
    assert str(rec3.selected) == "/out/s03_v2.mp4"


def test_budget(store):
    ch = store.create_chapter("第一章")
    store.upsert_shot(ch, _card("s01"))
    guard = BudgetGuard(store, BudgetPolicy(max_retries_per_shot=2))
    assert guard.can_retry("s01")
    guard.record("s01", 0.1)
    guard.record("s01", 0.1)
    assert not guard.can_retry("s01")  # 达到上限
    report = store.budget_report()
    assert report[0]["retries"] == 2
    assert abs(report[0]["cost"] - 0.2) < 1e-9


def test_technical_import():
    from storyvision.core.acceptance.technical import TechReport, probe  # noqa: F401