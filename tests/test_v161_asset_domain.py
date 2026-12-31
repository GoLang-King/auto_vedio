"""StoryVision V16.1 素材领域架构、契约隔离与 GPU/健康路由回归测试。"""

from __future__ import annotations

import io
import math
import struct
import subprocess
import wave
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from storyvision.v16.asset_domain import (
    AssetHubService,
    AssetType,
    analyze_novel_structure,
    parse_epub_bytes,
    split_novel_chapters,
)


def _make_wav_bytes(duration_s: float = 1.5, freq: float = 440.0) -> bytes:
    buf = io.BytesIO()
    sr = 16000
    n = int(sr * duration_s)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            v = int(12000 * math.sin(2 * math.pi * freq * i / sr))
            frames.extend(struct.pack("<h", v))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _make_epub_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>雨夜便利店物语</dc:title></metadata>'
            '<manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="c2" href="ch2.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>',
        )
        zf.writestr("OEBPS/ch1.xhtml", "<html><body><h1>第一章 雨夜取餐单</h1><p>林岚说道：「今天谁把最后一份关东煮买走了？」陈默笑了笑。</p></body></html>")
        zf.writestr("OEBPS/ch2.xhtml", "<html><body><h1>第二章 反转真相</h1><p>陈默低声说：「收据背面写着秘密地址。」</p></body></html>")
    return buf.getvalue()


def _make_test_mp4(path: Path) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=navy:s=320x180:d=2",
            "-f", "lavfi", "-i", "color=c=crimson:s=320x180:d=2",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ],
        check=True,
        timeout=30,
    )
    return path


def test_catalog_strict_asset_type_isolation(tmp_path: Path):
    hub = AssetHubService(tmp_path)
    cat = hub.catalog()
    types = {t["id"]: t for t in cat["asset_types"]}
    assert set(types.keys()) == {"video", "image", "music", "novel", "movie", "sfx", "character_portrait"}

    # 视频素材仅允许抖音、B站、YouTube、本地视频导入（严禁塞回 6 个通用图库）
    video_ids = {p["provider_id"] for p in types["video"]["providers"]}
    assert video_ids == {"douyin", "bilibili", "youtube", "local_video_import"}
    for removed in ("pexels", "pixabay", "unsplash", "openverse", "wikimedia", "internet_archive"):
        assert removed not in video_ids

    # 配乐、小说原文、电影原片、音效绝不允许出现抖音/B站/YouTube 三平台视频源
    for at in ("music", "novel", "movie", "sfx"):
        pids = {p["provider_id"] for p in types[at]["providers"]}
        assert not (pids & {"douyin", "bilibili", "youtube"}), f"{at} 不得混入视频三平台: {pids}"

    # 跨类型误传 video provider 必须被 SearchService 显式拒绝
    with pytest.raises(ValueError, match="不支持来源"):
        hub.search(AssetType.MUSIC, "piano", selected_providers=["douyin"])
    with pytest.raises(ValueError, match="不支持来源"):
        hub.search(AssetType.NOVEL, "三体", selected_providers=["bilibili"])
    with pytest.raises(ValueError, match="不支持来源"):
        hub.search(AssetType.MOVIE, "film", selected_providers=["youtube"])


def test_novel_paste_and_epub_parsing(tmp_path: Path):
    hub = AssetHubService(tmp_path)
    text = (
        "第一章 雨夜便利店\n"
        "林岚喊道：「这单外卖到底谁点的？」\n"
        "陈默说道：「你先看看取餐单背面的字。」\n\n"
        "第二章 地下通道\n"
        "林岚低声说：「原来线索一直在车站里。」"
    )
    novel = hub.import_novel_text("雨夜线索", text)
    assert novel.asset_type == AssetType.NOVEL
    chapters = novel.metadata["chapters"]
    assert len(chapters) == 2
    assert chapters[0]["title"].startswith("第一章")
    analysis = novel.metadata["analysis"]
    assert analysis["chapter_count"] == 2
    assert analysis["dialogue_count"] >= 3
    assert any(c["name"] == "林岚" for c in analysis["characters"])

    epub_title, epub_chapters = parse_epub_bytes(_make_epub_bytes())
    assert epub_title == "雨夜便利店物语"
    assert len(epub_chapters) == 2
    epub_asset = hub.import_local_file(AssetType.NOVEL, "story.epub", _make_epub_bytes())
    assert epub_asset.title == "雨夜便利店物语"
    assert len(epub_asset.metadata["chapters"]) == 2


