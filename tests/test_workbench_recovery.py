"""Offline regression tests. GPU/browser acceptance is recorded separately."""
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from PIL import Image

from storyvision.api import workbench_runtime as runtime
from storyvision.adapters.resilience import CacheManager, ProviderRegistry, ProviderRouter, RegisteredProvider
from storyvision.prompts.engine import PromptEngine


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "project_dir", lambda pid: tmp_path / pid)
    engine = PromptEngine(tmp_path / "prompts.db")
    monkeypatch.setattr(runtime, "get_prompt_engine", lambda: engine)
    return tmp_path, engine


def project(isolated, workbench="novel", count=1):
    root, engine = isolated
    pid = "project_" + uuid4().hex
    runtime.init_project(pid, runtime.ProjectBody(workbench=workbench))
    engine.build_project_plan(project_id=pid, user_intent="授权素材业务测试", shots_input=[
        {"shot_id": f"S{i:02}", "duration_s": 3} for i in range(1, count+1)])
    return pid


@pytest.mark.parametrize("pid", ["../private", "/tmp/x", "x/y", "", "a"*81, ".hidden"])
def test_project_path_rejects_escape(pid):
    with pytest.raises(HTTPException):
        runtime.project_dir(pid)


def test_empty_export_cannot_create_placeholder(isolated):
    pid = project(isolated)
    with pytest.raises(HTTPException) as error:
        runtime.enqueue_export(pid, runtime.ExportBody())
    assert error.value.status_code == 409
    assert not list(runtime.project_dir(pid).glob("*.mp4"))


def test_project_workbench_cannot_be_overwritten(isolated):
    pid = project(isolated)
    with pytest.raises(HTTPException) as error:
        runtime.init_project(pid, runtime.ProjectBody(workbench="production"))
    assert error.value.status_code == 409


def add_take(pid, sid, ident, provider="tela_http"):
    path = runtime.project_dir(pid) / (ident + ".mp4")
    path.write_bytes(b"offline unit fixture, never served as real model output")
    item = {"take_id": ident, "shot_id": sid, "kind": "video", "provider": provider,
            "file": path.name, "quality": {"decode": "PASS", "sha256": runtime.digest(path)}}
    runtime.save(path.parent / "takes.json", [*runtime.takes(pid), item])
    return item, path


def test_export_uses_explicit_order_and_one_version(isolated, monkeypatch):
    pid = project(isolated, count=2)
    add_take(pid, "S01", "old")
    add_take(pid, "S01", "current")
    add_take(pid, "S02", "second")
    monkeypatch.setattr(runtime, "new_job", lambda *args: args)
    body = runtime.ExportBody(clips=[runtime.ClipEdit(shot_id="S02", take_id="second", in_s=.2, out_s=2),
                                    runtime.ClipEdit(shot_id="S01", take_id="current", out_s=2.5)])
    submitted = runtime.enqueue_export(pid, body)
    assert [t[1]["take_id"] for t in submitted[-1]] == ["second", "current"]
    assert runtime.read_edit(pid)["clips"][0]["in_s"] == .2


@pytest.mark.parametrize("mode", ["duplicate", "missing", "wrong_shot", "untrusted", "tampered"])
def test_export_rejects_invalid_selection(isolated, mode):
    pid = project(isolated, count=2)
    _, path = add_take(pid, "S01", "one", "unknown" if mode == "untrusted" else "tela_http")
    add_take(pid, "S02", "two")
    clips = [runtime.ClipEdit(shot_id="S01", take_id="one"), runtime.ClipEdit(shot_id="S02", take_id="two")]
    if mode == "duplicate": clips[1] = clips[0]
    if mode == "missing": clips.pop()
    if mode == "wrong_shot": clips[0].take_id = "two"
    if mode == "tampered": path.write_bytes(b"changed")
    with pytest.raises(HTTPException) as error:
        runtime.enqueue_export(pid, runtime.ExportBody(clips=clips))
    assert error.value.status_code == 409


def test_adopted_source_only_exportable_in_edit_workbench(isolated, monkeypatch):
    monkeypatch.setattr(runtime, "new_job", lambda *args: "dispatched")
    for wb in ["novel", "production", "materials"]:
        pid = project(isolated, wb)
        add_take(pid, "S01", "source", "authorized_source")
        body = runtime.ExportBody(clips=[runtime.ClipEdit(shot_id="S01", take_id="source")])
        if wb == "materials": assert runtime.enqueue_export(pid, body) == "dispatched"
        else:
            with pytest.raises(HTTPException): runtime.enqueue_export(pid, body)


def test_formal_timeline_persists_audio_and_portrait(isolated):
    pid = project(isolated)
    body = runtime.ExportBody(aspect="9:16", music_id="track", music_in_s=2, music_start_s=1,
                              original_gain=0, transition="fade_black", subtitles="1\n00:00:00,000 --> 00:00:01,000\n字幕\n")
    runtime.save_edit(pid, body)
    assert runtime.read_edit(pid) == body.model_dump()


def test_source_segment_selection_is_ordered_and_trimmed(isolated):
    pid = project(isolated, "materials", count=1)
    # The extraction subsystem is separately tested with real media. Mock only
    # its test fixture's decoding boundary, not the edit ordering contract.
    from storyvision.api import workbench_runtime as module
    root=runtime.project_dir(pid)
    source=root/"source.mp4";source.write_bytes(b"unit-boundary fixture")
    item={"id":"video1","name":"accepted source","file":source.name,"kind":"video","bindings":[{"purpose":"source","target":"project"}],"url":"/local"}
    runtime.save(root/"assets.json",[item])
    monkeypatcher=pytest.MonkeyPatch()
    monkeypatcher.setattr(module,"validate_video",lambda path:{"decode":"PASS","duration_s":9.0,"width":864,"height":480,"sha256":module.digest(path),"has_audio":True})
    try:
        result=module.edit_sources(pid,module.EditSourcesBody(asset_ids=["video1"],segments=[module.SourceSegment(asset_id="video1",start_s=2,end_s=5)]))
        assert result["state"]["shots"][0]["duration_s"]==3
        assert module.read_edit(pid)["clips"][0]["in_s"]==2
        assert module.read_edit(pid)["clips"][0]["out_s"]==5
    finally:monkeypatcher.undo()


