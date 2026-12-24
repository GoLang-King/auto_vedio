"""测试：流水线关键镜头渲染接线（首帧透传 + 预算 + 错误不中断）。"""

import json
import sqlite3
from pathlib import Path

import pytest

from storyvision.core.pipeline.novel2video import (
    PipelineOptions,
    PipelineReport,
    _render_request,
)
from storyvision.core.shot_manager.shot import ShotCard


@pytest.fixture
def card() -> ShotCard:
    return ShotCard(
        shot_id="S01", plot_basis="原文", framing="全景",
        action="推门", duration_s=3.0, is_key_shot=True,
    )


def test_render_request_uses_card_ref_over_placeholder(card, tmp_path):
    opts = PipelineOptions(out_dir=tmp_path)
    req = _render_request(card, opts, {
        "placeholder_frame": str(tmp_path / "nope.png"),
    })
    assert req.first_frame is None
    assert req.last_frame is None


def test_render_request_ignores_placeholder_condition(card, tmp_path):
    ph = tmp_path / "S01_frame.png"
    ph.write_bytes(b"x")
    opts = PipelineOptions(out_dir=tmp_path)
    req = _render_request(card, opts, {"placeholder_frame": str(ph)})
    assert req.first_frame is None


def test_render_request_card_ref_wins(card, tmp_path):
    card.first_frame_ref = "/tmp/card.png"
    ph = tmp_path / "S01_frame.png"
    ph.write_bytes(b"x")
    opts = PipelineOptions(out_dir=tmp_path)
    req = _render_request(card, opts, {"placeholder_frame": str(ph)})
    assert req.first_frame == Path("/tmp/card.png")


def test_pipeline_options_from_config_reads_yaml(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "storyvision.yaml").write_text(
        "video:\n  default_backend: wan\n  size: 720p\n"
        "storage:\n  db: custom.db\n  artifacts: ./art\n",
        encoding="utf-8",
    )
    opts = PipelineOptions.from_config()
    assert opts.video_backend == "wan"
    assert opts.size == "720p"
    assert opts.db == "custom.db"
    assert opts.out_dir == Path("./art")


def test_pipeline_options_from_config_env_overrides_yaml(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "storyvision.yaml").write_text("video:\n  default_backend: wan\n")
    monkeypatch.setenv("STORYVISION_VIDEO__DEFAULT_BACKEND", "tela")
    opts = PipelineOptions.from_config()
    assert opts.video_backend == "tela"


def test_pipeline_options_from_config_explicit_wins(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "storyvision.yaml").write_text("video:\n  default_backend: wan\n")
    opts = PipelineOptions.from_config(video_backend="tela")
    assert opts.video_backend == "tela"


@pytest.fixture
def fake_cards(monkeypatch):
    """替掉 LLM 调用，返回固定镜头单（含 1 个关键镜头）。"""
    from storyvision.core.pipeline import novel2video as nv
    nv.autoload_plugins()

    cards = [
        ShotCard(shot_id="S01", plot_basis="原文一", framing="全景",
                 action="推门", duration_s=3.0, is_key_shot=True),
        ShotCard(shot_id="S02", plot_basis="原文二", framing="特写",
                 action="握钥匙", duration_s=2.0, is_key_shot=False),
    ]
    monkeypatch.setattr(nv, "chapter_to_shot_cards", lambda *a, **k: cards)
    return nv


def _failing_render(self, req):
    from storyvision.core.backends.base import RenderResult
    return RenderResult(shot_id=req.shot.shot_id, backend="tela", error="模拟失败")


def test_render_errors_do_not_abort_chapter(tmp_path, fake_cards, monkeypatch):
    """后端全部失败时，run() 应把错误收进 report.errors 而不是抛出。"""
    nv = fake_cards
    cls = nv.registry.get("video_backend", "tela")
    monkeypatch.setattr(cls, "render", _failing_render)

    opts = PipelineOptions(db=str(tmp_path / "t.db"), out_dir=tmp_path / "out",
                           render_key_shots=True, video_backend="tela")
    report = nv.run("测试章节文本。", title="t", opts=opts)

    assert report.key_shots == 1
    assert any("模拟失败" in e for e in report.errors)
    assert report.preview is None
    assert any("不会用占位片段填充" in e for e in report.errors)


def test_budget_rows_written_on_render(tmp_path, fake_cards, monkeypatch):
    nv = fake_cards
    cls = nv.registry.get("video_backend", "tela")
    monkeypatch.setattr(cls, "render", _failing_render)

    db = tmp_path / "t.db"
    nv.run("测试章节文本。", title="t",
           opts=PipelineOptions(db=str(db), out_dir=tmp_path / "out", render_key_shots=True))

    conn = sqlite3.connect(db)
    n = conn.execute("SELECT COUNT(*) FROM budget").fetchone()[0]
    conn.close()
    assert n == 1  # 只有 S01 是关键镜头


def test_key_shot_status_marked_failed(tmp_path, fake_cards, monkeypatch):
    nv = fake_cards
    cls = nv.registry.get("video_backend", "tela")
    monkeypatch.setattr(cls, "render", _failing_render)

    db = tmp_path / "t.db"
    nv.run("测试章节文本。", title="t",
           opts=PipelineOptions(db=str(db), out_dir=tmp_path / "out", render_key_shots=True))

    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rec = json.loads(conn.execute(
        "SELECT record_json FROM shots WHERE shot_id='S01'").fetchone()["record_json"])
    conn.close()
    assert rec["status"] == "failed"
    assert rec["backend"] == "tela"
