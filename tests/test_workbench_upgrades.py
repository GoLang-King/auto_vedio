"""Regression tests for full-movie sourcing, crawler guard and long-form storyboards."""
from __future__ import annotations

import importlib
import hashlib
import io
import json
import random
import tarfile
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

from storyvision.adapters.crawlers import (
    bilibili, cms_movies, douyin, guard, movies, net, novels, visual_refs,
)
from storyvision.adapters.crawlers.base import CrawlerError
from storyvision.adapters.crawlers.runtime import jobs
from storyvision.core.director import analyze as director_analyze
from storyvision.core.director.bible import Shot, StoryBible


# ------------------------------------------------------------------ movies


def test_cms_card_filtering_prefers_single_feature_and_m3u8_group():
    source = {"name": "测试源", "url": "https://cms.example/api.php/provide/vod"}
    rows = [
        {"vod_id": 1, "vod_name": "东邪西毒(粤语版)", "vod_year": "1994", "vod_content": "武侠经典",
         "vod_play_from": "ukm3u8$$$ukyun",
         "vod_play_url": "正片$https://cdn.example/a/index.m3u8$$$正片$https://play.example/share/1"},
        {"vod_id": 2, "vod_name": "东邪西毒[电影解说]", "vod_year": "1994",
         "vod_play_from": "m3u8", "vod_play_url": "正片$https://cdn.example/b/index.m3u8"},
        {"vod_id": 3, "vod_name": "华山论剑之东邪西毒", "vod_year": "2025",
         "vod_play_from": "m3u8", "vod_play_url": "第01集$https://cdn.example/c/index.m3u8"},
        {"vod_id": 4, "vod_name": "东邪西毒", "vod_year": "1994",
         "vod_play_from": "feifan$$$ffm3u8",
         "vod_play_url": "HD粤语$https://play.example/share/2#HD国语$https://play.example/share/3"
                         "$$$HD国语$https://cdn.example/d/index.m3u8#HD粤语$https://cdn.example/e/index.m3u8"},
        {"vod_id": 5, "vod_name": "东邪西毒", "vod_year": "2008",
         "vod_play_from": "m3u8",
         "vod_play_url": "第01集$https://cdn.example/f/index.m3u8#第02集$https://cdn.example/g/index.m3u8"},
    ]
    cards = [card for rank, row in enumerate(rows) if (card := cms_movies._card(source, row, "东邪西毒", rank))]
    assert [card["id"].split(":")[-1] for card in cards] == ["1", "4"]
    first = cards[0]
    assert first["source"] == "cms" and first["full_movie"] is True
    assert first["direct"] is True and first["play_from"] == "ukm3u8"
    assert first["stream_url"].endswith("/a/index.m3u8")
    # The m3u8 group for the alternate release is chosen over share pages.
    assert any(c["direct"] and "ffm3u8" == c["play_from"] for c in cards)
    # TV series and episode-labelled groups never qualify as a feature film.
    assert not cms_movies._group_is_movie({"entries": [{"label": "第01集", "url": "https://x/a"}]})
    assert not cms_movies._group_is_movie({"entries": [{"label": f"第{i:02d}集", "url": "https://x/a"}
                                                         for i in range(1, 4)]})


def test_verified_full_title_rejects_commentary_and_audio_only():
    assert movies._is_verified_full_title("东邪西毒", "", "东邪西毒")
    assert movies._is_verified_full_title("东邪西毒 完整版", "", "东邪西毒")
    assert not movies._is_verified_full_title(
        "《东邪西毒》比灭霸响指更绝，那坛醉生梦死酒", "", "东邪西毒")
    assert not movies._is_verified_full_title("东邪西毒终极版音轨", "", "东邪西毒")
    assert not movies._is_verified_full_title("经典老港剧《中神通王重阳》", "", "东邪西毒")


def test_search_movies_returns_cms_results_without_bilibili_noise(monkeypatch):
    card = {"source": "cms", "source_label": "LibreTV · 测试源", "id": "测试源:1",
            "title": "东邪西毒(粤语版)", "clip_title": "东邪西毒", "year": "1994",
            "play_url": "https://cdn.example/a/index.m3u8", "stream_url": "https://cdn.example/a/index.m3u8"}
    monkeypatch.setattr(cms_movies, "search_cms", lambda query, limit=8: {
        "results": [card], "errors": [], "sources_used": ["测试源"], "origin": "test"})
    monkeypatch.setattr(movies, "_bili_full_movie_candidates",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("B站不应被调用")))
    result = movies.search_movies("东邪西毒", limit=8)
    assert result["results"][0]["source"] == "cms"
    assert result["providers"][0]["key"] == "libretv" and result["providers"][0]["status"] == "ok"


