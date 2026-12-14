"""测试：成片技术检查（黑帧 / 静音 / 音视频流规格）。"""

import subprocess
from pathlib import Path

import pytest

from storyvision.core.acceptance.technical import (
    check_streams,
    technical_check,
)


@pytest.fixture
def av_mp4(tmp_path) -> Path:
    """带视频流 + 音频流的合法 MP4。"""
    out = tmp_path / "av.mp4"
    subprocess.run(
        ["ffmpeg", "-y",
         "-f", "lavfi", "-i", "color=c=gray:s=320x240:d=2:r=25",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)],
        check=True, capture_output=True,
    )
    return out


@pytest.fixture
def video_only_mp4(tmp_path) -> Path:
    out = tmp_path / "video_only.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=gray:s=320x240:d=2:r=25",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out)],
        check=True, capture_output=True,
    )
    return out


def test_check_streams_passes_with_audio(av_mp4):
    assert check_streams(av_mp4) == []


def test_check_streams_flags_missing_audio(video_only_mp4):
    issues = check_streams(video_only_mp4)
    assert len(issues) == 1
    assert issues[0].kind == "spec"
    assert "音频" in issues[0].detail


def test_technical_check_includes_stream_check(av_mp4):
    assert technical_check(av_mp4).ok


def test_technical_check_fails_video_only(video_only_mp4):
    report = technical_check(video_only_mp4)
    assert not report.ok
    assert any(i.kind == "spec" for i in report.issues)