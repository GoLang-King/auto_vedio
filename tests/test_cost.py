"""成本核算：本地/远程分账、UNKNOWN 语义、预算闸门。"""

from __future__ import annotations

import json

import pytest

from storyvision.core.cost import (
    UNKNOWN,
    BudgetExceeded,
    CostManager,
    UNIT_IMAGE,
    UNIT_TTS_CHAR,
)


def test_unknown_price_is_not_zero():
    """价格表缺项必须标 UNKNOWN，不能悄悄当免费。"""
    cm = CostManager({"services": {}})
    e = cm.remote("clip", "video_api", "video_second", 5.0)
    assert e.cost == UNKNOWN
    assert not e.known
    t = cm.totals()
    assert t["unknown_entries"] == 1
    assert t["remote_api_cost"] == 0.0  # 未知不计入金额，但条目数如实记录


def test_local_gpu_separate_from_api():
    """本地 GPU 时间不进 API 账，但秒数如实累计。"""
    cm = CostManager({"local": {"gpu_second": 0.0}, "services": {}})
    cm.local_gpu("keyframe", "tela", seconds=23.7, model="h3")
    t = cm.totals()
    assert t["local_gpu_seconds"] == 23.7
    assert t["remote_api_cost"] == 0.0
    assert t["local_notional_cost"] == 0.0


def test_priced_tokens_and_images():
    cm = CostManager({
        "services": {
            "llm": {"token_in_per_1k": 0.002, "token_out_per_1k": 0.004},
            "image_api": {UNIT_IMAGE: 0.35},
            "edge_tts": {UNIT_TTS_CHAR: 0.0001},
        },
        "currency": "CNY",
    })
    cm.tokens("analyze", "llm", model="m", prompt_tokens=2000, completion_tokens=1000)
    cm.remote("character", "image_api", UNIT_IMAGE, 2)
    cm.remote("tts", "edge_tts", UNIT_TTS_CHAR, 500)
    t = cm.totals()
    # 2000/1000*0.002 = 0.004；1000/1000*0.004 = 0.004；2*0.35=0.7；500*0.0001=0.05
    assert round(t["remote_api_cost"], 6) == 0.758
    assert t["unknown_entries"] == 0


def test_budget_gate_blocks_only_remote():
    cm = CostManager({
        "services": {"image_api": {UNIT_IMAGE: 1.0}},
        "budget_cny": 2.0,
    })
    cm.remote("scene", "image_api", UNIT_IMAGE, 1)
    cm.require_budget(1.0)  # 1 + 1 = 2，不超
    with pytest.raises(BudgetExceeded):
        cm.require_budget(1.5)
    # 本地渲染永远不受预算影响
    cm.local_gpu("clip", "tela", seconds=600)
    assert cm.totals()["budget_exceeded"] is False


def test_ledger_and_markdown(tmp_path):
    cm = CostManager({"services": {}}, ledger=tmp_path / "cost.json", project_id="t1")
    cm.local_gpu("clip", "tela", seconds=12)
    cm.remote("tts", "edge_tts", UNIT_TTS_CHAR, 10)
    cm.storage("output", nbytes=5_000_000)
    p = cm.write(tmp_path / "cost.json", tmp_path / "COST_REPORT.md")
    data = json.loads(p.read_text())
    assert data["totals"]["project"] == "t1"
    md = (tmp_path / "COST_REPORT.md").read_text()
    assert "UNKNOWN" in md and "价格未配置" in md