def test_cms_download_uses_ytdlp_and_rejects_trailers(monkeypatch, tmp_path):
    monkeypatch.setenv("STORYVISION_WEB_DIR", str(tmp_path))
    monkeypatch.setattr(cms_movies, "resolve_candidate",
                        lambda row: ("https://cdn.example/movie.m3u8", {"User-Agent": "test"}))
    called = {}

    def fake_download(url, dest_dir, *, fmt, headers, hook, prefix):
        called.update(url=url, fmt=fmt, headers=headers, prefix=prefix)
        out = dest_dir / "source.mp4"
        out.write_bytes(b"fake-video")
        if hook:
            hook(50, 5, 10, 0)
        return out

    monkeypatch.setattr(movies, "_ytdlp_download", fake_download)
    monkeypatch.setattr(movies, "_probe_media", lambda path: {
        "has_video": True, "duration_s": 6000.0, "width": 1280, "height": 720, "has_audio": True})
    ctx = SimpleNamespace(job_id="c00000000000001", progress=lambda *a, **k: None)
    meta = movies._run_movie_download(ctx, {
        "source": "cms", "id": "测试源:1", "title": "东邪西毒(粤语版)", "clip_title": "东邪西毒",
        "url": "https://play.example/share/1",
        "stream_candidates": [{"url": "https://cdn.example/movie.m3u8", "label": "正片", "direct": True}],
    })
    assert meta["source"] == "cms" and meta["duration_s"] == 6000.0
    assert called["url"] == "https://cdn.example/movie.m3u8" and called["prefix"] == "source"
    assert "height<=480" in called["fmt"]

    monkeypatch.setattr(movies, "_probe_media", lambda path: {
        "has_video": True, "duration_s": 30.0, "width": 1280, "height": 720, "has_audio": True})
    with pytest.raises(CrawlerError, match="疑似预告|片段"):
        movies._run_movie_download(ctx, {
            "source": "cms", "id": "测试源:2", "title": "东邪西毒",
            "stream_candidates": [{"url": "https://cdn.example/trailer.m3u8", "direct": True}],
        })


# ----------------------------------------------------------------- novels


def test_content_incomplete_detection_and_source_preference():
    assert novels._content_incomplete("他抬头看见……沾满了血污")
    assert novels._content_incomplete("故事讲完了。\n丁前溪")
    assert not novels._content_incomplete("故事讲完了，众人散去。" * 20)
    ordered = sorted([
        {"site": "qidian", "book_id": "1"},
        {"site": "shuhaige", "book_id": "2"},
        {"site": "biquge345", "book_id": "3"},
    ], key=novels._variant_rank)
    assert ordered[0]["site"] == "shuhaige"
    assert ordered[-1]["site"] == "qidian"


def test_search_novels_falls_back_and_prefers_complete_source(monkeypatch):
    monkeypatch.setattr(novels, "_sources_map", lambda: {
        "qidian": {"display_name": "起点中文网"},
        "shuhaige": {"display_name": "书海阁小说网"},
    })
    monkeypatch.setattr(novels, "_default_site_keys", lambda: ["qidian", "shuhaige"])
    monkeypatch.setattr(novels, "_quarantined_sites", lambda: set())
    calls = []

    def fake_post(path, payload, **kwargs):
        calls.append(payload)
        if len(calls) == 1:
            raise CrawlerError("临时超时", status_code=503)
        return {
            "results": [{
                "key": "测试书|作者", "title": "测试书", "author": "作者",
                "primary": {"site": "qidian", "book_id": "10", "url": "https://q/10"},
                "variants": [
                    {"site": "qidian", "book_id": "10", "url": "https://q/10"},
                    {"site": "shuhaige", "book_id": "20", "url": "https://s/20"},
                ],
            }],
            "sites": ["qidian", "shuhaige"],
            "warnings": [],
        }

    monkeypatch.setattr(novels, "_post_json", fake_post)
    result = novels.search_novels("测试书-唯一回归", limit=3)
    assert len(calls) >= 2 and result["attempts"] >= 2
    row = result["results"][0]
    assert row["site"] == "shuhaige" and row["variants"][0]["site"] == "shuhaige"
    assert row["recommended_variant"] == 0
    assert novels._variant_cache[("shuhaige", "20")][0]["site"] == "shuhaige"


def test_repair_source_text_and_storyboard_quality(monkeypatch):
    story = "前面的话。中间被模型省略了一大段剧情。后面的话。" * 8
    shot = Shot(shot_id="S01", source_text="前面的话。……后面的话。", image_prompt="x", video_prompt="y")
    director_analyze._repair_source_text(shot, story)
    assert shot.source_text in story and "……" not in shot.source_text

    # A full 12-shot, varied, coverage-complete plan passes the quality gate.
    target = 12
    text = ("第一段写开头人物出场。第二段写冲突逐渐升级。第三段写关键选择与动作。"
            "第四段写追逐和转折。第五段写高潮对决。第六段写余波与结局。") * 8
    segments = director_analyze._coverage_segments(text, target)
    sizes = ["远景", "近景", "中景", "特写", "全景", "中景", "近景", "特写", "全景", "中景", "近景", "远景"]
    angles = ["平视", "俯拍", "仰拍", "过肩", "平视", "侧拍"]
    moves = ["固定", "缓推", "固定", "横移"]
    durations = [5.0, 3.0, 4.5, 3.0, 5.5, 3.5, 4.0, 3.0, 5.0, 3.5, 4.5, 5.0]
    shots = []
    for index, segment in enumerate(segments):
        source = text[segment["start"]:min(segment["end"], segment["start"] + 24)]
        shots.append(Shot(
            shot_id=f"S{index + 1:02d}", source_text=source, image_prompt="img", video_prompt="vid",
            shot_size=sizes[index % len(sizes)], camera_angle=angles[index % len(angles)],
            camera_movement=moves[index % len(moves)], duration=durations[index % len(durations)],
        ))
    bible = StoryBible(title="完整分镜", shots=shots)
    assert director_analyze._quality_issues(bible, text, target) == []
    # A 3-shot all-medium plan is rejected before reaching the user.
    thin = StoryBible(title="单薄", shots=shots[:3])
    issues = director_analyze._quality_issues(thin, text, target)
    assert any("过少" in issue for issue in issues) and any("景别" in issue for issue in issues)


