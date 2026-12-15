from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from storyvision.adapters.assets.search import commons_search, local_assets
from storyvision.adapters.publisher.package import export_material
from storyvision.adapters.toonflow import import_storyboard
from storyvision.core.acceptance.technical import check_black_frames
from storyvision.core.cost import CostManager
from storyvision.core.pipeline.material_edit import Beat, EditBrief, edit_material
from storyvision.core.shot_manager.shot import ShotCard
from storyvision.core.shot_manager.store import Store


def test_shot_namespace_and_accept(tmp_path):
    store = Store(tmp_path / "production.db")
    a, b = store.create_chapter("A"), store.create_chapter("B")
    first = ShotCard(shot_id="S01", plot_basis="A", framing="远景", action="风吹")
    second = first.model_copy(update={"plot_basis": "B"})
    x, y = store.upsert_shot(a, first), store.upsert_shot(b, second)
    assert x != y
    aid = store.add_candidate(x, "/a", accepted=True)
    bid = store.add_candidate(y, "/b", accepted=True)
    with pytest.raises(ValueError, match="候选"):
        store.accept_candidate(x, bid)
    assert store.candidates_of(x)[0]["id"] == aid
    assert store.candidates_of(x)[0]["accepted"] == 1
    assert store.list_shots(a)[0][0].plot_basis == "A"
    assert store.list_shots(b)[0][0].plot_basis == "B"


def test_ledger_resume_keeps_budget_and_gpu(tmp_path):
    ledger = tmp_path / "cost.json"
    old = CostManager({"budget_cny": 1}, ledger=ledger)
    old.record(stage="story", service="test", units=1, unit="request", price=.8)
    old.local_gpu("render", "tela", seconds=2)
    old.write()
    current = CostManager({"budget_cny": 1}, ledger=ledger)
    current.restore()
    assert current.would_exceed(.21)
    assert current.local_gpu_seconds == 2


def test_toonflow_rejects_fabricated_quote():
    source = "玻璃窗在摇。风越刮越大。屋里只留着台灯。"
    data = {"shots": [
        {"id": "S1", "shot_size": "wide", "source_text": "玻璃窗在摇。", "image_prompt": "window"},
        {"id": "S2", "shot_size": "medium", "source_text": "风越刮越大。", "image_prompt": "wind"},
        {"id": "S3", "shot_size": "close-up", "source_text": "屋里只留着台灯。", "image_prompt": "table lamp"},
    ]}
    assert len(import_storyboard(data, source).shots) == 3
    data["shots"][1]["source_text"] = "门开了。"
    with pytest.raises(ValueError, match="无法定位"):
        import_storyboard(data, source)


def test_commons_license_filter(monkeypatch, tmp_path):
    def item(code):
        return {"title": f"File:{code}.webm", "imageinfo": [{
            "url": "https://upload.wikimedia.org/wikipedia/commons/ab/a.webm",
            "descriptionurl": "https://commons.wikimedia.org/wiki/File:a.webm",
            "mime": "video/webm", "size": 1000, "width": 400, "height": 600,
            "extmetadata": {"LicenseShortName": {"value": code}, "Artist": {"value": "<b>Author</b>"},
                            "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0/"}},
        }]}
    tmp = tmp_path / "response"
    tmp.write_text(json.dumps({"query": {"pages": [item("CC BY 4.0"), item("CC BY-NC 4.0"), item("Restricted")]}}))
    monkeypatch.setattr("storyvision.adapters.assets.search._open", lambda _: tmp.open("rb"))
    results = commons_search("waterfall")
    assert [r.license for r in results] == ["CC-BY-4.0"]
    assert results[0].author == "Author"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg")
def test_stock_local_e2e_and_export(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    for title, filter_spec in (("lake", "testsrc2=s=360x540:r=24:d=3"),
                               ("river", "smptebars=s=360x540:r=24:d=3")):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", filter_spec,
                        "-c:v", "libx264", str(library / (title + ".mp4"))], check=True)
    assert not local_assets(library)
    brief = EditBrief(title="试映", beats=[Beat(query="lake", caption="开场", seconds=2),
                                          Beat(query="river", caption="收尾", seconds=2)])
    out = tmp_path / "result"
    report = edit_material(brief, out, local=library, own=True, commons=False)
    assert report["qc"] == "PASS"
    assert report["shots"] == 2 and abs(report["duration_s"] - 4) < .1
    plan = json.loads((out / "edl.json").read_text("utf-8"))["timeline"]
    assert [x["title"] for x in plan] == ["lake", "river"]
    assert all(len(x["source_sha256"]) == 64 for x in plan)
    assert (out / "subtitle.srt").read_text("utf-8").count("-->") == 2
    with ZipFile(export_material(out, tmp_path / "delivery.zip")) as bundle:
        assert bundle.testzip() is None
        assert "credits.txt" in bundle.namelist()
    (out / "credits.txt").write_text("tampered")
    with pytest.raises(ValueError, match="更改"):
        export_material(out, tmp_path / "delivery.zip")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg")
def test_black_frames_detected(tmp_path):
    path = tmp_path / "black.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                    "-i", "color=black:s=160x240:d=1", str(path)], check=True)
    assert check_black_frames(path)[0].kind == "black_frame"


def test_adaptive_ducking_meets_target_for_quiet_voice(tmp_path):
    import numpy as np
    from storyvision.core.audio import AudioDirector, ShotTiming
    from storyvision.core.audio.synth import write_wav, SR

    d = AudioDirector(tmp_path)
    plan = d.plan([ShotTiming(shot_id="S01", start=0, dur=4, emotion="平静", audio_text="海浪")])
    speech = np.sin(np.arange(SR * 4) * (220*2*np.pi/SR)) * .018
    voice = tmp_path / "voice.wav"
    write_wav(voice, np.stack([speech, speech], axis=1))
    report = d.render(plan, voice, tmp_path / "mixed.wav")
    assert report["speech_detected"]
    assert report["voice_to_bed_active_db"] >= 8
    assert report["clipping_samples"] == 0
