from pathlib import Path
import shutil
import subprocess

import numpy as np
import pytest

from storyvision.core.acceptance.reference_match import FPS, match_frames, scan_clips


def test_sequential_match_ignores_single_frames_and_low_detail():
    rng = np.random.default_rng(217)
    ref = rng.integers(0, 255, size=(23, 16, 16), dtype=np.uint8)
    assert match_frames(ref[7:13], ref)["reference_s"] == 7/FPS
    assert match_frames(ref[7:13, :, ::-1], ref)["mirrored"]
    assert match_frames(ref[[1, 3, 5, 7, 9, 11]], ref) is None
    assert match_frames(ref[7:10], ref) is None
    black = np.zeros((6, 16, 16), np.uint8)
    assert match_frames(black, black) is None


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_reencoded_trimmed_timeline_detected_and_unrelated_not_matched(tmp_path: Path):
    src = tmp_path / "reference.mp4"
    copy = tmp_path / "scaled-and-mirrored.mp4"
    other = tmp_path / "different.mp4"
    def run(*args):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", *args], check=True)
    run("-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=6", "-c:v", "libx264", str(src))
    run("-ss", "1.25", "-i", str(src), "-t", "3", "-vf", "scale=288:160,hflip", "-crf", "27", str(copy))
    run("-f", "lavfi", "-i", "smptebars=s=320x180:r=24:d=3", "-c:v", "libx264", str(other))
    results = list(scan_clips({"same": copy, "different": other}, {"A": src}, tmp_path / "cache"))
    assert [(x.shot_id, x.code, x.needs_retake) for x in results] == [("same", "reference_visual_copy", True)]


def test_action_compilation_requires_visible_end_state():
    from storyvision.core.director.bible import MotionSpec
    from storyvision.core.director.motion import reviewed_action
    assert reviewed_action(MotionSpec(initial="a person holds a parcel", event="moves it"), "original") == "original"
    spec = MotionSpec(initial="Alice holds the parcel", event="Bob grips the parcel and Alice lets go",
                      result="Bob alone supports the parcel", camera="locked two-shot")
    result = reviewed_action(spec, "original")
    assert "Alice lets go" in result and "Bob alone supports the parcel" in result
    assert "original" not in result


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_reference_blueprint_uses_only_measured_palette(tmp_path: Path):
    from storyvision.core.director.palette_board import make_palette_board
    colors = {"shadows": "#111111", "midtones": "#444444", "highlights": "#eeccaa"}
    one = {"measured": {"palette": colors}, "references": [{"title": "unrelated plot"}]}
    two = {**one, "references": [{"title": "completely different cast"}]}
    board = make_palette_board(one, tmp_path)
    assert board == make_palette_board(two, tmp_path)
    assert board.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert make_palette_board({"measured": {"palette": {"midtones": "invalid"}}}, tmp_path) is None


def test_native_anchor_rounding_is_small_and_does_not_time_stretch_arbitrary_sources():
    from storyvision.core.editors.assemble import anchor_time_scale
    assert anchor_time_scale(124/24, 5, 24) == pytest.approx(119/123)
    assert anchor_time_scale(150/24, 5, 24) is None
    assert anchor_time_scale(4, 5, 24) is None