def test_analyze_chapter_repairs_source_and_accepts_varied_plan(monkeypatch):
    monkeypatch.setenv("STORYVISION_DISABLE_CRAWLER_MONITOR", "1")
    from storyvision.core.models import llm

    story = ("开头：林晚在雨夜走进旧车站，手里攥着一张褪色的票。"
             "发展：广播忽然响起她的名字，她回头看见空荡的站台尽头站着一个撑黑伞的人。"
             "冲突：那个人递来一封没有署名的信，信里只有一张纸船和一句警告。"
             "转折：她认出那是失踪多年的哥哥留下的字迹，决定不再逃离。"
             "高潮：列车进站，灯光扫过，她追着最后一节车厢奔跑。"
             "结局：天亮时她走出车站，把纸船放进积水，朝新的方向走去。") * 3
    target = director_analyze._target_shots(story)
    segments = director_analyze._coverage_segments(story, target)
    sizes = ["远景", "近景", "中景", "特写", "全景", "中景", "近景", "特写", "全景", "中景", "近景", "远景"]
    angles = ["平视", "俯拍", "仰拍", "过肩", "平视", "侧拍"]
    moves = ["固定", "缓推", "固定", "横移"]
    durations = [5.0, 3.0, 4.5, 3.0, 5.5, 3.5, 4.0, 3.0, 5.0, 3.5, 4.5, 5.0]
    shots = []
    for index, segment in enumerate(segments):
        source = story[segment["start"]:min(segment["end"], segment["start"] + 28)]
        if index == 0:
            # Simulate the small model compressing two sentences with an ellipsis.
            source = source[:10] + "……" + source[-10:]
        shots.append({
            "shot_id": f"S{index + 1:02d}", "source_text": source, "image_prompt": "image " * 5,
            "video_prompt": "motion " * 5, "shot_size": sizes[index % len(sizes)],
            "camera_angle": angles[index % len(angles)], "camera_movement": moves[index % len(moves)],
            "duration": durations[index % len(durations)], "visual": "画面", "action": "动作",
        })
    payload = {"title": "雨夜车站", "logline": "故事", "style": "noir", "look": {}, "characters": [],
               "scenes": [], "timeline": [], "shots": shots}

    def fake_chat(messages, **kwargs):
        usage_out = kwargs.get("usage_out")
        if usage_out is not None:
            usage_out.update(prompt_tokens=10, completion_tokens=10, total_tokens=20, model="test")
        return json.dumps(payload, ensure_ascii=False)

    monkeypatch.setattr(llm, "_chat", fake_chat)
    monkeypatch.setattr(llm, "llm_settings", lambda *a, **k: {"model": "test", "base_url": "http://x", "api_key": ""})
    bible = director_analyze.analyze_chapter(story, strict_source=True, max_retries=0)
    assert len(bible.shots) == target
    assert all(shot.source_text in story for shot in bible.shots)
    assert "……" not in bible.shots[0].source_text


# ------------------------------------------------------------------- guard


def test_guard_detects_policy_change_and_triggers_remediation(monkeypatch, tmp_path):
    monkeypatch.setenv("STORYVISION_WEB_DIR", str(tmp_path))
    monkeypatch.setattr(guard, "_loaded", False)
    monkeypatch.setattr(guard, "_state", {})
    monkeypatch.setattr(guard, "tool_status", lambda: {
        "novel": {"installed": True, "running": True, "version": "v1.0.24"}})
    monkeypatch.setattr(guard, "_state_path", lambda: tmp_path / "guard_state.json")
    monkeypatch.setattr(guard, "_check_upstream", lambda: {
        "current": "1.0.24", "latest": "1.0.24", "comparison": 0, "newer": False,
        "mirrors": [], "published_at": "", "error": "", "checked_at": 0,
    })
    probe_calls = {"n": 0}

    def fake_probe(site, keyword):
        probe_calls["n"] += 1
        if probe_calls["n"] <= len(guard.PROBE_SITES):
            return {"site": site, "ok": True, "signature": "ok", "error": "", "count": 1,
                    "latency_s": 0.1, "at": 0}
        if site == "qidian":
            return {"site": site, "ok": False, "signature": "403", "error": "HTTP 403",
                    "count": 0, "latency_s": 0.1, "at": 0}
        return {"site": site, "ok": True, "signature": "ok", "error": "", "count": 1,
                "latency_s": 0.1, "at": 0}

    monkeypatch.setattr(guard, "_probe_site", fake_probe)
    remediations = []

    def fake_remediate(reasons, failed):
        remediations.append((reasons, failed))
        return {"at": 0, "elapsed_s": 0.1, "reasons": reasons,
                "actions": ["已重启小说爬虫助手并刷新会话"], "errors": [],
                "upgrade": {"attempted": False, "upgraded": False},
                "failed_sites": failed, "recovered": [], "still_failed": [],
                "deferred": False, "retry": []}

    monkeypatch.setattr(guard, "_remediate", fake_remediate)
    first = guard.check_once(manual=True, remediate=True)
    assert first["status"] == "ok" and first["checks"] == 1
    second = guard.check_once(manual=True, remediate=True)
    assert second["policy_version"] == 2
    assert remediations and any("反爬策略变化" in reason for reason in remediations[0][0])
    assert "qidian" in remediations[0][1]
    assert second["last_remediation"]["actions"]
    assert (tmp_path / "guard_state.json").is_file()


