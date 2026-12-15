"""测试：导演圣经校验 / 字幕 / 任务恢复 / 音色映射 / 内容 QC。"""

import json
import subprocess
from pathlib import Path

import pytest

from storyvision.core.acceptance.quality import (
    QCReport,
    check_placeholder,
    check_subtitle_file,
    run_full_qc,
)
from storyvision.core.director.bible import Character, Scene, Shot, StoryBible
from storyvision.core.director.analyze import _enforce_director_rules
from storyvision.core.editors.subtitle import Cue, write_ass, write_srt
from storyvision.core.taskstore import FAILED, DONE, TaskStore
from storyvision.plugins.tts_edge import ZH_VOICES, pick_voice


# ---------- 导演圣经 ----------

def _bible(shots=None, scenes=None, chars=None) -> StoryBible:
    return StoryBible(
        title="t",
        characters=chars or [Character(id="C1", name="林晚", gender="女")],
        scenes=scenes or [Scene(id="S1", name="门厅")],
        shots=shots or [
            Shot(shot_id="S01", scene_id="S1", characters=["C1"], shot_size="全景",
                 image_prompt="a hallway", duration=3.0),
            Shot(shot_id="S02", scene_id="S1", characters=["C1"], shot_size="特写",
                 image_prompt="a hand", duration=2.0),
            Shot(shot_id="S03", scene_id="S1", characters=["C1"], shot_size="中景",
                 image_prompt="a door", duration=3.0),
        ],
    )


def test_enforce_rules_accepts_valid_bible():
    _enforce_director_rules(_bible())


def test_enforce_rules_rejects_no_size_variation():
    shots = [
        Shot(shot_id="S01", scene_id="S1", shot_size="中景", image_prompt="x", duration=3),
        Shot(shot_id="S02", scene_id="S1", shot_size="中景", image_prompt="y", duration=3),
        Shot(shot_id="S03", scene_id="S1", shot_size="中景", image_prompt="z", duration=3),
    ]
    with pytest.raises(ValueError, match="景别"):
        _enforce_director_rules(_bible(shots=shots))


def test_enforce_rules_rejects_unknown_character():
    shots = [
        Shot(shot_id="S01", scene_id="S1", characters=["C9"], shot_size="全景",
             image_prompt="x", duration=3),
        Shot(shot_id="S02", scene_id="S1", shot_size="特写", image_prompt="y", duration=2),
        Shot(shot_id="S03", scene_id="S1", shot_size="中景", image_prompt="z", duration=2),
    ]
    with pytest.raises(ValueError, match="角色"):
        _enforce_director_rules(_bible(shots=shots))


def test_enforce_rules_rejects_unknown_scene():
    shots = [
        Shot(shot_id="S01", scene_id="S9", shot_size="全景", image_prompt="x", duration=3),
        Shot(shot_id="S02", scene_id="S1", shot_size="特写", image_prompt="y", duration=2),
        Shot(shot_id="S03", scene_id="S1", shot_size="中景", image_prompt="z", duration=2),
    ]
    with pytest.raises(ValueError, match="场景"):
        _enforce_director_rules(_bible(shots=shots))


def test_bible_lookup_and_duration():
    b = _bible()
    assert b.char("C1").name == "林晚"
    assert b.char_by_name("林晚").id == "C1"
    assert b.scene("S1").name == "门厅"
    assert b.total_duration() == 8.0


def test_negative_prompt_includes_forbidden():
    ch = Character(id="C1", name="林晚", forbidden=["blonde hair", "blue eyes"])
    shot = Shot(shot_id="S01", characters=["C1"], shot_size="特写")
    neg = shot.negative_prompt(_bible(chars=[ch]))
    assert "blonde hair" in neg and "blue eyes" in neg


# ---------- 字幕 ----------

def test_write_srt_and_ass(tmp_path):
    cues = [
        Cue(0.0, 2.0, "旁白一句", ""),
        Cue(2.5, 4.0, "台词一句", "C1"),
    ]
    srt = write_srt(cues, tmp_path / "a.srt")
    ass = write_ass(cues, tmp_path / "a.ass", width=480, height=864)
    assert "00:00:00,000 --> 00:00:02,000" in srt.read_text()
    text = ass.read_text()
    assert "Style: Narration" in text and "Style: Dialogue" in text
    assert text.count("Dialogue:") == 2
    # 对白行要带 speaker 名
    assert ",C1," in text


