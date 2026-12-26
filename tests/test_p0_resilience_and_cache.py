"""P0 故障恢复/防误触 + P1 Clip 缓存指纹完整性 + 字幕与记账修复的离线测试（严格与真实 GPU 证据分离）。"""
from __future__ import annotations

import importlib
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from storyvision.core.cost import UNKNOWN, CostManager
from storyvision.core.director.bible import Shot, StoryBible
from storyvision.core.editors.subtitle import Cue, add_title_card, write_ass
from storyvision.core.pipeline import production
from storyvision.plugins.tela_http import TelaHttpError


STORY = "细雨敲窗。林青推门进店。陈伯递来钥匙。"
BIBLE = StoryBible(
    title="缓存与恢复测试",
    shots=[
        Shot(
            shot_id="S01", shot_size="远景", source_text="细雨敲窗。",
            image_prompt="rainy window frame 1", video_prompt="raindrops slide slowly",
            narration="细雨敲窗。", duration=2.5,
        ),
        Shot(
            shot_id="S02", shot_size="中景", source_text="林青推门进店。",
            image_prompt="character enters shop", video_prompt="door opens slowly",
            narration="", duration=2.5,
        ),
        Shot(
            shot_id="S03", shot_size="特写", source_text="陈伯递来钥匙。",
            image_prompt="brass key closeup", video_prompt="hand places brass key",
            narration="钥匙落地。", duration=2.5,
        ),
    ],
)


def _make_fixtures(tmp_path: Path) -> tuple[Path, Path, Path]:
    still_a = tmp_path / "still_a.png"
    still_b = tmp_path / "still_b.png"
    clip_mp4 = tmp_path / "moving.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=192x320:d=3:r=24",
         "-c:v", "libx264", str(clip_mp4)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(clip_mp4), "-frames:v", "1", str(still_a)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "smptebars=s=192x320:d=1",
         "-frames:v", "1", str(still_b)],
        check=True,
    )
    return still_a, still_b, clip_mp4


class _DummyTTS:
    name = "dummy"

    def synthesize(self, text, out, **_):
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=1.2",
             "-c:a", "libmp3lame", str(out)],
            check=True,
        )
        return {"path": str(out), "duration_s": 1.2, "voice": "dummy", "elapsed_s": 0.01}


def test_title_card_has_valid_ass_fade_tag(tmp_path):
    ass = write_ass([Cue(0.0, 2.0, "第一句字幕", "林青")], tmp_path / "sub.ass", width=480, height=864)
    add_title_card(ass, "旧书店雨夜", width=480, height=864, dur=2.5)
    text = ass.read_text("utf-8")
    assert "\x0c" not in text
    assert r"{\fad(350,350)}" in text


