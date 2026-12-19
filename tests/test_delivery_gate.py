from __future__ import annotations

import importlib
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from storyvision.core.acceptance.delivery_gate import check_pictures, speech_status
from storyvision.core.pipeline import production
from storyvision.core.taskstore import TaskStore
from tests.test_studio import BIBLE, STORY

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="需要 FFmpeg/ffprobe",
)


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *map(str, args)], check=True)


@pytest.fixture()
def media(tmp_path):
    clip = tmp_path / "moving.mp4"
    still = tmp_path / "frame.png"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=192x320:r=24:d=3", "-c:v", "libx264", clip)
    _ffmpeg("-i", clip, "-frames:v", 1, "-threads", 1, still)
    return clip, still


def test_gate_lists_all_defective_clips(tmp_path, media):
    good, _ = media
    damaged = tmp_path / "damaged.mp4"
    damaged.write_bytes(b"not a movie")
    audio_only = tmp_path / "audio-only.mp4"
    _ffmpeg("-f", "lavfi", "-i", "sine=d=1", "-c:a", "aac", audio_only)
    single = tmp_path / "single.mp4"
    _ffmpeg("-i", good, "-frames:v", 1, "-an", "-c:v", "libx264", single)
    found = check_pictures(
        ["ok", "missing", "audio", "broken", "single"],
        {"ok": good, "audio": audio_only, "broken": damaged, "single": single},
        {"ok": {"mode": "tela"}}, require_video_origin=True,
    )
    assert [(f.shot_id, f.code) for f in found] == [
        ("missing", "clip_missing"), ("audio", "clip_not_video"),
        ("broken", "clip_unreadable"), ("single", "clip_not_video"),
    ]


def test_speech_requires_an_audio_stream(tmp_path, media):
    silent_video, _ = media
    speech = tmp_path / "speech.wav"
    _ffmpeg("-f", "lavfi", "-i", "sine=d=1", speech)
    assert speech_status(silent_video) == "unavailable"
    assert speech_status(speech) == "ready"
    assert speech_status(None) == "unavailable"


def test_gate_distinguishes_motion_policy_from_readability(media):
    source, _ = media
    clips = {"A": source, "B": source}
    origins = {"A": {"mode": "ken_burns"}, "B": {"mode": "cached_unverified"}}
    reviewed = check_pictures(list(clips), clips, origins, require_video_origin=True)
    assert [(f.code, f.severity) for f in reviewed] == [
        ("still_fallback", "block"), ("unverified_origin", "warn")]
    preview = check_pictures(list(clips), clips, origins, require_video_origin=False)
    assert [(f.code, f.severity) for f in preview] == [("still_fallback", "warn")]


@pytest.fixture()
def job(tmp_path, monkeypatch, media):
    clip, still = media
    wd = tmp_path / "job"
    (wd / "input").mkdir(parents=True)
    bible_path = wd / "input/approved.json"
    bible_path.write_text(BIBLE.model_dump_json(), "utf-8")
    calls = {"video": [], "speech": []}

    class Images:
        def __init__(self, **kwargs):
            pass

        def generate(self, request, folder):
            out = folder / f"{request.label}.png"
            shutil.copyfile(still, out)
            return SimpleNamespace(path=out, error=None, elapsed_s=0., peak_vram_mb=0)

    class Clips:
        name = "tela"

        def __init__(self, **kwargs):
            pass

        def health(self):
            return True

        def render(self, request):
            sid = request.shot.shot_id
            calls["video"].append(sid)
            out = wd / "tmp" / f"rendered-{sid}.mp4"
            shutil.copyfile(clip, out)
            return SimpleNamespace(output=out, error=None, meta={}, elapsed_s=0., peak_vram_mb=0)

    class MissingVoice:
        def synthesize(self, text, out, **kwargs):
            calls["speech"].append(text)
            return {"error": "offline fixture: unavailable"}

    monkeypatch.setattr(production, "autoload_plugins", lambda: None)
    monkeypatch.setattr(production, "load_config", lambda *args: {})
    monkeypatch.setattr(production, "registry", SimpleNamespace(get=lambda kind, name: {
        "image_backend": Images, "video_backend": Clips, "tts_backend": MissingVoice,
    }[kind]))
    return wd, bible_path, calls


def _gate(workdir):
    return json.loads((workdir / "logs/delivery_gate.json").read_text("utf-8"))


def test_required_speech_failure_stops_before_new_video(job):
    wd, bible_path, calls = job
    bible = BIBLE.model_copy(deep=True)
    bible.shots[1].narration = "这句旁白不能被静默省略。"
    bible_path.write_text(bible.model_dump_json(), "utf-8")
    opts = production.ProductionOptions(workdir=wd, reviewed_plan=True, width=192, height=320,
                                       use_identity=False, stop_after="clips")
    with pytest.raises(RuntimeError, match="S02 旁白缺失"):
        production.produce(STORY, opts)
    assert calls["speech"] == [bible.shots[1].narration]
    assert calls["video"] == []
    observed = _gate(wd)
    assert observed["status"] == "blocked" and observed["phase"] == "speech"
    assert observed["findings"][0]["code"] == "speech_unavailable"
    assert not list((wd / "final").iterdir())


def test_bad_approved_cache_blocks_then_repairs_only_failed_shot(job):
    wd, _, calls = job
    opts = production.ProductionOptions(workdir=wd, reviewed_plan=True, width=192, height=320,
                                       use_identity=False, stop_after="clips")
    production.produce(STORY, opts)
    assert _gate(wd)["status"] == "ready"
    assert calls["video"] == ["S01", "S02", "S03"]
    calls["video"].clear()
    (wd / "generated_clips/S02.mp4").write_bytes(b"unreadable cache")
    opts.stop_after = ""
    with pytest.raises(RuntimeError, match="S02 视频文件无法读取"):
        production.produce(STORY, opts)
    assert calls["video"] == []
    assert not (wd / "tmp/norm").exists()
    gate = _gate(wd)
    assert gate["status"] == "blocked"
    assert [f["shot_id"] for f in gate["findings"]] == ["S02"]
    ts = TaskStore(wd / "tasks.db")
    try:
        assert {row.shot_id: row.status for row in ts.rows(opts.task_id) if row.stage == "clip"} == {
            "S01": "done", "S02": "failed", "S03": "done",
        }
    finally:
        ts.close()
    report = production.produce(STORY, opts)
    assert calls["video"] == ["S02"]
    assert _gate(wd)["status"] == "ready"
    assert report.final.is_file() and report.edit_bundle


def test_studio_reports_blocked_gate_but_hides_in_progress_snapshot(tmp_path, monkeypatch):
    pytest.importorskip("httpx")
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    api = importlib.import_module("storyvision.api.app")
    studio = importlib.import_module("storyvision.api.studio")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    wd = tmp_path / "sgate"
    studio._save(wd / "input/studio.json", {"title": "试拍"})
    (wd / "input/story.txt").write_text(STORY, "utf-8")
    studio._save(wd / "logs/delivery_gate.json", {
        "status": "blocked", "phase": "picture", "shot_count": 1,
        "findings": [{"shot_id": "S02", "code": "clip_unreadable", "detail": "视频文件无法读取",
                      "severity": "block"}],
    })
    client = TestClient(api.app)
    studio._save(wd / "studio_state.json", {"status": "clips"})
    assert client.get("/api/studio/sgate").json()["delivery_gate"]["findings"][0]["shot_id"] == "S02"
    studio._save(wd / "studio_state.json", {"status": "running", "phase": "export"})
    assert client.get("/api/studio/sgate").json()["delivery_gate"] is None