def test_ass_font_scales_with_height(tmp_path):
    small = write_ass([Cue(0, 1, "x")], tmp_path / "s.ass", width=480, height=864)
    large = write_ass([Cue(0, 1, "x")], tmp_path / "l.ass", width=1080, height=1920)

    def size_of(p: Path) -> int:
        line = next(ln for ln in p.read_text().splitlines() if ln.startswith("Style: Narration"))
        return int(line.split(",")[2])

    assert size_of(large) > size_of(small)


# ---------- 任务恢复 ----------

def test_taskstore_roundtrip(tmp_path):
    ts = TaskStore(tmp_path / "t.db")
    out = tmp_path / "x.png"
    out.write_bytes(b"1")
    ts.start("job", "keyframe", "S01")
    assert not ts.is_done("job", "keyframe", "S01")
    ts.done("job", "keyframe", "S01", output=str(out), elapsed=1.5)
    assert ts.is_done("job", "keyframe", "S01")

    s = ts.summary("job")
    assert s["done"] == 1 and s["elapsed_s"] == 1.5
    ts.close()


def test_taskstore_rerun_when_output_missing(tmp_path):
    ts = TaskStore(tmp_path / "t.db")
    out = tmp_path / "gone.png"
    out.write_bytes(b"1")
    ts.start("job", "clip", "S01")
    ts.done("job", "clip", "S01", output=str(out))
    assert ts.is_done("job", "clip", "S01")
    out.unlink()
    # 产物被删 → 视为未完成，必须重跑
    assert not ts.is_done("job", "clip", "S01")
    ts.close()


def test_taskstore_failure_increments_retry(tmp_path):
    ts = TaskStore(tmp_path / "t.db")
    ts.start("job", "clip", "S02")
    ts.fail("job", "clip", "S02", error="OOM")
    rows = ts.rows("job")
    assert rows[0].status == FAILED
    n = ts.conn.execute("SELECT retry_count FROM tasks WHERE shot_id='S02'").fetchone()[0]
    assert n == 1
    ts.close()


# ---------- TTS 音色 ----------

def test_voice_female_not_overridden_by_tone_words():
    # "中低音" 含"低"字，不能被误判成男声
    v = pick_voice("中低音，语速平缓，尾音略硬", "女 林晚")
    assert v in (ZH_VOICES["female_mature"], ZH_VOICES["female_young"])


def test_voice_male_deep():
    assert pick_voice("低沉微哑，语速慢", "男 陈默") == ZH_VOICES["male_mature"]


def test_voice_fallback_narrator():
    assert pick_voice("", "") == ZH_VOICES["narrator"]


def test_voice_same_character_stable():
    a = pick_voice("清亮", "女 林晚 瘦削面孔")
    b = pick_voice("清亮", "女 林晚 瘦削面孔")
    assert a == b


# ---------- 内容 QC ----------

@pytest.fixture
def gray_video(tmp_path) -> Path:
    """纯灰底视频 = 占位图。"""
    out = tmp_path / "gray.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=gray:s=320x240:d=2:r=12",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out)],
        check=True, capture_output=True,
    )
    return out


@pytest.fixture
def detail_video(tmp_path) -> Path:
    """带噪声的真实画面（有动态范围）。"""
    out = tmp_path / "detail.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi",
         "-i", "testsrc2=s=320x240:d=2:r=12",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out)],
        check=True, capture_output=True,
    )
    return out


def test_placeholder_detector_flags_solid_color(gray_video):
    rep = QCReport(target=str(gray_video))
    check_placeholder(gray_video, rep)
    assert rep.checks[0].status == "FAIL"


def test_placeholder_detector_passes_real_frame(detail_video):
    rep = QCReport(target=str(detail_video))
    check_placeholder(detail_video, rep)
    assert rep.checks[0].status == "PASS"


def test_subtitle_check_flags_overflow(tmp_path):
    ass = write_ass([Cue(0.0, 99.0, "超出时长的字幕")], tmp_path / "x.ass")
    rep = QCReport(target="x")
    check_subtitle_file(ass, rep, dur=5.0)
    names = {c.name: c.status for c in rep.checks}
    assert names["字幕越界"] == "WARN"


def test_full_qc_writes_reports(tmp_path, detail_video):
    rep = run_full_qc(detail_video)
    j, m = tmp_path / "q.json", tmp_path / "q.md"
    rep.write(j, m)
    d = json.loads(j.read_text())
    assert d["verdict"] in ("PASS", "FAIL")
    assert "质检报告" in m.read_text()