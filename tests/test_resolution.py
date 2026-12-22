"""分辨率策略：原生 vs 超分必须可区分，超分结果可验证。"""

from __future__ import annotations

import subprocess

import pytest

from storyvision.core.postprocess import upscale as up


def test_profiles_and_native_480():
    p = up.plan("480p", "9:16")
    assert p.method == "native"
    assert (p.gen_width, p.gen_height) == (480, 864)
    assert (p.out_width, p.out_height) == (480, 864)


def test_1080p_is_upscale_not_native():
    p = up.plan("1080p", "9:16")
    assert p.method == "upscale"
    assert (p.out_width, p.out_height) == (1080, 1920)
    assert (p.gen_width, p.gen_height) == (480, 864)
    assert p.scale == pytest.approx(2.25)
    assert "非模型原生" in p.note
    assert "lanczos" in p.filter_chain


def test_unknown_profile_rejected():
    with pytest.raises(ValueError):
        up.plan("4k", "9:16")


def test_native_720p_switch():
    """720 不是 32 的倍数，tela 只接受 32 倍，因此原生档落到 704x1248。"""
    p = up.plan("720p", "9:16", native_720p=True)
    assert p.method == "native"
    assert (p.gen_width, p.gen_height) == (704, 1248)


@pytest.fixture()
def small_video(tmp_path):
    v = tmp_path / "src.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", "testsrc2=s=480x864:d=1.5:r=24",
         "-f", "lavfi", "-i", "sine=f=440:d=1.5",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(v)],
        check=True, capture_output=True,
    )
    return v


def test_upscale_produces_1080p_with_audio(small_video, tmp_path):
    dst = tmp_path / "out1080.mp4"
    up.upscale_video(small_video, dst, out_width=1080, out_height=1920)
    info = up.probe(dst)
    assert (info["width"], info["height"]) == (1080, 1920)
    assert info["a_codec"] == "aac"
    assert info["duration"] > 1.0


def test_metrics_and_report(small_video, tmp_path):
    dst = tmp_path / "out.mp4"
    up.upscale_video(small_video, dst, out_width=1080, out_height=1920)
    metrics = up.visual_metrics(small_video, dst, samples=2, tmp=tmp_path / "m")
    assert metrics["samples"]
    assert metrics["verdict"] in ("PASS", "WARN")
    p = up.plan("1080p", "9:16")
    up.write_resolution_report(p, small_video, dst, metrics,
                               tmp_path / "res.json", tmp_path / "res.md")
    md = (tmp_path / "res.md").read_text()
    assert "不是模型原生 1080P" in md
    assert "1080x1920" in md
