"""V11.3 正式工作台 API、资产注册路由与分辨率追踪路由集成测试。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from storyvision.api import app as service


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(service, "ARTIFACTS", tmp_path)
    return TestClient(service.app)


def test_vq_status_returns_all_styles_and_gpu_lock(client: TestClient):
    r = client.get("/api/visual-quality/status")
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True
    assert "landscape" in d["styles"]
    assert "urban_live" in d["styles"]
    assert "anime_2d" in d["styles"]
    assert "art_film" in d["styles"]
    assert "gpu_lock_path" in d


def test_vq_assets_register_and_list_persistence(client: TestClient):
    tid = "proj_v11_3_test"
    r0 = client.get(f"/api/visual-quality/assets/{tid}")
    assert r0.status_code == 200
    assert r0.json()["count"] == 0

    r1 = client.post(
        f"/api/visual-quality/assets/{tid}",
        json={
            "asset_id": "env_peak",
            "category": "natural_environment",
            "name": "雪峰云海",
            "prompt_anchor": "granite alpine ridge above golden dawn cloud sea",
            "control_weight": 0.7,
            "scope": "project",
            "tags": ["landscape", "dawn"],
        },
    )
    assert r1.status_code == 200
    assert r1.json()["asset"]["version"] == 1

    r2 = client.get(f"/api/visual-quality/assets/{tid}")
    assert r2.status_code == 200
    assert r2.json()["count"] == 1
    assert r2.json()["assets"][0]["asset_id"] == "env_peak"


def test_vq_assets_invalid_category_returns_400(client: TestClient):
    r = client.post(
        "/api/visual-quality/assets/proj_bad",
        json={"asset_id": "x", "category": "bogus_cat", "name": "Bad"},
    )
    assert r.status_code == 400


def test_vq_resolution_trace_missing_and_present(client: TestClient, tmp_path: Path):
    tid = "proj_trace_1"
    r0 = client.get(f"/api/visual-quality/resolution-trace/{tid}")
    assert r0.status_code == 200
    assert r0.json()["available"] is False

    trace_path = tmp_path / tid / "logs" / "resolution_trace.json"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    trace_path.write_text(
        json.dumps({"requested_profile": "2160p", "stages": [{"stage": "deliverable_enhanced", "width": 3840, "height": 2160}]}),
        encoding="utf-8",
    )
    r1 = client.get(f"/api/visual-quality/resolution-trace/{tid}")
    assert r1.status_code == 200
    assert r1.json()["available"] is True
    assert r1.json()["stages"][0]["width"] == 3840


def test_vq_evaluate_full_endpoint_on_real_mp4(client: TestClient, tmp_path: Path):
    mp4 = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=0.6",
            "-colorspace", "bt709", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4),
        ],
        check=True,
        capture_output=True,
    )
    r = client.post("/api/visual-quality/evaluate-full", json={"video_path": str(mp4)})
    assert r.status_code == 200
    d = r.json()
    assert d["passed"] is True
    assert d["objective_metrics"]["decode_ok"] is True
    assert d["objective_metrics"]["black_frames"] == 0


def test_vq_evaluate_full_missing_file_returns_404(client: TestClient):
    r = client.post("/api/visual-quality/evaluate-full", json={"video_path": "/tmp/does_not_exist_v11_3.mp4"})
    assert r.status_code == 404


def test_three_workbench_pages_serve_200_with_hd_options(client: TestClient):
    r_novel = client.get("/")
    assert r_novel.status_code == 200
    assert "StoryVision V16.1" in r_novel.text

    r_mat = client.get("/materials")
    assert r_mat.status_code == 200
    assert "StoryVision V16.1" in r_mat.text

    r_prod = client.get("/production")
    assert r_prod.status_code == 200
    assert "StoryVision V16.1" in r_prod.text

    # 兼容旧版 /legacy 及 /legacy/production
    r_legacy = client.get("/legacy")
    assert r_legacy.status_code == 200
    assert r_legacy.text == r_mat.text
    archive = Path(__file__).resolve().parents[1] / "src/storyvision/api/static"
    assert all(size in (archive/"studio.html").read_text("utf-8") for size in ("1440p","2160p"))
    r_legacy_prod = client.get("/legacy/production")
    assert r_legacy_prod.status_code == 200
    assert r_legacy_prod.text == r_prod.text
    assert all(key in (archive/"production.html").read_text("utf-8") for key in ("btn-res-trace","btn-qc-full"))


def test_production_input_accepts_all_quality_tiers_and_landscape():
    from storyvision.api.production import ProductionInput

    for prof in ("480p", "720p", "1080p", "1440p", "2160p"):
        inp = ProductionInput(
            concept="高山云海日出自然风景纪录片测试创意十二字以上",
            profile=prof,  # type: ignore[arg-type]
            visual_quality_style="landscape",
            native_hd=True,
            request_id="a" * 32,
        )
        assert inp.profile == prof
        assert inp.visual_quality_style == "landscape"
        assert inp.native_hd is True
