"""P2 长片分批单元测试：50 镜分 5 批、共享角色/场景、全局镜号、字幕偏移、分集拼装与失败镜续跑。"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from storyvision.api.studio import PlanInput
from storyvision.core.director.atelier import validate_plan
from storyvision.core.director.bible import Character, Scene, Shot, StoryBible
from storyvision.core.pipeline import episode_batch, production


def _make_fixtures(tmp_path: Path) -> tuple[Path, Path]:
    still = tmp_path / "still.png"
    clip = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=192x320:d=3:r=24",
         "-c:v", "libx264", str(clip)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(clip), "-frames:v", "1", str(still)],
        check=True,
    )
    return still, clip


class _DummyTTS:
    name = "dummy"

    def synthesize(self, text, out, **_):
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=1.0",
             "-c:a", "libmp3lame", str(out)],
            check=True,
        )
        return {"path": str(out), "duration_s": 1.0, "voice": "dummy", "elapsed_s": 0.01}


def test_single_task_and_prompt_limits_preserved():
    """确认未移除单任务 12 镜上限与直接提示词 12,000 字符上限。"""
    assert PlanInput.model_fields["prompt"].metadata[0].max_length == 12000
    story = "一镜原文。"
    shots = [
        Shot(shot_id=f"S{i:02d}", shot_size=("远景", "中景", "特写")[i % 3],
             source_text=story, image_prompt="img", video_prompt="vid", duration=2.0)
        for i in range(1, 14)
    ]
    with pytest.raises(ValueError, match="最多 12 镜"):
        validate_plan(StoryBible(title="超限", shots=shots), story)


def test_50_shots_split_into_5_batches_with_global_ids(tmp_path):
    story = "长篇分集原文片段。"
    shots = [
        Shot(shot_id=f"S{i:02d}", scene_id="SC1", characters=["C1"],
             shot_size=("远景", "中景", "特写")[i % 3],
             source_text=story, image_prompt=f"frame {i}", video_prompt=f"motion {i}", duration=2.5)
        for i in range(1, 51)
    ]
    bible = StoryBible(
        title="陆判·第一集",
        characters=[Character(id="C1", name="朱尔旦", gender="男")],
        scenes=[Scene(id="SC1", name="书斋")],
        shots=shots,
    )
    mpath = episode_batch.plan_episode_batches(bible, story, tmp_path / "ep1", episode_id="E01", batch_size=10)
    manifest = json.loads(mpath.read_text("utf-8"))
    assert manifest["total_shots"] == 50
    assert len(manifest["batches"]) == 5
    assert all(len(b["global_shot_ids"]) == 10 for b in manifest["batches"])
    assert manifest["batches"][0]["global_shot_ids"][0] == "E01_S001"
    assert manifest["batches"][-1]["global_shot_ids"][-1] == "E01_S050"
    with pytest.raises(ValueError, match="1..12"):
        episode_batch.plan_episode_batches(bible, story, tmp_path / "bad", batch_size=15)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_two_small_batches_shared_assets_resume_and_seam_assembly(monkeypatch, tmp_path):
    still, clip = _make_fixtures(tmp_path)
    story = "雨夜点灯。推门入室。递出钥匙。落锁成局。窗外放晴。踏步出门。"
    lines = ["雨夜点灯。", "推门入室。", "递出钥匙。", "落锁成局。", "窗外放晴。", "踏步出门。"]
    shots = [
        Shot(
            shot_id=f"S{i:02d}", scene_id="SC1", characters=["C1"],
            shot_size=("远景", "中景", "特写")[i % 3],
            source_text=lines[i - 1], image_prompt=f"frame {i}", video_prompt=f"motion {i}",
            narration=lines[i - 1], duration=2.2,
        )
        for i in range(1, 7)
    ]
    bible = StoryBible(
        title="两小批接缝验证",
        characters=[Character(id="C1", name="林青", gender="女")],
        scenes=[Scene(id="SC1", name="旧书店")],
        shots=shots,
    )

    mpath = episode_batch.plan_episode_batches(bible, story, tmp_path / "ep", episode_id="E01", batch_size=3)
    calls = {"img_kinds": [], "clip_ids": [], "fail_s005_once": True}

    class FakeImages:
        mode = "http"

        def __init__(self, **_):
            pass

        def health(self):
            return True

        def generate(self, req, folder):
            calls["img_kinds"].append((req.kind, req.label))
            p = folder / f"{req.label}.png"
            shutil.copyfile(still, p)
            return SimpleNamespace(path=p, error=None, elapsed_s=0.1, peak_vram_mb=0)

    class FakeVideos:
        name = "tela"
        mode = "http"

        def __init__(self, **_):
            pass

        def health(self):
            return True

        def render(self, req):
            sid = req.shot.shot_id
            calls["clip_ids"].append(sid)
            if sid == "E01_S005" and calls["fail_s005_once"]:
                calls["fail_s005_once"] = False
                return SimpleNamespace(output=None, error="模拟超时", meta={"transport": "http"}, elapsed_s=0.1, peak_vram_mb=0)
            out = Path(req.extra["out_dir"]) / f"{sid}_raw.mp4"
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clip, out)
            return SimpleNamespace(output=out, error=None, elapsed_s=0.1, peak_vram_mb=0,
                                   meta={"transport": "http", "job_id": f"vid_{sid}", "steps": 2})

    monkeypatch.setattr(production, "autoload_plugins", lambda: None)
    monkeypatch.setattr(
        production, "registry",
        SimpleNamespace(get=lambda kind, _: {"image_backend": FakeImages, "video_backend": FakeVideos, "tts_backend": _DummyTTS}[kind]),
    )

    def opts_factory(bdir: Path, bid: str):
        return production.ProductionOptions(
            workdir=bdir, task_id=bid, reviewed_plan=True, width=192, height=320,
            use_identity=False, enable_audio_director=False, max_shots=12,
        )

    # 批次 1：生成 C1 定妆 + SC1 场景 + S001..S003
    b1 = episode_batch.run_episode_batch(mpath, 1, options_factory=opts_factory)
    assert b1.status == "done" and Path(b1.final_path).is_file()
    assert ("character", "C1") in calls["img_kinds"]
    assert ("scene", "SC1") in calls["img_kinds"]

    calls["img_kinds"].clear()
    calls["clip_ids"].clear()

    # 批次 2 首次运行：复用共享 C1/SC1（不再生成角色/场景图），E01_S004 成功，E01_S005 失败中断
    with pytest.raises(RuntimeError, match="E01_S005"):
        episode_batch.run_episode_batch(mpath, 2, options_factory=opts_factory)
    assert not any(k in ("character", "scene") for k, _ in calls["img_kinds"])
    assert calls["clip_ids"] == ["E01_S004", "E01_S005"]

    # 批次 2 原地续跑：E01_S004 复用，只跑 E01_S005 和 E01_S006
    calls["clip_ids"].clear()
    b2 = episode_batch.run_episode_batch(mpath, 2, options_factory=opts_factory)
    assert b2.status == "done"
    assert calls["clip_ids"] == ["E01_S005", "E01_S006"]

    # 分集拼装 + 全局时间轴 + 字幕偏移 + QC
    rep = episode_batch.assemble_episode(mpath, width=192, height=320, fps=24)
    assert rep["qc"] == "PASS"
    assert rep["batches_count"] == 2
    assert len(rep["seams_s"]) == 1 and rep["seams_s"][0] > 5.0
    assert abs(rep["actual_duration_s"] - rep["expected_total_duration_s"]) < 0.25
    assert rep["global_subtitle_cues"] == 6
    srt_text = Path(rep["global_srt"]).read_text("utf-8")
    assert "雨夜点灯。" in srt_text and "踏步出门。" in srt_text
    # 验证第 2 批字幕起点确实加上了第 1 批时长偏移
    cues = episode_batch._parse_srt_cues(Path(rep["global_srt"]))
    assert cues[3].start >= rep["seams_s"][0]