def test_auto_upgrade_novel_replaces_binary_and_keeps_backup(monkeypatch, tmp_path):
    monkeypatch.setenv("STORYVISION_WEB_DIR", str(tmp_path))
    binary = tmp_path / "tools" / "novel-dl"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"old-binary")
    monkeypatch.setattr(guard, "tool_binary", lambda name: binary)

    archive_path = tmp_path / "release.tar.gz"
    payload = b"new-binary" + random.Random(7).randbytes(1_100_000)
    with tarfile.open(archive_path, "w:gz") as tar:
        info = tarfile.TarInfo(name="./novel-dl")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    archive_bytes = archive_path.read_bytes()

    class FakeResponse:
        def raise_for_status(self):
            return None

        def iter_content(self, size):
            yield archive_bytes

    class FakeStream:
        def __enter__(self):
            return FakeResponse()

        def __exit__(self, *exc):
            return None

    monkeypatch.setattr(guard, "external_get_stream", lambda url: FakeStream())
    result = guard._auto_upgrade_novel({
        "current": "1.0.24", "latest": "9.9.9", "comparison": 1, "newer": True,
        "mirrors": [], "published_at": "", "error": "", "checked_at": 0,
    })
    assert result["upgraded"] is True and result["to"] == "9.9.9"
    assert binary.stat().st_size == len(payload)
    assert result["backup"]
    backup = Path(result["backup"])
    assert backup.is_file() and backup.read_bytes() == b"old-binary"


# ------------------------------------------------------------------ history