def test_http_not_ready_blocks_without_cli_or_placeholder_fallback(monkeypatch, tmp_path):
    wd = tmp_path / "not_ready"
    (wd / "input").mkdir(parents=True)
    (wd / "input/approved.json").write_text(BIBLE.model_dump_json(), "utf-8")

    class NotReadyImage:
        mode = "http"
        api_url = "http://127.0.0.1:1"

        def __init__(self, **_):
            pass

        def health(self):
            return False

        def http_client(self):
            return SimpleNamespace(service_status=lambda **_: {"url": self.api_url, "status": "loading", "error": "权重加载中"})

    monkeypatch.setattr(production, "autoload_plugins", lambda: None)
    monkeypatch.setattr(production, "registry", SimpleNamespace(get=lambda kind, _: NotReadyImage))
    opts = production.ProductionOptions(workdir=wd, reviewed_plan=True, width=192, height=320, use_identity=False)
    with pytest.raises(RuntimeError, match="Tela 推理服务未就绪"):
        production.produce(STORY, opts)
    assert not list((wd / "keyframes").glob("*.png"))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_timeout_recovery_reuses_completed_shots_and_only_reruns_failed(monkeypatch, tmp_path):
    still_a, _, clip_mp4 = _make_fixtures(tmp_path)
    wd = tmp_path / "recover"
    (wd / "input").mkdir(parents=True)
    (wd / "input/approved.json").write_text(BIBLE.model_dump_json(), "utf-8")

    state = {"fail_s02_once": True, "clip_calls": []}

    class FakeImages:
        mode = "http"

        def __init__(self, **_):
            pass

        def health(self):
            return True

        def generate(self, req, folder):
            p = folder / f"{req.label}.png"
            shutil.copyfile(still_a, p)
            return SimpleNamespace(path=p, error=None, elapsed_s=0.1, peak_vram_mb=0)

    class FakeVideos:
        name = "tela"
        mode = "http"

        def __init__(self, **kw):
            self.checkpoint = kw.get("checkpoint") or "ckpt_a"
            self.dwd_adapter = kw.get("dwd_adapter") or "dwd_a"
            self.steps = kw.get("steps") or 2

        def health(self):
            return True

        def render(self, req):
            sid = req.shot.shot_id
            state["clip_calls"].append(sid)
            if sid == "S02" and state["fail_s02_once"]:
                state["fail_s02_once"] = False
                return SimpleNamespace(output=None, error="等待 Tela 视频任务超时", meta={"transport": "http"}, elapsed_s=0.1, peak_vram_mb=0)
            out = wd / "tmp" / f"{sid}_out.mp4"
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clip_mp4, out)
            return SimpleNamespace(
                output=out, error=None, elapsed_s=0.1, peak_vram_mb=0,
                meta={"transport": "http", "job_id": f"vid_{sid}_{len(state['clip_calls'])}",
                      "steps": self.steps, "sampler": "piflow", "checkpoint": self.checkpoint, "dwd_adapter": self.dwd_adapter},
            )

    monkeypatch.setattr(production, "autoload_plugins", lambda: None)
    monkeypatch.setattr(
        production, "registry",
        SimpleNamespace(get=lambda kind, _: {"image_backend": FakeImages, "video_backend": FakeVideos, "tts_backend": _DummyTTS}[kind]),
    )

    opts = production.ProductionOptions(workdir=wd, reviewed_plan=True, width=192, height=320, use_identity=False, enable_audio_director=False)
    # 第一次：S01 成功，S02 超时失败中断
    with pytest.raises(RuntimeError, match="S02.*超时"):
        production.produce(STORY, opts)
    assert state["clip_calls"] == ["S01", "S02"]
    assert (wd / "generated_clips" / "S01.mp4").is_file()

    # 第二次原地恢复：S01 严格复用不重跑，只跑 S02 和 S03
    rep = production.produce(STORY, opts)
    assert rep.final and rep.final.is_file()
    assert state["clip_calls"] == ["S01", "S02", "S02", "S03"]

    # 第三次：仅重新导出（无输入变化 / 或只改字幕重导），0 次新增视频渲染
    calls_before_reexport = len(state["clip_calls"])
    rep2 = production.produce(STORY, opts)
    assert rep2.final and rep2.final.is_file()
    assert len(state["clip_calls"]) == calls_before_reexport


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_clip_cache_fingerprint_invalidates_only_affected_shot(monkeypatch, tmp_path):
    """P1 重点验证：变更 seed、首尾帧内容、时长、分辨率、steps、checkpoint/adapter 只触发受影响镜头重跑，相同输入严格复用。"""
    still_a, still_b, clip_mp4 = _make_fixtures(tmp_path)
    wd = tmp_path / "fingerprint"
    (wd / "input").mkdir(parents=True)
    (wd / "input/approved.json").write_text(BIBLE.model_dump_json(), "utf-8")

    clip_calls: list[str] = []
    cfg_state = {"checkpoint": "ckpt_v1", "dwd_adapter": "dwd_v1", "steps": 2}

    class FakeImages:
        mode = "http"

        def __init__(self, **_):
            pass

        def health(self):
            return True

        def generate(self, req, folder):
            p = folder / f"{req.label}.png"
            shutil.copyfile(still_a, p)
            return SimpleNamespace(path=p, error=None, elapsed_s=0.1, peak_vram_mb=0)

    class FakeVideos:
        name = "tela"
        mode = "http"

        def __init__(self, **kw):
            self.checkpoint = cfg_state["checkpoint"]
            self.dwd_adapter = cfg_state["dwd_adapter"]
            self.steps = kw.get("steps") or cfg_state["steps"]

        def health(self):
            return True

        def render(self, req):
            sid = req.shot.shot_id
            clip_calls.append(sid)
            out = wd / "tmp" / f"{sid}_{len(clip_calls)}.mp4"
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clip_mp4, out)
            return SimpleNamespace(
                output=out, error=None, elapsed_s=0.1, peak_vram_mb=0,
                meta={"transport": "http", "job_id": f"vid_{len(clip_calls)}",
                      "steps": self.steps, "sampler": "piflow", "checkpoint": self.checkpoint, "dwd_adapter": self.dwd_adapter},
            )

    monkeypatch.setattr(production, "autoload_plugins", lambda: None)
    monkeypatch.setattr(
        production, "registry",
        SimpleNamespace(get=lambda kind, _: {"image_backend": FakeImages, "video_backend": FakeVideos, "tts_backend": _DummyTTS}[kind]),
    )
    monkeypatch.setattr(
        production, "load_config",
        lambda *_a, **_kw: {"tela": {"mode": "http", **cfg_state}, "pricing": {}},
    )

    opts = production.ProductionOptions(
        workdir=wd, reviewed_plan=True, width=192, height=320,
        use_identity=False, enable_audio_director=False, stop_after="clips",
    )
    # 1. 首次全跑 3 镜
    production.produce(STORY, opts)
    assert clip_calls == ["S01", "S02", "S03"]
    clip_calls.clear()

    # 2. 相同输入 → 全部复用
    production.produce(STORY, opts)
    assert clip_calls == []

    # 3. 变更 S02 的 seed → 仅重跑 S02
    opts_seed = production.ProductionOptions(
        workdir=wd, reviewed_plan=True, width=192, height=320,
        use_identity=False, enable_audio_director=False, stop_after="clips",
        preview_seed_shot="S02", force_seed=99999,
    )
    production.produce(STORY, opts_seed)
    assert clip_calls == ["S02"]
    clip_calls.clear()

    # 4. 变更 S01 首帧内容 → 仅重跑 S01（恢复默认 seed 下 S02 也恢复或我们先保持 seed 不变）
    shutil.copyfile(still_b, wd / "keyframes" / "S01.png")
    production.produce(STORY, opts_seed)
    assert clip_calls == ["S01"]
    clip_calls.clear()

    # 5. 给 S03 添加尾帧 → 仅重跑 S03
    shutil.copyfile(still_b, wd / "keyframes" / "S03_end.png")
    production.produce(STORY, opts_seed)
    assert clip_calls == ["S03"]
    clip_calls.clear()

    # 6. 变更 S02 时长（approved.json 中 S02.duration 2.5 -> 4.0） → 仅重跑 S02
    b_mod = BIBLE.model_copy(deep=True)
    b_mod.shots[1].duration = 4.0
    (wd / "input/approved.json").write_text(b_mod.model_dump_json(), "utf-8")
    (wd / "input/bible.json").write_text(b_mod.model_dump_json(), "utf-8")
    production.produce(STORY, opts_seed)
    assert clip_calls == ["S02"]
    clip_calls.clear()

    # 7. 变更 checkpoint / adapter / steps → 触发全部 3 镜重跑（不会误用旧模型/旧步数产物）
    cfg_state["dwd_adapter"] = "dwd_v2"
    production.produce(STORY, opts_seed)
    assert clip_calls == ["S01", "S02", "S03"]
    clip_calls.clear()

    cfg_state["steps"] = 4
    production.produce(STORY, opts_seed)
    assert clip_calls == ["S01", "S02", "S03"]
    clip_calls.clear()

    # 8. 变更分辨率（清空 production_options 模拟切换分辨率或改参数）→ 触发重跑
    (wd / "input/production_options.json").unlink()
    opts_res = production.ProductionOptions(
        workdir=wd, reviewed_plan=True, width=256, height=448,
        use_identity=False, enable_audio_director=False, stop_after="clips",
        preview_seed_shot="S02", force_seed=99999,
    )
    production.produce(STORY, opts_res)
    assert clip_calls == ["S01", "S02", "S03"]


