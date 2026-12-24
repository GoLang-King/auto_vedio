"""Offline tests for the material-sourcing adapters, API and audio modes."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from storyvision.adapters.crawlers import music as music_mod
from storyvision.adapters.crawlers import movies as movie_mod
from storyvision.adapters.crawlers.base import CrawlerError


def test_music_html_parser_supports_single_quoted_extra_and_errors():
    page = """
    <div class="error-msg"><i class="fa"></i> 搜索失败: 汽水音乐: signer required</div>
    <li class="song-card"
        data-id="123"
        data-source="netease"
        data-album="晴天"
        data-duration="270"
        data-name="晴天 &amp; 雨"
        data-artist="周杰伦"
        data-cover="http://example.test/c.jpg"
        data-page_url="https://music.example/song/123"
        data-preview_url="https://media.example/preview/123.mp3"
        data-extra='{&#34;song_id&#34;:&#34;123&#34;}'></li>
    <li class="song-card" data-id="BV1xx|22" data-source="bilibili" data-name="晴天 MV" data-artist="up" data-duration="267"></li>
    """
    cards, errors = music_mod._parse_music_html(page)
    assert len(cards) == 2 and errors == ["搜索失败: 汽水音乐: signer required"]
    first = cards[0].public()
    assert first["id"] == "123" and first["name"] == "晴天 & 雨"
    assert first["artist"] == "周杰伦" and first["duration"] == 270
    assert first["extra"] == {"song_id": "123"}
    assert first["source_label"] == "网易云音乐"
    assert first["page_url"] == "https://music.example/song/123"
    assert first["preview_url"] == "https://media.example/preview/123.mp3"
    assert cards[1].source == "bilibili" and cards[1].id == "BV1xx|22"


def test_qq_search_has_official_page_but_no_invented_preview(monkeypatch):
    class Response:
        status_code = 200

        def json(self):
            return {"code": 0, "data": {"song": {"list": [{
                "mid": "mid123", "name": "授权状态待核验", "interval": 180,
                "album": {"mid": "album123", "name": "Album"},
                "singer": [{"name": "Artist"}], "pay": {},
            }]}}}

    class Session:
        def get(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr(music_mod, "_music_session", lambda: Session())
    result = music_mod.qq_search("授权状态待核验")[0].public()
    assert result["page_url"] == "https://y.qq.com/n/ryqq/song/mid123"
    assert result["preview_url"] == ""


def test_qq_download_is_refused_without_platform_authorized_audio(monkeypatch, tmp_path):
    monkeypatch.setattr(music_mod, "asset_dir", lambda _kind: tmp_path)
    with pytest.raises(CrawlerError, match="不通过匿名取流"):
        music_mod.download_music({"source": "qq", "id": "mid123", "name": "licensed test"})
    assert not list(tmp_path.iterdir())


def test_audio_selection_modes():
    assert music_mod.audio_selection("original", "ignored") == {
        "audio_mode": "original", "music_id": "", "bgm_path": "", "music": None}
    assert music_mod.audio_selection("auto", "")["audio_mode"] == "auto"
    with pytest.raises(CrawlerError) as track:
        music_mod.audio_selection("track", "")
    assert track.value.status_code == 422
    with pytest.raises(CrawlerError) as mix:
        music_mod.audio_selection("mix", "")
    assert mix.value.status_code == 422
    with pytest.raises(CrawlerError):
        music_mod.audio_selection("karaoke", "")
    with pytest.raises(CrawlerError) as missing:
        music_mod.audio_selection("track", "0" * 16)
    assert missing.value.status_code == 404


def test_prompt_chunks_skip_movie_title_and_filler_words():
    assert movie_mod._extract_prompt_chunks("找小丑在阶梯上跳舞的片段", "小丑") == ["阶梯", "跳舞"]
    assert movie_mod._extract_prompt_chunks("找安迪越狱的片段", "肖申克的救赎") == ["安迪越狱"]
    assert movie_mod._extract_prompt_chunks("find Joker dancing on the stairs clip", "Joker") == ["dancing", "stairs"]
    # If the prompt only repeats the movie/character title, no extra chunks remain.
    assert movie_mod._extract_prompt_chunks("找小丑的片段", "小丑") == []


def test_title_matching_requires_multiple_tokens_for_multiword_titles():
    assert movie_mod._matches_title("The Great Train Robbery (1978)", "The Great Train Robbery")
    assert not movie_mod._matches_title("Strangers on a Train", "The Great Train Robbery")
    assert movie_mod._matches_title("小丑 Joker (2019) 完整版", "小丑")
    assert movie_mod._matches_title("女友礼拜五 His Girl Friday", "His Girl Friday")
    assert movie_mod._display_query_title("肖申克的救赎 完整版 1994") == "肖申克的救赎"
    assert movie_mod._display_query_title("Joker 2019 full movie") == "Joker"


def test_subtitle_parser_and_keyword_candidates(tmp_path: Path):
    srt = tmp_path / "movie.srt"
    srt.write_text("""1