def test_image_asset_keeps_multiple_bindings_and_attribution(isolated):
    pid = project(isolated)
    path = runtime.project_dir(pid) / "reference.png"
    Image.new("RGB", (64, 96)).save(path)
    item = runtime.record_asset(pid, path, "portrait", "image", "licensed", "CC0", {"creator": "A"})
    for target in ["C1", "C2"]:
        runtime.bind(pid, item["id"], runtime.BindBody(purpose="character", target=target))
    result = runtime.assets(pid)[0]
    assert len(result["bindings"]) == 2
    assert result["attribution"]["creator"] == "A"
    assert result["specs"] == {"width": 64, "height": 96}
    assert runtime.references_for(pid, "C1") == [path]
    runtime.unbind(pid, item["id"])
    assert runtime.references_for(pid, "C1") == []


def test_unregistered_historical_video_not_served(isolated):
    pid = project(isolated)
    (runtime.project_dir(pid) / "old_fake.mp4").write_bytes(b"old audit evidence")
    with pytest.raises(HTTPException) as error:
        runtime.media(pid, "old_fake.mp4")
    assert error.value.status_code == 409


def test_take_selection_is_project_scoped(isolated):
    first, second = project(isolated), project(isolated)
    add_take(first, "S01", "one")
    with pytest.raises(HTTPException):
        runtime.select_take(second, runtime.SelectBody(take_id="one"))


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://127.0.0.1/x", "http://[::1]/x", "http://user:secret@example.com/"])
def test_public_downloader_rejects_internal_or_credentialed_url(url):
    with pytest.raises(ValueError): runtime.public_url(url)


def test_source_restrictions_and_empty_failover(tmp_path):
    registry = ProviderRegistry()
    called = []
    for name, response in [("empty", []), ("invalid", [{"url": "x", "download_available": False}]),
                           ("valid", [{"url": "https://example.org/a", "license": "CC0"}]), ("unselected", [])]:
        def handler(q, limit, px, name=name, response=response):
            called.append(name)
            return response
        registry.register(RegisteredProvider(name=name, kind="image", handler=handler, priority=len(called)))
    # Preserve a deterministic ordering independent of names.
    registry._providers["image"].sort(key=lambda p: ["empty", "invalid", "valid", "unselected"].index(p.name))
    router = ProviderRouter(registry, cache=CacheManager(tmp_path))
    result = router.search("image", "river", allowed_providers=["empty", "invalid", "valid"])
    assert called == ["empty", "invalid", "valid"]
    assert result["ok"] and result["degraded"]
    assert any(a.get("status") == "rejected_candidates" for a in result["attempts"])
    called.clear()
    assert router.search("image", "river", allowed_providers=[])["ok"] is False
    assert called == []


def test_translation_stays_in_selected_source(tmp_path, monkeypatch):
    import storyvision.adapters.resilience as search
    called = []
    def provider(q, lim, proxy):
        called.append(q)
        return [] if q == "河流 晨雾" else [{"url": "https://example.org/river.jpg"}]
    registry = ProviderRegistry()
    registry.register(RegisteredProvider(name="openverse_images", kind="image", handler=provider))
    monkeypatch.setattr(search, "translate_media_query", lambda q: "river morning mist")
    result = ProviderRouter(registry, cache=CacheManager(tmp_path)).search("image", "河流 晨雾", allowed_providers=["openverse_images"])
    assert called == ["河流 晨雾", "river morning mist"]
    assert result["items"] and result["attempts"][1]["query_origin"] == "translated"


@pytest.mark.parametrize("sources,query", [([], "river"), (["bilibili"], "https://v.douyin.com/a/"),
                                         (["douyin"], "https://www.bilibili.com/video/BV1/"),
                                         (["bilibili"], "https://evilbilibili.com/a")])
def test_reference_source_choice_is_enforced(sources, query):
    from storyvision.adapters.crawlers.visual_refs import search_visual_refs
    from storyvision.adapters.crawlers.base import CrawlerError
    with pytest.raises(CrawlerError): search_visual_refs(query, sources=sources)


def test_music_share_link_cannot_escape_selected_platform():
    from storyvision.adapters.crawlers.music import search_music
    from storyvision.adapters.crawlers.base import CrawlerError
    with pytest.raises(CrawlerError): search_music("https://music.163.com/song?id=1", sources=["qq"])


def test_incomplete_vision_response_is_not_fabricated(monkeypatch, tmp_path):
    from storyvision.core.director import reference
    from storyvision.core.models import llm
    monkeypatch.setattr(reference, "vlm_settings", lambda: {"base_url": "http://localhost", "model": "unit", "api_key": ""})
    monkeypatch.setattr(llm, "_chat", lambda *a, **k: '{}')
    with pytest.raises(ValueError): reference._read_visual(tmp_path, [])


def test_production_routes_contain_no_test_pattern_generator():
    source = Path(runtime.__file__).with_name("v114.py").read_text()
    assert "testsrc" not in source
    assert "testsrc" not in Path(runtime.__file__).read_text()