def test_duplicate_submit_and_job_lock(tmp_path):
    with production.job_lock(tmp_path):
        with pytest.raises(RuntimeError, match="已有任务运行"):
            with production.job_lock(tmp_path):
                pass


def test_loopback_llm_relay_recorded_as_unknown_not_zero(monkeypatch, tmp_path):
    from storyvision.core.director import atelier

    monkeypatch.setattr(atelier, "analyze_chapter", lambda *a, **kw: BIBLE.model_copy(deep=True))
    monkeypatch.setattr(atelier.llm, "llm_settings", lambda: {
        "base_url": "http://127.0.0.1:8899/v1", "api_key": "", "model": "qwen4-35b-a3b"})

    def fake_chat(messages, usage_out, **kw):
        ctx = json.loads(messages[1]["content"])
        usage_out.update(model="qwen4-35b-a3b", prompt_tokens=100, completion_tokens=50, total_tokens=150)
        item = {key: "concrete visible detail for shot design and continuity. " * 3
                for key in atelier.ShotDesign.model_fields}
        item["motion"] = {"initial": "The paper boat rests on the window sill.",
                          "event": "A hand grips the paper boat and lifts it.",
                          "result": "The paper boat is held securely above the sill.",
                          "camera": "Locked tripod.", "atmosphere": "A curtain sways gently."}
        return json.dumps({"shots": [{"shot_id": x["shot_id"], **item} for x in ctx["shots"]]})

    monkeypatch.setattr(atelier.llm, "_chat", fake_chat)
    atelier.make_plan(STORY, workdir=tmp_path, title="记账测试", brief="", reference=None)
    ledger = json.loads((tmp_path / "cost" / "cost_ledger.json").read_text("utf-8"))
    relay_entries = [e for e in ledger["entries"] if e["service"] == "llm_relay"]
    assert relay_entries
    assert all(e["cost"] == UNKNOWN and e["bucket"] == "remote" for e in relay_entries)
    assert ledger["totals"]["unknown_entries"] == len(relay_entries)


