"""The AI edit planner must respect a finite user-owned media bin."""
from __future__ import annotations

import json

import pytest

from storyvision.core.pipeline import material_edit, media_index
from storyvision.core.editors.subtitle import Cue, write_ass, write_srt


def test_ai_planner_keeps_opening_and_ending_when_library_is_small(monkeypatch):
    from storyvision.core.models import llm
    monkeypatch.setattr(llm, "llm_settings", lambda: {"model": "fixture", "base_url": "http://localhost/v1", "api_key": ""})
    def reply(messages, **_):
        assert "2–3 段" in messages[0]["content"]
        assert json.loads(messages[1]["content"])["available_media"][0]["keywords"] == "dark corridor"
        return json.dumps({"title": "雨夜", "beats": [
            {"query": f"shot {i}", "caption": "", "seconds": 3, "mood": "悬疑"}
            for i in range(5)]})
    monkeypatch.setattr(llm, "_chat", reply)
    plan = material_edit.plan_edit("雨夜", planner="llm", max_beats=3,
                                   available_media=[
                                       {"id": "A01", "title": "hallway", "keywords": "dark corridor"},
                                       {"id": "A02", "title": "woman", "keywords": "woman door", "caption_zh": "女孩握着钥匙"},
                                       {"id": "A03", "title": "key", "keywords": "hand keys"}])
    assert [b.query for b in plan.beats] == ["hallway", "woman", "key"]
    assert len({b.asset_id for b in plan.beats}) == 3
    assert plan.beats[1].caption == "女孩握着钥匙"
    assert len(material_edit.plan_edit("雨夜", max_beats=2).beats) == 2
    with pytest.raises(ValueError, match="两份不同"):
        material_edit.plan_edit("雨夜", max_beats=1)


def test_local_media_caption_is_cached_without_changing_original(tmp_path, monkeypatch):
    assert media_index.MediaCaption.model_validate({"description": "a dark corridor",
        "keywords": ["dark", "corridor"], "caption_zh": "黑暗走廊"}).keywords == "dark, corridor"
    source = tmp_path / "S01.mp4"
    source.write_bytes(b"synthetic fixture")
    calls = []
    def caption(_):
        calls.append(1)
        return media_index.MediaCaption(description="Empty wet hotel corridor",
            keywords="hotel corridor amber lamps rain", caption_zh="湿漉漉的走廊")
    monkeypatch.setattr(media_index, "_caption", caption)
    one = media_index.index_local_media(tmp_path)
    two = media_index.index_local_media(tmp_path)
    assert one[0].keywords == two[0].keywords == "hotel corridor amber lamps rain"
    assert len(calls) == 1
    assert source.read_bytes() == b"synthetic fixture"
    assert json.loads((tmp_path / "assets.json").read_text())["S01.mp4"]["sha256"]


def test_material_caption_is_short_and_hard_wrapped(tmp_path):
    sentence = "一条黑暗狭窄的走廊，两侧有窗户，尽头是一扇明亮的窗户，地面湿漉漉的。"
    short = material_edit._short_caption(sentence)
    assert short == "一条黑暗狭窄的走廊"
    long = "一名身穿深色外套的年轻女子站在走廊里，手里拿着钥匙"
    assert len(material_edit._short_caption(long)) <= 20
    cue = Cue(0, 3, "一二三四五六七八九十一二三四五六七八九十")
    ass = write_ass([cue], tmp_path / "captions.ass", width=480, height=864).read_text()
    srt = write_srt([cue], tmp_path / "captions.srt").read_text()
    assert r"\N" in ass and "\n" in srt.split("--> ")[1]