def test_audio_import_waveform_and_ffmpeg_edit(tmp_path: Path):
    hub = AssetHubService(tmp_path)
    wav = _make_wav_bytes(duration_s=1.8)
    music = hub.import_local_file(AssetType.MUSIC, "bgm_test.wav", wav, title="夜雨钢琴", mood="calm")
    assert music.asset_type == AssetType.MUSIC
    assert music.duration_s >= 1.5
    assert len(music.metadata["waveform"]) == 64

    edited = hub.process_audio(music.asset_id, start_s=0.2, end_s=1.0, volume_db=-3.0)
    assert edited.parent_asset_id == music.asset_id
    assert edited.version == 2
    assert Path(edited.local_path).is_file()
    assert 0.5 <= edited.duration_s <= 1.2


def test_movie_import_and_shot_index(tmp_path: Path):
    hub = AssetHubService(tmp_path)
    mp4 = _make_test_mp4(tmp_path / "sample_movie.mp4")
    movie = hub.import_local_file(AssetType.MOVIE, "sample_movie.mp4", mp4.read_bytes(), title="本地原片测试")
    assert movie.asset_type == AssetType.MOVIE
    assert movie.duration_s >= 3.5

    indexed = hub.index_movie(movie.asset_id)
    si = indexed.metadata["shot_index"]
    assert si["shot_count"] >= 2
    assert all(Path(s["keyframe_path"]).is_file() for s in si["shots"])


def test_image_crop_cutout_and_portrait_versioning(tmp_path: Path):
    from PIL import Image

    hub = AssetHubService(tmp_path)
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), (40, 120, 180)).save(buf, format="PNG")
    img = hub.import_local_file(AssetType.IMAGE, "ref.png", buf.getvalue(), title="主角参考图")
    cropped = hub.process_image_or_portrait(img.asset_id, mode="crop", crop_norm=[0.1, 0.1, 0.9, 0.9])
    assert cropped.width == 160 and cropped.height == 160
    cut = hub.process_image_or_portrait(img.asset_id, mode="cutout", character_id="C_LEAD")
    assert cut.asset_type == AssetType.CHARACTER_PORTRAIT
    assert cut.character_id == "C_LEAD"
    approved = hub.process_image_or_portrait(cut.asset_id, mode="approve", approval_status="approved")
    assert approved.approval_status == "approved"
    assert approved.version == cut.version + 1


def test_api_v161_contract_and_routing(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("STORYVISION_V16_STATE", str(tmp_path / "state"))
    import storyvision.api.v16 as v16_api

    v16_api._APP = None
    v16_api._HUB = None
    from storyvision.api.app import app

    client = TestClient(app)
    r_cat = client.get("/api/v16/assets/catalog")
    assert r_cat.status_code == 200
    assert len(r_cat.json()["asset_types"]) == 7

    # 跨类型误传必须 422
    r_bad = client.post("/api/v16/assets/search", json={"asset_type": "music", "query": "piano", "selected_providers": ["douyin"]})
    assert r_bad.status_code == 422

    # 系统健康与永久模型路由声明
    r_health = client.get("/api/v16/system/health")
    assert r_health.status_code == 200
    h = r_health.json()
    assert h["permanent_model_routing"]["silent_fallback_disabled"] is True
    assert h["permanent_model_routing"]["audio_defaults"]["auto_bgm"] is False
    assert h["permanent_model_routing"]["audio_defaults"]["auto_weird_sfx"] is False
    assert h["permanent_model_routing"]["audio_defaults"]["auto_dialect_voice"] is False

    # SPA 入口 A/C 路由必须返回 HTML 200
    for route in ("/", "/studio", "/studio/create", "/studio/media", "/studio/sequel", "/novel", "/materials", "/production"):
        res = client.get(route)
        assert res.status_code == 200, route
