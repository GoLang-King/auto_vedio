from __future__ import annotations

import shutil
import subprocess

import numpy as np
import pytest

from storyvision.core.audio import AudioDirector, ShotTiming
from storyvision.core.director.bible import Shot, StoryBible, StyleBible, MotionSpec
from storyvision.core.director.motion import compile_motion
from storyvision.core.editors import assemble as ed
from storyvision.core.editors.subtitle import Cue, write_ass
from storyvision.core.pipeline.material_edit import plan_edit


def test_real_cuts_and_shared_timeline():
    starts, overlaps, total = ed.picture_timeline([2, 2, 2], ["cut", "dissolve"], 25)
    assert starts == [0, 2, 3.6]
    assert overlaps == [0, .4]
    assert total == 5.6
    assert ed.XFADE_MAP["dissolve"] == "fade"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg")
def test_ffmpeg_crossfade_is_uniform_and_hard_cut_does_not_blend(tmp_path):
    clips = []
    for color in ("red", "blue", "lime"):
        path = tmp_path / f"{color}.mp4"
        ed.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=64x64:r=25:d=2",
                "-c:v", "libx264", str(path)])
        clips.append(path)
    out = ed.concat_with_transitions(clips, ["cut", "dissolve"], tmp_path/"out.mp4", fps=25)
    assert ed.probe_duration(out) == pytest.approx(5.6, abs=.04)

    def sample(seconds):
        data = subprocess.check_output(["ffmpeg","-v","error","-ss",str(seconds),"-i",str(out),
                                        "-frames:v","1","-pix_fmt","rgb24","-f","rawvideo","-"])
        return np.frombuffer(data, np.uint8).reshape(-1, 3).astype(float)
    assert sample(1.96).mean(axis=0)[0] > 220 and sample(2).mean(axis=0)[2] > 220
    blend = sample(3.8)
    assert blend.mean(axis=0)[1] > 65 and blend.mean(axis=0)[2] > 65
    assert max(blend.std(axis=0)) < 10, "uniform colors must not devolve into stochastic pixels"


def test_jcut_uses_available_gap_and_never_moves_visible_speaker():
    starts = [0., 4., 7.]
    regions = [(.15, 3.), (.15, 2.4), (.0, 2.)]
    assert ed.speech_origins(starts, regions, [False, True, False]) == [0., 3.58, 7.]
    regions[0] = (.15, 3.95)
    assert ed.speech_origins(starts, regions, [False, True, False])[1] > 3.9


def test_default_ignores_native_audio_and_merges_same_scene(tmp_path):
    old = tmp_path / "audio/ambience/S01.wav"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"historical cached H3 audio")
    timeline = [ShotTiming("S01", 0, 2, audio_text="瀑布水声", clip=tmp_path/"gen.mp4", ambience_group="w"),
                ShotTiming("S02", 2, 2.5, audio_text="瀑布水声", ambience_group="w")]
    director = AudioDirector(tmp_path)
    assert director.prepare_ambience(timeline) == {}
    plan = director.plan(timeline)
    assert [(s.source,s.start,s.dur) for s in plan.ambience] == [("synth:water",0.,4.5)]
    assert plan.sfx == []


def test_motion_prompt_keeps_camera_separate_and_supports_tail():
    shot = Shot(shot_id="S01", camera_movement="固定",
                motion=MotionSpec(event="A gust pushes the boat", result="The boat touches the sash"))
    bible = StoryBible(look=StyleBible(palette="soft cold blue"))
    prompt = compile_motion(shot, bible, seconds=2.33, tail=True)
    for part in ("gust pushes", "touches the sash", "locked tripod", "provided end frame", "soft cold blue"):
        assert part in prompt


def test_clean_material_default_and_safe_ass_text(tmp_path):
    assert not any(x.caption for x in plan_edit("瀑布").beats)
    out = write_ass([Cue(0, 2, r"{\pos(907,33)}文字", "C1")], tmp_path/"a.ass")
    content = out.read_text()
    assert r"\fad(130,130)" in content and r"\pos(" not in content
    assert ",C1," in content


def test_dialogue_keeps_picture_clock_when_transition_overlaps_voice():
    from storyvision.core.editors.assemble import dialogue_safe_timeline
    result = dialogue_safe_timeline([5., 5.], ["dissolve"], 24,
                                    [(0., 4.85), (0., 3.6)], [False, False])
    assert result == (["cut"], [0., 5.], [0.], 10., [0., 5.])


def test_dialogue_already_fits_transition():
    from storyvision.core.editors.assemble import dialogue_safe_timeline
    transitions, starts, _, _, origins = dialogue_safe_timeline(
        [5., 5.], ["dissolve"], 24, [(0., 3.5), (0., 3.6)], [False, False])
    assert transitions == ["dissolve"]
    assert origins == starts