def test_history_delete_and_clear_skips_active_projects(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    monkeypatch.setenv("STORYVISION_DISABLE_CRAWLER_MONITOR", "1")
    api = importlib.import_module("storyvision.api.app")
    studio = importlib.import_module("storyvision.api.studio")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    for task_id, status in (
        ("s1111111111111111", "prompts"),
        ("s2222222222222222", "done"),
        ("s3333333333333333", "running"),
    ):
        wd = tmp_path / task_id
        (wd / "input").mkdir(parents=True)
        studio._save(wd / "input/studio.json", {"title": f"项目 {task_id[-2:]}"})
        studio._save(wd / "studio_state.json", {"status": status})
    client = TestClient(api.app)
    assert len(client.get("/api/studio").json()) == 3
    assert client.delete("/api/studio/s3333333333333333").status_code == 409
    assert (tmp_path / "s3333333333333333").is_dir()
    res = client.delete("/api/studio/s1111111111111111")
    assert res.status_code == 200 and res.json()["deleted"] == "s1111111111111111"
    assert not (tmp_path / "s1111111111111111").exists()
    cleared = client.post("/api/studio/clear-history")
    assert cleared.status_code == 200
    assert cleared.json()["deleted"] == ["s2222222222222222"]
    assert [row["task_id"] for row in cleared.json()["skipped"]] == ["s3333333333333333"]
    assert (tmp_path / "s3333333333333333").is_dir()


# --------------------------------------------------------- visual references


def test_visual_reference_search_uses_anonymous_bilibili_and_douyin(monkeypatch):
    rows = [
        {"bvid": "BV1good00001", "title": "雨夜霓虹电影感空镜", "description": "城市 雨夜 光影",
         "duration": "0:28", "author": "摄影", "play": 100, "pic": "//i.example/a.jpg"},
        {"bvid": "BV1song00001", "title": "雨夜的第一章 【Hi-Res无损】", "description": "歌曲",
         "duration": "4:20", "author": "音乐", "play": 999999},
        {"bvid": "BV1toolong01", "title": "雨夜霓虹 长视频", "description": "雨夜",
         "duration": "1:30:00", "author": "x", "play": 500},
    ]
    from storyvision.adapters.crawlers import movies as film_tools
    monkeypatch.setattr(film_tools, "_bili_search_raw", lambda query, **kw: rows)
    cards, provider = visual_refs._bili_search("雨夜 霓虹", 8)
    assert provider["status"] == "ok" and len(cards) == 1
    assert cards[0]["id"] == "BV1good00001" and cards[0]["source"] == "bilibili"

    capture = {}

    def fake_douyin_search(query, limit=10, **kwargs):
        capture.update(query=query, limit=limit, max_duration=kwargs.get("max_duration"))
        return ([{
            "id": "7256712431001537846", "source": "douyin", "source_label": "抖音",
            "title": "一起去满洲里看大象吗", "description": "一起去满洲里看大象吗 #大象席地而坐",
            "cover": "https://p.example/c.webp", "duration": 59.3, "duration_text": "0:59",
            "uploader": "Believer.67", "url": "https://www.douyin.com/video/7256712431001537846",
            "stream_url": "https://v26.example/play.mp4",
            "stream_urls": ["https://v26.example/play.mp4", "https://aweme.snssdk.com/aweme/v1/play/?video_id=v0"],
            "provider": "douyin", "digg_count": 100,
        }], {
            "key": "douyin", "label": "抖音", "status": "ok", "count": 1, "message": "",
            "transport": "h5-msite-ttwid",
        })

    monkeypatch.setattr(douyin, "search_videos", fake_douyin_search)
    dy_cards, dy_provider = visual_refs._douyin_search("大象席地而坐", 8)
    assert len(dy_cards) == 1 and dy_provider["status"] == "ok"
    assert capture["query"] == "大象席地而坐" and capture["max_duration"] == 1800
    assert dy_cards[0]["stream_url"].startswith("https://v26.example/")
    assert len(dy_cards[0]["stream_urls"]) == 2

    merged = visual_refs.search_visual_refs("雨夜 霓虹", sources=["bilibili", "douyin"], limit=8)
    assert merged["results"][0]["source"] == "bilibili"
    assert merged["results"][1]["source"] == "douyin"
    assert all(provider["status"] == "ok" for provider in merged["providers"])
    assert merged["warnings"] == []


def test_share_copy_extracts_embedded_video_url(monkeypatch):
    from storyvision.adapters.crawlers.base import extract_url

    share = (
        "7.43 复制打开抖音，看看【古卷残灯的作品】【自制ai动画】聊斋系列之《陆判》（上） "
        "本片取材... https://v.douyin.com/e9Ng10DA5xI/ :9pm 02/28 f@o.qE WMw:/"
    )
    assert extract_url(share) == "https://v.douyin.com/e9Ng10DA5xI/"
    assert extract_url("雨夜霓虹 电影感") == ""
    captured = {}
    card = {
        "source": "douyin", "source_label": "抖音", "id": "7716774470106500371",
        "title": "【自制ai动画】聊斋系列之《陆判》（上）", "uploader": "古卷残灯",
        "duration": 821.8, "duration_text": "13:41", "cover": "",
        "url": "https://www.douyin.com/video/7716774470106500371",
        "webpage_url": "https://www.douyin.com/video/7716774470106500371",
        "description": "", "stream_url": "https://v26.example/play.mp4",
        "stream_urls": ["https://v26.example/play.mp4"], "verified": True,
    }

    def fake_probe(url):
        captured["url"] = url
        return [dict(card)]

    monkeypatch.setattr(movies, "_probe_url", fake_probe)
    monkeypatch.setattr(
        visual_refs, "_run_platform_search",
        lambda query, selected, limit: (
            [],
            [{"key": "douyin", "label": "抖音", "status": "ok", "count": 0, "message": ""}],
        ),
    )
    result = visual_refs.search_visual_refs(share, sources=["douyin"], limit=10)
    assert captured["url"] == "https://v.douyin.com/e9Ng10DA5xI/"
    assert result["results"][0]["id"] == card["id"]
    assert result["results"][0]["reference_url"].endswith(card["id"])
    assert result["warnings"] == []

    movie_result = movies.search_movies(share, limit=4)
    assert captured["url"] == "https://v.douyin.com/e9Ng10DA5xI/"
    assert movie_result["results"][0]["id"] == card["id"]


def test_visual_reference_combines_share_link_and_keyword(monkeypatch):
    from storyvision.adapters.crawlers import movies as film_tools

    share = (
        "8.25 复制打开抖音，看看【Ai马的作品】你如果说谎你就会爆炸？# 情感 # 光山 # 遗憾... "
        "https://v.douyin.com/fkDOb7oHsnA/ u@F.uf :4pm lcN:/ 05/28"
    )
    assert visual_refs._keyword_from_share_text(share) == "你如果说谎你就会爆炸"
    link_card = {
        "source": "douyin", "source_label": "抖音", "id": "7719899505893625107",
        "title": "你如果说谎你就会爆炸？#情感 #光山 #遗憾", "uploader": "Ai马",
        "duration": 89.7, "duration_text": "1:29",
        "url": "https://www.douyin.com/video/7719899505893625107",
        "webpage_url": "https://www.douyin.com/video/7719899505893625107",
        "stream_url": "https://v26.example/play.mp4",
        "stream_urls": ["https://v26.example/play.mp4"],
    }
    keyword_card = {
        **link_card,
        "id": "7718012308983922405",
        "title": "说谎就会原地爆炸？！",
        "url": "https://www.douyin.com/video/7718012308983922405",
        "webpage_url": "https://www.douyin.com/video/7718012308983922405",
    }
    captured = {}

    def fake_probe(url):
        captured["probe"] = url
        return [dict(link_card)]

    def fake_search(query, selected, limit):
        captured["query"] = query
        return [dict(link_card), dict(keyword_card)], [
            {"key": "douyin", "label": "抖音", "status": "ok", "count": 2, "message": ""}
        ]

    monkeypatch.setattr(film_tools, "_probe_url", fake_probe)
    monkeypatch.setattr(visual_refs, "_run_platform_search", fake_search)
    result = visual_refs.search_visual_refs(share, sources=["douyin"], limit=5)
    assert captured["probe"] == "https://v.douyin.com/fkDOb7oHsnA/"
    assert captured["query"] == "你如果说谎你就会爆炸"
    assert [row["id"] for row in result["results"]] == [
        "7719899505893625107", "7718012308983922405",
    ]  # link first, keyword duplicate removed
    assert [p["key"] for p in result["providers"]] == ["url", "douyin"]
    assert result["warnings"] == []


def test_visual_reference_keeps_long_series_episodes(monkeypatch):
    rows = [
        {"bvid": "BV1lupan0001", "title": "【自制ai动画】聊斋系列之《陆判》（上）",
         "description": "古卷残灯 聊斋", "duration": "14:37", "author": "古卷残灯",
         "play": 100, "pic": ""},
        {"bvid": "BV1hourlong1", "title": "陆判 超长合集", "description": "聊斋",
         "duration": "1:30:00", "author": "x", "play": 100, "pic": ""},
    ]
    from storyvision.adapters.crawlers import movies as film_tools
    monkeypatch.setattr(film_tools, "_bili_search_raw", lambda query, **kw: rows)
    cards, provider = visual_refs._bili_search("古卷残灯 陆判", 10)
    assert provider["status"] == "ok"
    assert [card["id"] for card in cards] == ["BV1lupan0001"]


def test_reference_probe_uses_30_minute_limit(monkeypatch):
    row = {
        "source": "bilibili", "source_label": "哔哩哔哩", "id": "BV1lupan0001",
        "title": "【自制ai动画】聊斋系列之《陆判》（上）",
        "url": "https://www.bilibili.com/video/BV1lupan0001",
        "webpage_url": "https://www.bilibili.com/video/BV1lupan0001",
        "duration": 1003.4, "stream_url": "", "stream_urls": [],
    }
    monkeypatch.setattr(movies, "_probe_url", lambda url: [dict(row)])
    cards, providers = visual_refs._probe_reference_url("https://www.bilibili.com/video/BV1lupan0001")
    assert len(cards) == 1 and providers[0]["status"] == "ok"

    monkeypatch.setattr(movies, "_probe_url", lambda url: [{**row, "duration": 1801}])
    cards, providers = visual_refs._probe_reference_url("https://www.bilibili.com/video/BV1lupan0001")
    assert cards == [] and providers[0]["status"] == "error"
    assert "30 分钟" in providers[0]["message"]


def test_reference_search_surfaces_probe_error(monkeypatch):
    monkeypatch.setattr(movies, "_probe_url", lambda url: [{
        "source": "douyin", "source_label": "抖音", "id": "7716774470106500371",
        "title": "超长参考", "url": url, "webpage_url": url, "duration": 1801.0,
    }])
    result = visual_refs.search_visual_refs("https://v.douyin.com/e9Ng10DA5xI/", limit=10)
    assert result["results"] == []
    assert result["providers"][0]["status"] == "error"
    assert any("30 分钟" in warning for warning in result["warnings"])


def test_net_retry_backoff_and_cookie_and_stream_download(monkeypatch, tmp_path):
    sleeps: list[float] = []
    monkeypatch.setattr(net.time, "sleep", lambda seconds: sleeps.append(seconds))

    class Resp:
        def __init__(self, status, body=b"ok"):
            self.status_code = status
            self.content = body
            self.headers = {"content-type": "application/json"}
            self.text = body.decode("utf-8", "ignore")

        def close(self):
            return None

    class Flaky:
        def __init__(self):
            self.calls = 0

        def request(self, *args, **kwargs):
            self.calls += 1
            return Resp(412, b"") if self.calls < 3 else Resp(200)

    session = Flaky()
    result = net.request_retry(session, "GET", "https://api.example/test", retries=3, backoff=0.1)
    assert result.status_code == 200 and session.calls == 3 and len(sleeps) == 2

    monkeypatch.setenv("STORYVISION_DOUYIN_COOKIE", "ttwid=abc; sessionid=def")
    assert net.load_cookie_header("douyin") == "ttwid=abc; sessionid=def"
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text(
        "# Netscape HTTP Cookie File\n"
        ".bilibili.com\tTRUE\t/\tFALSE\t0\tSESSDATA\tbili-secret\n"
        ".example.com\tTRUE\t/\tFALSE\t0\tfoo\tbar\n",
        "utf-8",
    )
    monkeypatch.delenv("STORYVISION_DOUYIN_COOKIE", raising=False)
    monkeypatch.setenv("STORYVISION_YTDLP_COOKIES", str(cookie_file))
    assert "SESSDATA=bili-secret" in net.load_cookie_header("bilibili")
    assert "foo=bar" not in net.load_cookie_header("bilibili")

    class DownloadResp:
        status_code = 200
        headers = {"content-type": "video/mp4", "content-length": "2048"}

        def iter_content(self, size):
            yield b"\x00\x00\x00\x20ftypisom"
            yield b"x" * 2048

        def close(self):
            return None

    class DownloadSession:
        def get(self, url, **kwargs):
            return DownloadResp()

    monkeypatch.setattr(net, "crawler_session", lambda **kwargs: DownloadSession())
    out = net.download_media(
        ["https://cdn.example/a.mp4", "https://cdn.example/b.mp4"], tmp_path,
        prefix="ref", headers={"Referer": "https://www.douyin.com/"}, mobile=True,
    )
    assert out.name == "ref.mp4" and out.stat().st_size > 2048


def test_douyin_h5_card_parser_stream_fallback_and_search_retry(monkeypatch):
    aweme = {
        "aweme_id": "7256712431001537846", "aweme_type": 0, "media_type": 4,
        "desc": "一起去满洲里看大象吗\n#大象席地而坐",
        "author": {"nickname": "Believer.67"},
        "statistics": {"digg_count": 321},
        "video": {
            "duration": 59334,
            "play_addr": {"uri": "v0300fg10000testuri",
                          "url_list": ["https://v26.example/playwm/tos/a.mp4",
                                       "https://v3.example/playwm/tos/b.mp4"]},
            "cover": {"url_list": ["https://p.example/cover.webp"]},
        },
    }
    card = douyin.aweme_to_card(aweme)
    assert card and card["duration"] == 59.3 and card["title"] == "一起去满洲里看大象吗"
    assert card["uploader"] == "Believer.67" and card["cover"].endswith("cover.webp")
    assert card["stream_url"] == "https://v26.example/play/tos/a.mp4"
    assert any("aweme.snssdk.com/aweme/v1/play/" in u for u in card["stream_urls"])
    assert all("/playwm/" not in u for u in card["stream_urls"])
    # Image notes, zero-duration cards and videos over the caller's cap are not references.
    assert douyin.aweme_to_card({**aweme, "aweme_type": 68, "video": {"duration": 0}}) is None
    long_video = {**aweme, "video": {**aweme["video"], "duration": 900_000}}
    assert douyin.aweme_to_card(long_video, max_duration=600) is None

    monkeypatch.setattr(douyin, "_register_session", lambda: object())
    monkeypatch.setattr(
        douyin, "_prepare_h5_search",
        lambda session, keyword: ("7721440000000000001", "sid-1"),
    )
    monkeypatch.setattr(douyin.time, "sleep", lambda seconds: None)
    calls: list[tuple[str, bool]] = []

    def fake_item(session, keyword, identity, count, **kwargs):
        calls.append((keyword, bool(identity.get("user_agent"))))
        if len(calls) == 1:
            return {"business_data": [], "business_config": {
                "search_nil_info": {"search_nil_type": "verify_check"}}}, True
        raw = json.dumps(
            {"type": 1, "aweme_info": {**aweme, "prevent_download": True}},
            ensure_ascii=False,
        )
        return {"business_data": [{"data": {"raw_data": raw}}], "business_config": {}}, True

    monkeypatch.setattr(douyin, "_raw_item_search", fake_item)
    cards, provider = douyin.search_videos("大象席地而坐", limit=5)
    assert len(calls) == 2 and len(cards) == 1
    # The author's "保存本地"/download switch does not hide the play stream.
    assert cards[0]["id"] == "7256712431001537846" and cards[0]["prevent_download"] is True
    assert provider["status"] == "ok" and provider["transport"] == "h5-item-ssr-a_bogus"
    assert provider["signed"] is True
    assert "max_duration" not in provider


def test_douyin_share_page_resolution(monkeypatch):
    aweme = {
        "aweme_id": "7256712431001537846", "aweme_type": 0, "media_type": 4,
        "desc": "一起去满洲里看大象吗", "author": {"nickname": "Believer.67"},
        "video": {"duration": 59334, "play_addr": {"uri": "v0shareuri", "url_list": [
            "https://aweme.snssdk.com/aweme/v1/playwm/?video_id=v0shareuri&ratio=720p&line=0"]}},
    }
    router = {"loaderData": {"page": {"videoInfoRes": {"item_list": [aweme]}}}}
    html = ("<html><body><script>window._ROUTER_DATA = "
            + json.dumps(router, ensure_ascii=False)
            + ";</script></body></html>")

    class FakeResp:
        url = "https://www.iesdouyin.com/share/video/7256712431001537846/"
        text = html

    monkeypatch.setattr(douyin, "crawler_session", lambda **kwargs: object())
    monkeypatch.setattr(douyin, "request_retry", lambda *a, **k: FakeResp())
    card = douyin.resolve_url("https://v.douyin.com/abcdef/")
    assert card["id"] == "7256712431001537846"
    assert any("aweme.snssdk.com/aweme/v1/play/" in u for u in card["stream_urls"])


def test_bilibili_wbi_sign_and_search_fallback(monkeypatch):
    mixin = "0123456789abcdef0123456789abcdef"
    query = bilibili.wbi_sign({"keyword": "大象席地而坐", "page": "1", "bad": "a!'()*b"}, mixin)
    parsed = dict(urllib.parse.parse_qsl(query))
    assert parsed["keyword"] == "大象席地而坐" and parsed["bad"] == "ab"
    assert parsed["w_rid"] and parsed["wts"]
    # Recompute the expected MD5 from the emitted query (minus w_rid).
    base = urllib.parse.urlencode(sorted((k, v) for k, v in parsed.items() if k != "w_rid"),
                                  quote_via=urllib.parse.quote)
    assert parsed["w_rid"] == hashlib.md5((base + mixin).encode()).hexdigest()

    bilibili.reset_client()
    calls: list[tuple[str, bool]] = []

    def fake_api(path, params, *, wbi=False, **kwargs):
        calls.append((path, wbi))
        if wbi:
            raise CrawlerError("HTTP 412 风控", status_code=502)
        return {"result": [{"bvid": "BV1legacy0001", "title": "legacy"}]}

    monkeypatch.setattr(bilibili, "_api_request", fake_api)
    rows = bilibili.search_videos("大象席地而坐-唯一", page_size=5)
    assert [call[0] for call in calls] == [
        "/x/web-interface/wbi/search/type", "/x/web-interface/search/type"]
    assert rows and rows[0]["bvid"] == "BV1legacy0001"


def test_movie_probe_douyin_url_uses_public_resolver(monkeypatch):
    card = {
        "id": "7256712431001537846", "title": "一起去满洲里看大象吗", "uploader": "Believer.67",
        "cover": "https://p.example/c.webp", "duration": 59.3, "description": "大象席地而坐",
        "url": "https://www.douyin.com/video/7256712431001537846",
        "stream_url": "https://v26.example/play.mp4", "stream_urls": ["https://v26.example/play.mp4"],
    }
    monkeypatch.setattr(douyin, "resolve_url", lambda url: card)
    rows = movies._probe_url("https://v.douyin.com/abcdef/")
    assert len(rows) == 1 and rows[0]["source"] == "douyin"
    assert rows[0]["stream_url"] == "https://v26.example/play.mp4"
    assert rows[0]["stream_urls"] == ["https://v26.example/play.mp4"]


def test_reference_from_url_route_and_worker(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    monkeypatch.setenv("STORYVISION_DISABLE_CRAWLER_MONITOR", "1")
    api = importlib.import_module("storyvision.api.app")
    studio = importlib.import_module("storyvision.api.studio")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    submitted = []
    monkeypatch.setattr(api._workers, "submit", lambda *args: submitted.append(args))
    client = TestClient(api.app)
    res = client.post("/api/references/from-url", json={
        "url": "https://www.bilibili.com/video/BV1test00001", "source": "bilibili",
        "title": "雨夜参考", "duration": 28, "vision": False})
    assert res.status_code == 202 and submitted
    rid = res.json()["reference_id"]
    path = tmp_path / "_references" / rid
    assert (path / "state.json").is_file()
    state = json.loads((path / "state.json").read_text("utf-8"))
    assert state["status"] == "queued"

    # The route also accepts a whole app share copy and stores only its link.
    share = client.post("/api/references/from-url", json={
        "url": "7.43 复制打开抖音 https://v.douyin.com/e9Ng10DA5xI/ :9pm",
        "source": "douyin", "title": "陆判", "duration": 821.8, "vision": False})
    assert share.status_code == 202
    share_path = tmp_path / "_references" / share.json()["reference_id"]
    share_state = json.loads((share_path / "state.json").read_text("utf-8"))
    assert share_state["url"] == "https://v.douyin.com/e9Ng10DA5xI/"

    # Run the worker directly with a fake yt-dlp download and fake analyzer.
    from storyvision.adapters.crawlers import movies as movie_mod
    from storyvision.core.director import reference as reference_mod

    def fake_download(url, dest_dir, *, fmt, headers, hook, prefix):
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = dest_dir / "source.mp4"
        out.write_bytes(b"fake")
        if hook:
            hook(50, 1, 2, 0)
        return out

    monkeypatch.setattr(movie_mod, "_ytdlp_download", fake_download)
    monkeypatch.setattr(reference_mod, "analyze_reference", lambda source, frames, use_vision=False: {
        "mode": "measured", "duration": 28.0, "width": 720, "height": 1280, "frames": [],
        "palette": {"shadows": "#000000", "midtones": "#777777", "highlights": "#ffffff"},
        "luma_10_50_90": [0.1, 0.4, 0.8], "chroma": 0.2, "estimated_cuts": 1,
        "median_shot_seconds": 2.0, "visual": None, "vision_warning": "",
    })
    body = studio.ReferenceURLInput(url="https://www.bilibili.com/video/BV1test00001",
                                    source="bilibili", title="雨夜参考", duration=28, vision=False)
    studio._analyze_ref_url(path, body)
    done = json.loads((path / "state.json").read_text("utf-8"))
    assert done["status"] == "done"
    analysis = json.loads((path / "analysis.json").read_text("utf-8"))
    assert analysis["source_video"]["provider"] == "bilibili"
    assert (path / "source.video").is_file()
    assert not (path / "_download").exists()


def test_reference_direct_douyin_stream_uses_curl_download(monkeypatch, tmp_path):
    from storyvision.api import studio
    from storyvision.adapters.crawlers import movies as movie_mod
    from storyvision.core.director import reference as reference_mod

    path = tmp_path / "v_direct"
    path.mkdir()
    captured = {}

    def fake_download_media(urls, dest_dir, *, prefix="source", headers=None, mobile=False, hook=None):
        captured.update(urls=list(urls), headers=headers or {}, mobile=mobile)
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = dest_dir / f"{prefix}.mp4"
        out.write_bytes(b"fake-direct-video")
        if hook:
            hook(100, len(b"fake-direct-video"), len(b"fake-direct-video"), 0)
        return out

    monkeypatch.setattr(net, "download_media", fake_download_media)
    monkeypatch.setattr(movie_mod, "_ytdlp_download",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应调用 yt-dlp")))
    monkeypatch.setattr(reference_mod, "analyze_reference", lambda source, frames, use_vision=False: {
        "mode": "measured", "duration": 59.3, "frames": [], "palette": {}, "visual": None,
    })
    body = studio.ReferenceURLInput(
        url="https://www.douyin.com/video/7256712431001537846", source="douyin",
        title="一起去满洲里看大象吗", duration=59.3, vision=False,
        stream_url="https://v26.example/play.mp4",
        stream_urls=["https://v26.example/play.mp4", "https://aweme.snssdk.com/aweme/v1/play/?video_id=v0"],
    )
    studio._analyze_ref_url(path, body)
    state = json.loads((path / "state.json").read_text("utf-8"))
    assert state["status"] == "done"
    assert captured["mobile"] is True
    assert captured["urls"][0] == "https://v26.example/play.mp4"
    assert captured["headers"]["Referer"] == "https://www.douyin.com/"
    analysis = json.loads((path / "analysis.json").read_text("utf-8"))
    assert analysis["source_video"]["transport"] == "抖音直链"


def test_platform_import_douyin_uses_direct_stream(monkeypatch, tmp_path):
    from storyvision.core.pipeline import shot_splitter
    from storyvision.adapters.crawlers import movies as movie_mod

    calls = {}

    monkeypatch.setattr(douyin, "resolve_url", lambda url: {
        "id": "7256712431001537846", "title": "一起去满洲里看大象吗",
        "url": "https://www.douyin.com/video/7256712431001537846",
        "stream_urls": ["https://aweme.snssdk.com/aweme/v1/play/?video_id=v0"],
    })

    def fake_download(urls, dest_dir, **kwargs):
        calls["urls"] = list(urls)
        calls["mobile"] = kwargs.get("mobile")
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = dest_dir / "platform.mp4"
        out.write_bytes(b"fake-video")
        return out

    monkeypatch.setattr(net, "download_media", fake_download)
    monkeypatch.setattr(shot_splitter, "split_video_into_shots",
                        lambda video, bin_dir, **kwargs: {"ok": True, "video": str(video)})
    monkeypatch.setattr(movie_mod, "_ytdlp_download",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应调用 yt-dlp")))
    result = shot_splitter.import_platform_video_and_split(
        "https://www.douyin.com/video/7256712431001537846",
        tmp_path / "bin", source="douyin", title="一起去满洲里看大象吗",
    )
    assert result["ok"] is True
    assert calls["mobile"] is True
    assert calls["urls"] == ["https://aweme.snssdk.com/aweme/v1/play/?video_id=v0"]
