"""StoryVision V15.1 回归与产品体验专项测试。"""

from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from storyvision.api.app import app
from storyvision.core.director.local_storyboard import _probe_is_supported_video
from storyvision.core.director.opencode_director import get_director_model_state, set_director_model_profile
from storyvision.v15.social_drafts import create_social_draft, probe_aitoearn_status
from storyvision.v15.sound_events import EMOTION_PROSODY, comedy_sfx

client = TestClient(app)


def test_director_model_switcher_never_leaks_key():
    state = get_director_model_state()
    assert "active_profile" in state
    assert "opencode_key_configured" in state
    # 确保接口与返回值中绝不泄露任何密钥
    resp = client.get("/api/v15/director/model")
    assert resp.status_code == 200
    body_text = resp.text
    assert "oc_sk_" not in body_text
    # 切换至本地 Qwen 再切回 OpenCode
    r1 = client.put("/api/v15/director/model", json={"profile_id": "local_qwen"})
    assert r1.status_code == 200
    assert r1.json()["active_profile"] == "local_qwen"
    r2 = client.put("/api/v15/director/model", json={"profile_id": "opencode_deepseek_v41_flash"})
    assert r2.status_code == 200
    assert r2.json()["active_profile"] == "opencode_deepseek_v41_flash"


def test_media_proxy_blocks_unlisted_domains():
    r = client.get("/api/media/proxy", params={"url": "http://127.0.0.1:8767/api/tasks"})
    assert r.status_code == 403
    r2 = client.get("/api/media/proxy", params={"url": "file:///etc/passwd"})
    assert r2.status_code == 400


def test_nine_emotions_and_comedy_sfx():
    for key in ("calm", "angry", "aggrieved", "sarcastic", "surprised", "guilty", "sad", "excited", "impatient"):
        assert key in EMOTION_PROSODY
    for sfx_name in ("comedy_boing", "comedy_whoosh", "comedy_pop", "comedy_boom", "comedy_scratch", "comedy_rimshot", "sizzle_bbq"):
        arr = comedy_sfx(sfx_name, 0.35)
        assert arr.ndim == 2 and arr.shape[1] == 2 and arr.shape[0] > 1000


def test_social_draft_is_strictly_draft_only(tmp_path: Path):
    fake_mp4 = tmp_path / "demo.mp4"
    fake_mp4.write_bytes(b"0000ftypmp42" + b"\x00" * 128)
    draft = create_social_draft(
        project_id="test_proj_v151",
        platform="douyin",
        video_path=fake_mp4,
        cover_path=None,
        title="测试草稿",
        caption="测试文案",
        hashtags=["测试", "#AI动画"],
    )
    assert draft["auto_publish"] is False
    assert draft["status"] == "审片通过"
    assert "#测试" in draft["hashtags"]
    probe = probe_aitoearn_status()
    assert "reachable" in probe


def test_local_storyboard_container_probe_handles_non_mp4_suffix(tmp_path: Path):
    bad = tmp_path / "source.video"
    bad.write_bytes(b"not a real video")
    assert _probe_is_supported_video(bad) is False
