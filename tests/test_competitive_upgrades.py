from __future__ import annotations

import importlib
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from storyvision.core.director.bible import Character, Scene, Shot, StoryBible
from storyvision.core.pipeline import production, takes, transcript_index
from storyvision.core.pipeline.material_edit import Beat, EditBrief, edit_material


def _make_media(tmp_path: Path):
    still = tmp_path / "still.png"
    still2 = tmp_path / "still2.png"
    clip = tmp_path / "clip.mp4"
    clip2 = tmp_path / "clip2.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x224466:s=192x320:d=0.1",
         "-frames:v", "1", str(still)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x883322:s=192x320:d=0.1",
         "-frames:v", "1", str(still2)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=192x320:d=2:r=24",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "smptebars=s=192x320:d=2:r=24",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip2)],
        check=True,
    )
    return still, still2, clip, clip2


class _DummyTTS:
    name = "edge"

    def health(self):
        return True

    def synthesize(self, text, out, **_kwargs):
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=0.8",
             "-c:a", "libmp3lame", str(out)],
            check=True,
        )
        return {"path": str(out), "duration_s": 0.8, "voice": "dummy", "elapsed_s": 0.05}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_asset_impact_stale_detection_and_targeted_rerender(monkeypatch, tmp_path):
    """重做角色定妆后，影响图必须精准指出受影响镜头；定向重绘只重跑受影响镜头，其余镜头复用缓存。"""
    api = importlib.import_module("storyvision.api.app")
    studio = importlib.import_module("storyvision.api.studio")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)

    still, still2, clip, _ = _make_media(tmp_path)
    wd = tmp_path / "simpact0000000001"
    (wd / "input").mkdir(parents=True)
    bible = StoryBible(
        title="资产影响实测",
        characters=[
            Character(id="C01", name="林雾", appearance="短发蓝衣"),
            Character(id="C02", name="老人", appearance="白发深袍"),
        ],
        scenes=[Scene(id="SC01", name="旧灯塔", description="木窗海雾")],
        shots=[
            Shot(shot_id="S01", scene_id="SC01", characters=["C01"], shot_size="远景", source_text="她站在灯塔窗边。",
                 visual="林雾望海", image_prompt="Lin Wu by lighthouse window", video_prompt="slow push in", duration=2.0),
            Shot(shot_id="S02", scene_id="SC01", characters=["C02"], shot_size="中景", source_text="老人点亮油灯。",
                 visual="老人点灯", image_prompt="Old man lighting oil lamp", video_prompt="steady medium shot", duration=2.0),
            Shot(shot_id="S03", scene_id="SC01", characters=["C01", "C02"], shot_size="特写", source_text="两人一同看向海面。",
                 visual="两人同框", image_prompt="Both looking out to sea", video_prompt="gentle pan", duration=2.0),
        ],
    )
    plan = {"bible": bible.model_dump(), "design": {}, "usage": [], "warnings": [],
            "requested_model": "stub", "reference": None}
    studio._save(wd / "input/studio.json", {
        "title": "资产影响实测", "mode": "novel", "quality": "standard", "profile": "480p",
        "budget_cny": None, "audio_mode": "original", "music_id": "", "shot_seeds": {},
    })
    (wd / "input/story.txt").write_text("她站在灯塔窗边。老人点亮油灯。两人一同看向海面。", encoding="utf-8")
    studio._save(wd / "input/plan.json", plan)
    studio._save(wd / "studio_state.json", {"status": "prompts"})

    img_calls: list[tuple[str, str, int]] = []
    version_toggle = {"C01": 0}

    class FakeImages:
        name = "tela"
        mode = "http"

        def __init__(self, **_kw):
            pass

        def health(self):
            return True

        def generate(self, req, out_dir):
            img_calls.append((req.kind, req.label, int(req.seed)))
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{req.label}.png"
            src = still
            if req.kind == "character" and req.label == "C01":
                version_toggle["C01"] += 1
                src = still2 if version_toggle["C01"] > 1 else still
            shutil.copyfile(src, out)
            return SimpleNamespace(path=out, error=None, elapsed_s=0.1, peak_vram_mb=0)

    class FakeVideos:
        name = "tela"
        mode = "http"
        steps = 2
        sampler = "piflow"
        checkpoint = "stub.safetensors"
        dwd_adapter = "dwd.safetensors"

        def __init__(self, **_kw):
            pass

        def health(self):
            return True

        def render(self, req):
            out = wd / "tmp" / f"{req.shot.shot_id}.mp4"
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clip, out)
            return SimpleNamespace(output=out, error=None, elapsed_s=0.1, peak_vram_mb=0,
                                   meta={"transport": "http", "steps": 2})

    monkeypatch.setattr(production, "autoload_plugins", lambda: None)
    monkeypatch.setattr(
        production, "registry",
        SimpleNamespace(get=lambda kind, _: {"image_backend": FakeImages, "video_backend": FakeVideos, "tts_backend": _DummyTTS}[kind]),
    )

    # 1) 首轮生成角色、场景与全部 3 镜关键帧
    studio._run_stage(wd, "keyframes", plan, "prompts")
    impact0 = takes.asset_impact(wd, plan["bible"])
    c01_row = next(r for r in impact0["characters"] if r["id"] == "C01")
    assert c01_row["shots"] == ["S01", "S03"]
    assert impact0["stale_shots"] == []

    # 2) 重做角色 C01 定妆图（不级联）：必须归档旧版 C01，只重绘 C01 一张图，且精准标记 S01 & S03 过期（S02 不受影响！）
    img_calls.clear()
    studio._run_stage(wd, "keyframes", plan, "frames", asset_take={"kind": "character", "id": "C01", "seed": 998877})
    assert img_calls == [("character", "C01", 998877)]
    c01_takes = takes.list_takes(wd, "character", "C01")
    assert len(c01_takes) == 1
    impact1 = takes.asset_impact(wd, plan["bible"])
    assert impact1["stale_shots"] == ["S01", "S03"]
    assert not impact1["shots"]["S02"]["stale"]

    # 3) 定向只重绘受影响镜头 S01, S03：S02 必须 0 重绘，且重绘前归档旧版 S01/S03 关键帧
    img_calls.clear()
    studio._run_stage(wd, "keyframes", plan, "frames", rerender_shots=["S01", "S03"])
    assert [label for kind, label, _ in img_calls if kind == "keyframe"] == ["S01", "S03"]
    assert takes.asset_impact(wd, plan["bible"])["stale_shots"] == []
    assert len(takes.list_takes(wd, "shot", "S01")) == 1
    assert len(takes.list_takes(wd, "shot", "S02")) == 0


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_take_archive_and_zero_gpu_restore(monkeypatch, tmp_path):
    """重做单镜视频前自动归档旧版；点击恢复后零 GPU 恢复原视频/种子/指纹并允许安全预览 takes 文件。"""
    from fastapi.testclient import TestClient

    api = importlib.import_module("storyvision.api.app")
    studio = importlib.import_module("storyvision.api.studio")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)

    still, _, clip1, clip2 = _make_media(tmp_path)
    wd = tmp_path / "stake00000000001"
    (wd / "input").mkdir(parents=True)
    bible = StoryBible(
        title="版本对照实测",
        shots=[Shot(shot_id="S01", source_text="镜头一测试文本。", visual="灯塔",
                    image_prompt="lighthouse first frame", video_prompt="slow zoom in", duration=2.0)],
    )
    plan = {"bible": bible.model_dump(), "design": {}, "usage": [], "warnings": [],
            "requested_model": "stub", "reference": None}
    studio._save(wd / "input/studio.json", {
        "title": "版本对照实测", "mode": "prompt", "quality": "standard", "profile": "480p",
        "budget_cny": None, "audio_mode": "original", "music_id": "", "shot_seeds": {},
    })
    (wd / "input/story.txt").write_text("镜头一测试文本，长度超过二十个有效字符确保通过校验。", encoding="utf-8")
    studio._save(wd / "input/plan.json", plan)
    studio._save(wd / "studio_state.json", {"status": "prompts"})

    video_calls: list[int] = []

    class FakeImages:
        name = "tela"
        mode = "http"

        def __init__(self, **_kw):
            pass

        def health(self):
            return True

        def generate(self, req, out_dir):
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{req.label}.png"
            shutil.copyfile(still, out)
            return SimpleNamespace(path=out, error=None, elapsed_s=0.1, peak_vram_mb=0)

    class FakeVideos:
        name = "tela"
        mode = "http"
        steps = 2
        sampler = "piflow"
        checkpoint = "stub.safetensors"
        dwd_adapter = "dwd.safetensors"

        def __init__(self, **_kw):
            pass

        def health(self):
            return True

        def render(self, req):
            seed = int(req.extra["seed"])
            video_calls.append(seed)
            out = wd / "tmp" / f"{req.shot.shot_id}_{seed}.mp4"
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clip1 if len(video_calls) == 1 else clip2, out)
            return SimpleNamespace(output=out, error=None, elapsed_s=0.1, peak_vram_mb=0,
                                   meta={"transport": "http", "job_id": f"job_{seed}", "steps": 2, "seed": seed})

    monkeypatch.setattr(production, "autoload_plugins", lambda: None)
    monkeypatch.setattr(
        production, "registry",
        SimpleNamespace(get=lambda kind, _: {"image_backend": FakeImages, "video_backend": FakeVideos, "tts_backend": _DummyTTS}[kind]),
    )

    studio._run_stage(wd, "keyframes", plan, "prompts")
    studio._run_stage(wd, "clips", plan, "frames")
    sha_v1 = takes.file_sha(wd / "generated_clips/S01.mp4")

    # 重做 S01 视频（新种子 555555）
    studio._run_stage(wd, "clips", plan, "frames", take={"shot": "S01", "kind": "clip", "seed": 555555})
    sha_v2 = takes.file_sha(wd / "generated_clips/S01.mp4")
    assert sha_v1 != sha_v2
    archived = takes.list_takes(wd, "shot", "S01")
    assert len(archived) == 1
    assert archived[0]["files"]["clip"]["sha256"] == sha_v1

    # 通过 HTTP 验证 takes 文件可预览（.mp4 允许，take.json 拒绝）且通过接口零 GPU 恢复 v1
    client = TestClient(api.app)
    rel_clip = archived[0]["urls"]["clip"]
    assert client.get(f"/api/tasks/{wd.name}/file/{rel_clip}").status_code == 200
    assert client.get(f"/api/tasks/{wd.name}/file/takes/shot-S01/{archived[0]['take_id']}/take.json").status_code == 404

    resp = client.post(f"/api/studio/{wd.name}/takes/restore",
                       json={"kind": "shot", "target": "S01", "take_id": archived[0]["take_id"]})
    assert resp.status_code == 200
    assert takes.file_sha(wd / "generated_clips/S01.mp4") == sha_v1
    # 恢复前自动归档了 v2，所以现在共有 2 版归档可随时切回
    assert len(takes.list_takes(wd, "shot", "S01")) == 2

    # 恢复后点击导出：必须 0 次新增 GPU 视频渲染！
    video_calls.clear()
    studio._run_stage(wd, "export", plan, "clips")
    assert video_calls == []


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_transcript_index_silence_and_custom_in_out_material_edit(monkeypatch, tmp_path):
    """验证字幕/停顿切分索引、同一长视频多段精确入出点剪辑以及 16:9 横屏预设。"""
    from fastapi.testclient import TestClient

    api = importlib.import_module("storyvision.api.app")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)

    # 生成 8 秒测试视频：0–2.5s 有声音，2.5–4.0s 静音停顿，4.0–7.0s 有声音，7.0–8.0s 静音
    interview = tmp_path / "interview.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", "testsrc2=s=320x180:d=8:r=24",
         "-f", "lavfi", "-i", "sine=f=440:d=2.5",
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1.5",
         "-f", "lavfi", "-i", "sine=f=660:d=3.0",
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1.0",
         "-filter_complex", "[1:a][2:a][3:a][4:a]concat=n=4:v=0:a=1[a]",
         "-map", "0:v", "-map", "[a]",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(interview)],
        check=True,
    )

    # 1) 测试 SRT 字幕解析（含说话人前缀）
    srt = "1\n00:00:00,200 --> 00:00:02,400\n主持人：第一段核心观点。\n\n2\n00:00:04,100 --> 00:00:06,900\n嘉宾：第二段实证拆解。\n"
    parsed = transcript_index.parse_subtitles(srt)
    assert len(parsed) == 2
    assert parsed[0]["speaker"] == "主持人" and parsed[0]["text"] == "第一段核心观点。"
    assert parsed[1]["speaker"] == "嘉宾" and parsed[1]["start"] == 4.1

    # 2) 通过真实 media-bin API 上传视频并检测静音停顿切片
    client = TestClient(api.app)
    bid = client.post("/api/media-bins").json()["bin_id"]
    up = client.post(f"/api/media-bins/{bid}?name=interview.mp4",
                     content=interview.read_bytes(),
                     headers={"Content-Type": "application/octet-stream"})
    assert up.status_code == 201
    uploaded_name = up.json()["file"]

    seg_silence = client.post(f"/api/media-bins/{bid}/segments", json={"subtitle_text": ""}).json()
    assert len(seg_silence["items"]) == 1
    assert seg_silence["items"][0]["source"] == "silence"
    assert len(seg_silence["items"][0]["segments"]) >= 2

    # 3) 传入粘贴的 SRT 字幕，优先级高于停顿检测
    seg_srt = client.post(f"/api/media-bins/{bid}/segments", json={"subtitle_text": srt}).json()
    assert seg_srt["items"][0]["source"] == "srt"
    assert [s["speaker"] for s in seg_srt["items"][0]["segments"]] == ["主持人", "嘉宾"]

    # 4) 从同一长视频拆出 2 段精确入出点并导出为 16:9 横屏成片
    out_dir = tmp_path / "mat_out"
    brief = EditBrief(title="访谈双段拆条", beats=[
        Beat(query="第一段", caption="第一段核心观点", seconds=2.2, source_file=uploaded_name, start_s=0.2, end_s=2.4),
        Beat(query="第二段", caption="第二段实证拆解", seconds=2.8, source_file=uploaded_name, start_s=4.1, end_s=6.9),
    ])
    rep = edit_material(
        brief, out_dir, local=tmp_path / "_uploads" / bid, own=True, commons=False,
        width=864, height=480, audio_mode="original",
    )
    assert rep["qc"] == "PASS" and rep["shots"] == 2
    edl = json.loads((out_dir / "edl.json").read_text("utf-8"))
    assert [row["start_in_source"] for row in edl["timeline"]] == [0.2, 4.1]
    assert [row["end_in_source"] for row in edl["timeline"]] == [2.4, 6.9]
    dims = subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
         "-of", "csv=p=0", str(out_dir / "material-edit.mp4")], text=True,
    ).strip()
    assert dims == "864,480"


def test_studio_workbench_ux_elements_present():
    """验证工作台 UX 升级：默认折叠推理诊断、新建空白项目、历史筛选、无窄屏倒序、选段与画幅预设。"""
    from fastapi.testclient import TestClient
    import storyvision.api.app as web_app

    client = TestClient(web_app.app)
    assert client.get("/").status_code == 200
    # Archived HTML remains a regression fixture. Its URL now leads to the React app.
    assert client.get("/legacy", follow_redirects=False).headers["location"] == "/materials"
    html = (Path(__file__).resolve().parents[1] / "src/storyvision/api/static/studio.html").read_text("utf-8")
    assert 'id="new-project"' in html
    assert 'id="history-filter"' in html
    assert 'id="inf-summary"' in html
    assert 'id="inf-details"' in html
    assert 'id="edit-aspect"' in html
    assert 'id="edit-analyze-segs"' in html
    css = client.get("/studio.css").text
    assert ".inspector{order:-1}" not in css