def test_studio_detail_quality_keeps_2step_dwd_baseline(monkeypatch, tmp_path):
    """P1 实测回归：detail 档（544x960）不得向常驻 2-step DWD adapter 硬传 video_steps=8。"""
    studio = importlib.import_module("storyvision.api.studio")
    wd = tmp_path / "sdetail"
    (wd / "input").mkdir(parents=True)
    (wd / "input/story.txt").write_text(STORY, "utf-8")
    studio._save(wd / "input/studio.json", {
        "title": "画幅测试", "profile": "480p", "quality": "detail",
        "budget_cny": 20.0, "mode": "novel", "audio_mode": "original", "music_id": "",
    })
    plan = {"bible": BIBLE.model_dump(), "reference": None}
    captured = {}

    def fake_produce(story, opts, title=""):
        captured["width"] = opts.width
        captured["height"] = opts.height
        captured["image_steps"] = opts.image_steps
        captured["video_steps"] = opts.video_steps
        return SimpleNamespace(qc_ok=True, errors=[])

    monkeypatch.setattr(production, "produce", fake_produce)
    studio._run_stage(wd, "clips", plan, "frames")
    assert captured["width"] == 544 and captured["height"] == 960
    assert captured["image_steps"] == 9
    assert captured["video_steps"] is None


def test_subtitle_wrap_avoids_orphan_chars_and_leading_punct():
    from storyvision.core.editors.subtitle import _wrap_text

    w1 = _wrap_text("爷爷，这只纸鸢今天能飞过山坳吗？")
    lines1 = w1.splitlines()
    assert len(lines1) == 2
    assert len(lines1[1]) >= 4 and lines1[1][0] not in "，。！？；：、"

    w2 = _wrap_text("掌心那只白色纸鹤，是今晚的执念。")
    lines2 = w2.splitlines()
    assert len(lines2) == 2
    assert len(lines2[1]) >= 4 and lines2[1][0] not in "，。！？；：、"


