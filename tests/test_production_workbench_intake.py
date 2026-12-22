import json
from pathlib import Path
import shutil
import subprocess

from fastapi.testclient import TestClient
import pytest

from storyvision.api import app as service, production
from storyvision.core.taskstore import TaskStore


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires real media")
def test_media_ownership_and_separate_project_history(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(service, "ARTIFACTS", tmp_path / "state")
    monkeypatch.setattr(production, "_schedule", lambda wd: None)
    image = tmp_path / "known.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=128x128:d=1",
                    "-frames:v", "1", "-threads", "1", str(image)], check=True)
    client = TestClient(service.app)
    draft = client.post("/api/production/drafts").json()["draft_id"]
    url = f"/api/production/drafts/{draft}/media?name=known.png&role=source_image"
    asset = client.post(url, content=image.read_bytes(), headers={"Content-Type":"application/octet-stream"})
    assert asset.status_code == 201
    aid = asset.json()["id"]
    body = {"request_id": "5" * 32, "input_kind": "media", "draft_id": draft, "asset_cap": 18}
    made = client.post("/api/production", json=body)
    assert made.status_code == 202
    tid = made.json()["task_id"]
    assert client.post("/api/production", json=body).json()["task_id"] == tid
    assert client.get(f"/api/production/{tid}/library/{aid}").content == image.read_bytes()
    assert client.get("/api/studio").json() == []
    assert client.get("/api/production").json()[0]["task_id"] == tid
    other = client.post("/api/production", json={"request_id": "7" * 32, "concept": "The boats turn across the blue water"})
    assert other.status_code == 202
    assert client.get(f"/api/production/{other.json()['task_id']}/library/{aid}").status_code == 404
    assert client.post("/api/production", json={**body, "request_id": "6" * 32}).status_code == 409
    assert client.post(url, content=image.read_bytes(), headers={"Content-Type":"application/octet-stream"}).status_code == 409


def test_local_database_reopens_with_more_than_100_serial_asset_states(tmp_path: Path):
    path = tmp_path / "tasks.db"
    store = TaskStore(path)
    for id in range(128):
        sid = f"S{id:03}"
        store.start("p123", "keyframe", sid)
        if id < 56:
            store.done("p123", "keyframe", sid, output=f"keyframes/{sid}.png")
    store.close()
    again = TaskStore(path)
    rows = again.rows("p123")
    assert len(rows) == 128
    assert sum(r.status == "done" for r in rows) == 56
    assert sum(r.status == "running" for r in rows) == 72
    again.close()


def test_workbench_quality_options_persist_and_participate_in_idempotency(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "ARTIFACTS", tmp_path / "state")
    monkeypatch.setattr(production, "_schedule", lambda wd: None)
    client = TestClient(service.app)
    body = {"request_id": "8" * 32, "concept": "Two ferries turn slowly around the harbor",
            "profile": "720p", "keyframe_backend": "comfyui"}
    response = client.post("/api/production", json=body)
    assert response.status_code == 202
    studio_cfg = json.loads((service._workdir(response.json()["task_id"]) / "input/studio.json").read_text())
    assert (studio_cfg["profile"], studio_cfg["keyframe_backend"]) == ("720p", "comfyui")
    assert client.post("/api/production", json={**body, "profile": "480p"}).status_code == 409
