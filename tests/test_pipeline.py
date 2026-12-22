"""测试：LLM 输出解析 + novel2video 流水线（mock LLM，不依赖网络）。"""

import json
from pathlib import Path

import pytest

from storyvision.core.models.llm import ShotCard, _extract_json, chapter_to_shot_cards
from storyvision.core.pipeline.novel2video import PipelineOptions, run
from storyvision.core.shot_manager.store import Store

MOCK_CARDS = {
    "shots": [
        {
            "shot_id": "s01", "plot_basis": "停电了，走廊一片漆黑。",
            "character_ids": [], "framing": "全景",
            "action": "漆黑走廊→应急灯亮起→她站在门口",
            "duration_s": 3, "narration": "停电的那一刻，整层楼沉进了黑暗。",
            "is_key_shot": False,
        },
        {
            "shot_id": "s02", "plot_basis": "她把红信封递了过去。",
            "character_ids": ["c1", "c2"],
            "costume_props": {"c1": "黑色风衣"},
            "framing": "近景",
            "action": "她举起信封→递出→对方接住",
            "duration_s": 4, "narration": "红信封在黑暗里像一小簇火。",
            "is_key_shot": True,
        },
    ]
}


def test_extract_json_fenced():
    raw = "```json\n" + json.dumps(MOCK_CARDS) + "\n```"
    assert _extract_json(raw)["shots"][0]["shot_id"] == "s01"


def test_extract_json_with_noise():
    raw = "好的，这是镜头单：\n" + json.dumps(MOCK_CARDS) + "\n希望有帮助"
    assert len(_extract_json(raw)["shots"]) == 2


def test_pipeline_with_mock_llm(tmp_path, monkeypatch):
    """mock 掉网络调用，验证 章节→镜头单→落盘→预览 全链路。"""
    import storyvision.core.pipeline.novel2video as n2v

    monkeypatch.setattr(n2v, "chapter_to_shot_cards", lambda text, **_: [ShotCard.model_validate(c) for c in MOCK_CARDS["shots"]])

    db = tmp_path / "t.db"
    opts = PipelineOptions(db=str(db), out_dir=tmp_path / "out")
    report = run("停电了。她把红信封递了过去。", title="第一章", opts=opts)

    assert report.shots == 2 and report.key_shots == 1
    assert report.preview is not None and report.preview.exists()
    assert report.preview.stat().st_size > 0

    store = Store(str(db))
    shots = store.list_shots(report.chapter_id)
    assert len(shots) == 2
    # 两镜都有已选预览候选
    for card, rec in shots:
        assert rec.selected is not None
    store.close()