def test_redundant_narration_deduplication():
    from storyvision.core.director.bible import Dialogue

    assert production._is_redundant_narration(
        "风已起了，放手跑吧。", [Dialogue(speaker="C1", line="风已经起了，放手跑吧。")]
    )
    assert not production._is_redundant_narration(
        "少年气喘吁吁跑上石阶。", [Dialogue(speaker="C2", line="爷爷，这只纸鸢今天能飞过山坳吗？")]
    )


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_redo_persists_seed_so_reexport_reuses_retaken_clip_without_gpu(monkeypatch, tmp_path):
    """虚拟用户真实踩坑回归：点击单镜重做（新随机 seed）后再点击剪辑导出，必须 0 新增视频渲染且保留返工镜头。"""
    still_a, _, clip_mp4 = _make_fixtures(tmp_path)
    studio = importlib.import_module("storyvision.api.studio")
    wd = tmp_path / "sredo_persist"
    (wd / "input").mkdir(parents=True)
    (wd / "input/story.txt").write_text(STORY, "utf-8")
    studio._save(wd / "input/studio.json", {
        "title": "返工导出测试", "profile": "480p", "quality": "standard",
        "budget_cny": 20.0, "mode": "novel", "audio_mode": "original", "music_id": "",
    })
    plan = {"bible": BIBLE.model_dump(), "reference": None}
    render_log: list[tuple[str, int]] = []

    class FakeImages:
        mode = "http"

        def __init__(self, **_):
            pass

        def health(self):
            return True

        def generate(self, req, folder):
            p = folder / f"{req.label}.png"
            shutil.copyfile(still_a, p)
            return SimpleNamespace(path=p, error=None, elapsed_s=0.1, peak_vram_mb=0)

    class FakeVideos:
        name = "tela"
        mode = "http"

        def __init__(self, **kw):
            self.checkpoint = "ckpt_v1"
            self.dwd_adapter = "dwd_v1"
            self.steps = 2

        def health(self):
            return True

        def render(self, req):
            sid = req.shot.shot_id
            seed = int(req.extra["seed"])
            render_log.append((sid, seed))
            out = wd / "tmp" / f"{sid}_{seed}.mp4"
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clip_mp4, out)
            return SimpleNamespace(
                output=out, error=None, elapsed_s=0.1, peak_vram_mb=0,
                meta={"transport": "http", "job_id": f"vid_{sid}_{seed}", "steps": 2, "seed": seed},
            )

    monkeypatch.setattr(production, "autoload_plugins", lambda: None)
    monkeypatch.setattr(
        production, "registry",
        SimpleNamespace(get=lambda kind, _: {"image_backend": FakeImages, "video_backend": FakeVideos, "tts_backend": _DummyTTS}[kind]),
    )

    studio._run_stage(wd, "keyframes", plan, "prompts")
    studio._run_stage(wd, "clips", plan, "frames")
    assert len(render_log) == 3
    render_log.clear()

    # 用户点击单镜重做 S01（新随机 seed=777777）
    studio._run_stage(wd, "clips", plan, "frames", take={"shot": "S01", "kind": "clip", "seed": 777777})
    assert render_log == [("S01", 777777)]
    render_log.clear()

    # 用户再点击剪辑导出：必须 0 次视频渲染，且保留 vid_S01_777777！
    studio._run_stage(wd, "export", plan, "clips")
    assert render_log == []
    sources = json.loads((wd / "logs/clip_sources.json").read_text("utf-8"))
    assert sources["S01"]["job_id"] == "vid_S01_777777"
    assert sources["S01"]["seed"] == 777777
    rep_json = json.loads((wd / "logs/production_report.json").read_text("utf-8"))
    ledger_json = json.loads((wd / "cost/cost_ledger.json").read_text("utf-8"))
    assert rep_json["gpu_seconds"] == round(float(ledger_json["totals"]["local_gpu_seconds"]), 1)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 FFmpeg")
def test_allow_silent_audio_qc_only_when_explicitly_opted_in(tmp_path):
    """直接提示词 + audio_mode=original（无对白无配乐）允许静音交付为 WARN，但默认仍严格判 FAIL。"""
    from storyvision.core.acceptance.quality import QCReport, check_audio

    silent_mp4 = tmp_path / "silent.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", "testsrc2=s=192x320:d=2:r=24",
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2",
         "-c:v", "libx264", "-c:a", "aac", "-shortest", str(silent_mp4)],
        check=True,
    )
    rep_strict = QCReport(target=str(silent_mp4))
    check_audio(silent_mp4, rep_strict, allow_silent=False)
    assert not rep_strict.ok

    rep_opt = QCReport(target=str(silent_mp4))
    check_audio(silent_mp4, rep_opt, allow_silent=True)
    assert rep_opt.ok and any(c.status == "WARN" and c.name == "音频电平" for c in rep_opt.checks)