00:00:01,95 --> 00:00:03,50
<font color="#fff">小丑</font>在阶梯上跳舞。

2
00:00:05,000 --> 00:00:07,000
安迪说：希望是好事。

3
00:00:12,000 --> 00:00:14,000
{\\an8}小丑又开始跳舞。
""", "utf-8")
    cues = movie_mod._parse_subtitles(srt)
    assert [c["text"].replace(" ", "") for c in cues] == ["小丑在阶梯上跳舞。", "安迪说：希望是好事。", "小丑又开始跳舞。"]
    assert cues[0]["start"] == 1.95 and cues[0]["end"] == 3.5  # ASR SRT uses centiseconds
    candidates = movie_mod._subtitle_candidates(srt, ["阶梯", "跳舞"], limit=3, duration=30.0)
    assert len(candidates) == 2
    assert candidates[0]["snippet"].replace(" ", "") == "小丑在阶梯上跳舞。"
    assert candidates[0]["start"] <= 1.0 and candidates[0]["end"] >= 3.5
    assert "阶梯" in candidates[0]["hits"] and "跳舞" in candidates[0]["hits"]
    assert all(c["end"] <= 30.0 for c in candidates)


def test_crawler_http_contracts(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    import importlib

    api = importlib.import_module("storyvision.api.app")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    submitted = []
    monkeypatch.setattr(api._workers, "submit", lambda *args: submitted.append(args))
    monkeypatch.setattr(api._io_workers, "submit", lambda *args: submitted.append(args))

    def fake_search(query, sources=None, limit=12):
        return {"query": query, "results": [{"id": "1", "source": "qq", "name": "晴天",
                "artist": "周杰伦", "duration": 269, "source_label": "QQ音乐"}],
                "warnings": [], "sources": [{"key": "qq", "label": "QQ音乐", "status": "ok"}]}

    monkeypatch.setattr(music_mod, "search_music", fake_search)
    client = TestClient(api.app)
    res = client.get("/api/crawler/music/search", params={"q": "晴天", "sources": "qq,netease"})
    assert res.status_code == 200 and res.json()["results"][0]["name"] == "晴天"
    assert client.get("/api/crawler/music/file/not-an-id").status_code == 422

    # A new studio plan can request "track" mode, but must reference a downloaded music asset.
    res = client.post("/api/studio", json={"mode": "prompt", "prompt": "A short continuous shot of a blue paper boat on a rainy street.",
                                           "audio_mode": "track", "music_id": ""})
    assert res.status_code == 422 and "配乐" in res.json()["detail"]

    # Material tasks reject "track" without a music asset and a single movie clip.
    base = {"topic": "雨夜", "commons": True, "planner": "template"}
    res = client.post("/api/materials", json={**base, "audio_mode": "track", "music_id": ""})
    assert res.status_code == 422
    res = client.post("/api/materials", json={**base, "audio_mode": "mix", "music_id": ""})
    assert res.status_code == 422
    res = client.post("/api/materials", json={**base, "audio_mode": "original", "media_clip_ids": ["0" * 16]})
    assert res.status_code == 422 and "至少选择 2 段" in res.json()["detail"]
    res = client.post("/api/materials", json={**base, "audio_mode": "original"})
    assert res.status_code == 202 and submitted
    assert (tmp_path / res.json()["task_id"] / "material_request.json").is_file()
