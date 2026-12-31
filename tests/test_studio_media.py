import subprocess

import pytest

from storyvision.v16.media_service import encode_preview, history_bin, validate_site


def test_restore_and_scope(tmp_path):
    source = tmp_path / 'video.mp4'
    source.write_bytes(b'original')
    assert history_bin(tmp_path, "episodes", ["b","a","b"])["ids"] == ["a","b"]
    assert history_bin(tmp_path, "materials")["ids"] == []
    assert history_bin(tmp_path, "episodes", ["a"], True)["ids"] == ["b"]
    assert source.read_bytes() == b'original'


def test_preview_hosts():
    validate_site("https://v.douyin.com/abc/", "douyin")
    validate_site("https://youtu.be/abc", "youtube")
    for url in ["https://youtube.com.fake.test", "file:///tmp/a", "http://localhost/test", "https://www.bilibili.com/"]:
        with pytest.raises(ValueError):
            validate_site(url, "youtube")


def test_real_preview(tmp_path):
    src, dst = tmp_path / 'in.mkv', tmp_path / 'out.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=160x100:duration=1',
                    '-c:v','ffv1', str(src)], check=True)
    encode_preview(src, dst)
    assert dst.read_bytes().index(b'moov') < dst.read_bytes().index(b'mdat')


def test_visual_request_contains_approved_pixels(tmp_path, monkeypatch):
    from PIL import Image
    from storyvision.core.director import vision_stage
    image = tmp_path / "subject.png"
    Image.new("RGB", (160, 120), "green").save(image)
    def record(endpoint, model, messages, **kwargs):
        assert "127.0.0.1" in endpoint
        assert messages[0]["content"][-1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        return "green", {"model": model}
    monkeypatch.setattr(vision_stage, "_http_post_chat", record)
    assert vision_stage.examine([("makeup", image)], "scene")[1]["image_count"] == 1


def test_no_director_fallback(monkeypatch):
    from storyvision.core.director import opencode_director as director
    monkeypatch.setattr(director, "_load_opencode_api_key", lambda: "")
    with pytest.raises(RuntimeError, match="key_not_configured"):
        director.call_director_llm("system","user")


def test_bad_portrait_rejected():
    from storyvision.visual_quality.person_clips import read_portrait
    with pytest.raises(ValueError):
        read_portrait("!")


def test_offline_audition_keeps_project_editable(monkeypatch, tmp_path):
    from storyvision.v16 import application

    def unavailable(*args, **kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(application, "synthesize_dry_utterances", unavailable)
    studio = application.V16StudioApplication(tmp_path, tmp_path / "state")
    ep = studio.create_episode_proposal(story_text="新来的同事拿错了对方的外卖。", series_id="xiaren_2d_series")["episode"]
    assert not ep["approvals"]["voice"]["audio_preview_url"]
    assert ep["character_costume_overrides"]["XIAREN"] == "ink_robe"
    assert ep["character_voice_overrides"]["XIAREN"] == "xiaren_qwen_ryan"
    with pytest.raises(ValueError, match="试听"):
        studio.decide_approvals(ep["episode_id"], decisions={"voice":{"decision":"approved"}}, approver_id="reviewer")
