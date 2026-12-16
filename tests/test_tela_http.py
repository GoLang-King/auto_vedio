"""测试：Tela HTTP 客户端契约与 StoryVision HTTP 模式请求映射（不访问真实 GPU）。"""

from pathlib import Path

import pytest

from storyvision.core.backends.base import RenderRequest
from storyvision.core.backends.image_base import ImageRequest
from storyvision.core.config import load_config
from storyvision.core.shot_manager.shot import ShotCard
from storyvision.plugins import autoload_plugins
from storyvision.plugins.tela_http import TelaHttpClient
from storyvision.plugins.video_tela import TelaBackend
from storyvision.plugins.vision_tela import TelaImageBackend


@pytest.fixture
def card() -> ShotCard:
    return ShotCard(shot_id="s01", plot_basis="原文", framing="中景",
                    action="纸船漂流", duration_s=3.0, narration="", is_key_shot=True)


def test_config_defaults_enable_http_service():
    cfg = load_config(path="/nonexistent.yaml")
    assert cfg["tela"]["mode"] == "http"
    assert cfg["tela"]["api_url"] == "http://127.0.0.1:8765"


def test_video_build_http_payload_pi_h3(card, tmp_path):
    autoload_plugins()
    b = TelaBackend(mode="http", steps=2, dwd_adapter="pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors")
    first = tmp_path / "first.png"
    first.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    req = RenderRequest(shot=card, first_frame=first, size="custom", duration_s=3.0,
                        extra={"custom_wh": (480, 864), "seed": 1234, "audio_mode": "none"})
    p = b.build_http_payload(req)
    assert p["prompt"] == "纸船漂流"
    assert p["width"] == 480 and p["height"] == 864
    assert p["frames"] == 73
    assert p["seed"] == 1234
    assert p["cfg"] == 1.0 and p["sampler"] == "piflow" and p["steps"] == 2
    assert "spark=on" in p["options"] and "shift=12/3" in p["options"]
    assert p["first_frame"].startswith("data:image/png;base64,")
    assert "last_frame" not in p


def test_video_http_not_ready_reports_error_without_cli_fallback(card, tmp_path, monkeypatch):
    autoload_plugins()
    b = TelaBackend(mode="http", api_url="http://127.0.0.1:1")
    monkeypatch.setattr(b.http_client(), "readyz", lambda **kw: (False, {"status": "loading"}))
    b.http_client = lambda: _FakeClient()  # type: ignore[assignment]
    req = RenderRequest(shot=card, first_frame=tmp_path / "f.png", size="custom",
                        extra={"custom_wh": (480, 864), "out_dir": str(tmp_path), "require_dwd": False})
    res = b.render(req)
    assert res.output is None
    assert res.error and "未就绪" in res.error and "loading" in res.error
    assert "不会改走独立 tela render" in res.error


def test_video_require_dwd_missing_adapter_rejected(card, tmp_path, monkeypatch):
    autoload_plugins()
    b = TelaBackend(mode="http", dwd_adapter="")
    req = RenderRequest(shot=card, first_frame=tmp_path / "f.png", size="custom",
                        extra={"custom_wh": (480, 864), "out_dir": str(tmp_path), "require_dwd": True})
    res = b.render(req)
    assert res.output is None and "pi-H3 1.5 DWD" in (res.error or "")


class _FakeClient:
    base_url = "http://127.0.0.1:1"

    def readyz(self, timeout_s=3.0):
        return False, {"status": "loading"}


def test_image_build_http_payload(tmp_path):
    autoload_plugins()
    b = TelaImageBackend(mode="http")
    ref = tmp_path / "ref.png"
    ref.write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 32)
    req = ImageRequest(prompt="纸船特写", negative="people", label="k1", width=480, height=864,
                       seed=42, steps=6, cfg=1.0, sampler="piflow", shift="12/3",
                       refs=[ref], ref_mode="prompt", extra={"refmods": ["charA"], "refmod_strength": 0.8})
    p = b.build_http_payload(req)
    assert p["prompt"] == "纸船特写" and p["size"] == "480x864"
    assert p["seed"] == 42 and p["steps"] == 6 and p["cfg"] == 1.0 and p["sampler"] == "piflow"
    assert p["prompt_neg"] == "people"
    assert p["response_format"] == "b64_json"
    assert p["refs"][0]["prompt_only"] is True
    assert p["refs"][0]["data"].startswith("data:image/png;base64,")
    assert "refmod=charA:0.8" in p["options"]


def test_http_client_defaults_loopback_and_encodes():
    c = TelaHttpClient("http://127.0.0.1:8765/")
    assert c.base_url == "http://127.0.0.1:8765"
    assert c.timeout_s == 1800.0
