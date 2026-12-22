from __future__ import annotations

import importlib
import json
from zipfile import ZipFile

import pytest

from storyvision.core.editors.handoff import BUNDLE_NAME, export_handoff


@pytest.mark.parametrize("frames,transitions,overlaps,total", [
    ([48], [], [], 48),
    ([48, 60], ["cut"], [0], 108),
    ([48, 60, 64], ["dissolve", "fade"], [9, 10], 153),
])
def test_relocated_bundle(tmp_path, frames, transitions, overlaps, total):
    root = tmp_path / "project"
    (root / "final").mkdir(parents=True)
    shots = []
    for index, count in enumerate(frames):
        clip = root / f"source{index}.mp4"
        clip.write_bytes(f"clip {index}".encode())  # Schema/transport test; real FFmpeg in test_studio.
        shots.append((f"镜头{index}", clip, count))
    audio, srt, ass = (root / n for n in ("mix.wav", "subtitle.srt", "subtitle.ass"))
    audio.write_bytes(b"mix")
    srt.touch()  # Silence/no dialogue is valid.
    ass.write_bytes(b"style")
    path = export_handoff(root, title="试拍", shots=shots, transitions=transitions,
                          overlaps=overlaps, fps=24, audio=audio, srt=srt, ass=ass, qc_ok=False)
    relocated = tmp_path / "relocated"
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        assert archive.read("README.txt").decode().find("技术质检：FAIL") >= 0
        archive.extractall(relocated)
    timeline = json.loads((relocated / "timeline.otio").read_text("utf-8"))
    assert timeline["metadata"]["storyvision"]["technical_qc"] == "FAIL"
    assert str(root) not in json.dumps(timeline)
    picture, mix = timeline["tracks"]["children"]
    clips = [x for x in picture["children"] if x["OTIO_SCHEMA"] == "Clip.1"]
    cuts = [x for x in picture["children"] if x["OTIO_SCHEMA"] == "Transition.1"]
    assert [c["in_offset"]["value"] + c["out_offset"]["value"] for c in cuts] == [
        n for n in overlaps if n]
    assert [c["source_range"]["start_time"]["value"] for c in clips] == [
        0, *(n // 2 for n in overlaps)]
    assert sum(c["source_range"]["duration"]["value"] for c in clips) == total
    assert mix["children"][0]["source_range"]["duration"]["value"] == total
    for item, (_, src, _) in zip(clips, shots, strict=True):
        assert (relocated / item["media_reference"]["target_url"]).read_bytes() == src.read_bytes()
    if cuts:
        assert [x["transition_type"] for x in cuts] == ["SMPTE_Dissolve", "Custom"]
    # A failed refresh cannot replace a good snapshot with a partial ZIP.
    data = path.read_bytes()
    audio.unlink()
    with pytest.raises(ValueError, match="缺少制作素材"):
        export_handoff(root, title="试拍", shots=shots, transitions=transitions,
                       overlaps=overlaps, fps=24, audio=audio, srt=srt, ass=ass, qc_ok=True)
    assert path.read_bytes() == data
    assert list(path.parent.iterdir()) == [path]


def test_download_requires_completed_current_export(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    api = importlib.import_module("storyvision.api.app")
    studio = importlib.import_module("storyvision.api.studio")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    wd = tmp_path / "stest"
    studio._save(wd / "input/studio.json", {"title": "试拍"})
    client = TestClient(api.app)
    route = "/api/studio/stest/edit-handoff"
    studio._save(wd / "studio_state.json", {"status": "clips"})
    assert client.get(route).status_code == 409
    studio._save(wd / "studio_state.json", {"status": "done"})
    assert client.get(route).status_code == 404
    path = wd / "final" / BUNDLE_NAME
    path.parent.mkdir()
    with ZipFile(path, "w") as archive:
        archive.writestr("timeline.otio", "{}")
    studio._save(wd / "logs/production_report.json", {"edit_bundle": False})
    assert client.get(route).status_code == 404
    studio._save(wd / "logs/production_report.json", {"edit_bundle": True})
    for state in ("done", "qc_failed"):
        studio._save(wd / "studio_state.json", {"status": state})
        response = client.get(route)
        assert response.status_code == 200
        assert "attachment" in response.headers["content-disposition"]
        assert response.headers["cache-control"] == "no-store"
        assert response.content == path.read_bytes()
    studio._save(wd / "studio_state.json", {"status": "running"})
    assert client.get(route).status_code == 409