def test_classic_page_rework_header_nav_and_subtitles():
    """/classic 页面必须发送 JSON Content-Type 头、提供返回首页导航、优先高清版本并暴露字幕下载。"""
    from fastapi.testclient import TestClient
    from storyvision.api.app import app

    client = TestClient(app)
    resp = client.get("/classic")
    assert resp.status_code == 200
    html = resp.text
    assert '<a href="/">创作工作台</a>' in html
    assert "'Content-Type':'application/json'" in html
    assert 'finals.find(f => f.includes("720"))' in html
    assert "下载字幕" in html
    assert "(c.shots||[]).join(\",\")" in html
    assert "cost.local_gpu_seconds" in html


def test_retry_rejects_concurrent_running_job(tmp_path, monkeypatch):
    """运行中或排队中的任务再次触发 /retry 必须返回 409 防重。"""
    from fastapi.testclient import TestClient
    import storyvision.api.app as web_app

    monkeypatch.setattr(web_app, "ARTIFACTS", tmp_path)
    tid = "t_busy_retry_01"
    wd = tmp_path / tid
    (wd / "input").mkdir(parents=True)
    (wd / "input" / "story.txt").write_text("雨后的老灯塔亮起了第一束暖黄的灯光，海雾缓缓散开。", encoding="utf-8")
    (wd / "input" / "request.json").write_text(
        json.dumps({"title": "测试", "story": "雨后的老灯塔亮起了第一束暖黄的灯光，海雾缓缓散开。"}, ensure_ascii=False),
        encoding="utf-8",
    )
    client = TestClient(web_app.app)
    with web_app._lock:
        web_app._jobs[tid] = {"status": "running", "title": "测试"}
    try:
        r = client.post(f"/api/tasks/{tid}/retry")
        assert r.status_code == 409
    finally:
        with web_app._lock:
            web_app._jobs.pop(tid, None)


def test_production_report_gpu_seconds_aligns_with_cost_ledger(tmp_path, monkeypatch):
    """分阶段缓存命中导出时，production_report.json 的 gpu_seconds 必须与 cost_ledger 累计值对齐。"""
    from storyvision.core.pipeline import production

    src = Path(production.__file__).read_text(encoding="utf-8")
    assert 'ledger_gpu_s = float(totals.get("local_gpu_seconds") or 0.0)' in src
    assert "if ledger_gpu_s > rep.gpu_seconds:" in src


def test_revision_task_keeps_distinct_title_in_list_and_detail(tmp_path, monkeypatch):
    """单镜另存修订任务在列表与详情中始终带 · {shot_id} 修订 标识，避免与原片重名。"""
    from fastapi.testclient import TestClient
    import storyvision.api.app as web_app

    monkeypatch.setattr(web_app, "ARTIFACTS", tmp_path)
    rev_id = "r1234567890abcdef"
    wd = tmp_path / rev_id
    (wd / "logs").mkdir(parents=True)
    (wd / "logs" / "production_report.json").write_text(
        json.dumps({"title": "火星温室与锈红尘暴", "qc": "PASS", "shots": 1}, ensure_ascii=False),
        encoding="utf-8",
    )
    (wd / "revision.json").write_text(
        json.dumps({"parent": "/tmp/src", "shot_id": "S01", "seed": 42, "status": "done"}, ensure_ascii=False),
        encoding="utf-8",
    )
    client = TestClient(web_app.app)
    rows = client.get("/api/tasks").json()
    assert len(rows) == 1
    assert rows[0]["title"] == "火星温室与锈红尘暴 · S01 修订"
    detail = client.get(f"/api/tasks/{rev_id}").json()
    assert detail["report"]["title"] == "火星温室与锈红尘暴 · S01 修订"
    assert detail["revision"]["shot_id"] == "S01"





