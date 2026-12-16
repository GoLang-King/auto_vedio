"""测试：TelaBackend 命令拼装与 checkpoint/adapter 解析（对齐 tela 0.5.21 实测参数表）。"""

from pathlib import Path

import pytest

from storyvision.core.backends.base import RenderRequest
from storyvision.core.shot_manager.shot import ShotCard
from storyvision.plugins.video_tela import (
    TelaBackend,
    frames_for_duration,
    resolve_checkpoint,
    resolve_dwd_adapter,
)


@pytest.fixture
def card() -> ShotCard:
    return ShotCard(
        shot_id="s01", plot_basis="原文片段", framing="中景",
        action="站着→转身→坐下", duration_s=3.0, narration="", is_key_shot=True,
    )


@pytest.fixture
def req(card) -> RenderRequest:
    return RenderRequest(
        shot=card, size="480p", aspect="9:16", duration_s=3.0,
        first_frame=Path("/tmp/ff.png"), last_frame=Path("/tmp/lf.png"),
    )


def test_frames_snaps_to_17k_plus_5():
    assert frames_for_duration(3.0) == 73      # 72 帧 → 向上取整到 17*4+5
    assert frames_for_duration(1.0) == 39      # 24 帧 → 17*2+5
    assert frames_for_duration(5.0) == 124     # 120 帧 → 17*7+5
    assert frames_for_duration(0.1) == 5       # 下限 5 帧


def test_build_cmd_uses_real_tela_flags(req, tmp_path):
    b = TelaBackend(tela_bin="tela", checkpoint="ckpt.safetensors", dwd_adapter="")
    cmd = b._build_cmd(req, tmp_path / "out.mp4")

    # 旧实现的非法参数必须消失
    assert "--duration" not in cmd
    assert "--out" not in cmd
    assert "--models-dir" not in cmd

    # tela 0.5.21 真实标志位（本机安装后首项可能是 ~/.local/bin/tela 绝对路径）
    assert Path(cmd[0]).name == "tela" and cmd[1] == "render"
    assert "-o" in cmd
    assert "--frames" in cmd
    assert "--width" in cmd and "--height" in cmd
    assert cmd[cmd.index("--width") + 1] == "480"
    assert cmd[cmd.index("--height") + 1] == "864"
    assert cmd[cmd.index("--frames") + 1] == "73"
    # DWD 路线硬约束：cfg 必须 1.0
    assert cmd[cmd.index("--cfg") + 1] == "1.0"
    assert cmd[cmd.index("--sampler") + 1] == "piflow"
    # 首尾帧透传
    assert "--first-frame" in cmd and "--last-frame" in cmd


def test_build_cmd_mounts_dwd_adapter(req, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "storyvision.plugins.video_tela.resolve_dwd_adapter", lambda *a, **k: "/m/dwd_adapters/pi.safetensors"
    )
    b = TelaBackend(dwd_adapter="pi_h3_1_5_2step")
    cmd = b._build_cmd(req, tmp_path / "out.mp4")
    assert cmd[cmd.index("--dwd-adapter") + 1] == "/m/dwd_adapters/pi.safetensors"
    assert cmd[cmd.index("--lora") + 1] == "none"


def test_build_cmd_without_adapter_omits_flag(req, tmp_path, monkeypatch):
    monkeypatch.setattr("storyvision.plugins.video_tela.resolve_dwd_adapter", lambda *a, **k: None)
    cmd = TelaBackend(dwd_adapter="")._build_cmd(req, tmp_path / "out.mp4")
    assert "--dwd-adapter" not in cmd


def test_resolve_checkpoint_exact_hit(tmp_path):
    root = tmp_path / "diffusion_models"
    root.mkdir()
    (root / "minimax_h3_fl2va_pruned_int8_convrot.safetensors").write_bytes(b"x")
    got = resolve_checkpoint("minimax_h3_fl2va_pruned_int8_convrot.safetensors", tmp_path)
    assert got == "minimax_h3_fl2va_pruned_int8_convrot.safetensors"


def test_resolve_checkpoint_prefix_falls_back_to_real_file(tmp_path):
    root = tmp_path / "diffusion_models"
    root.mkdir()
    (root / "minimax_h3_fl2va_pruned_int8_convrot.safetensors").write_bytes(b"x")
    assert resolve_checkpoint("fl2va", tmp_path) == "minimax_h3_fl2va_pruned_int8_convrot.safetensors"


def test_resolve_checkpoint_unknown_returns_input(tmp_path):
    (tmp_path / "diffusion_models").mkdir()
    assert resolve_checkpoint("nope.safetensors", tmp_path) == "nope.safetensors"


def test_resolve_dwd_adapter_searches_dwd_adapters_and_loras(tmp_path):
    (tmp_path / "loras").mkdir()
    f = tmp_path / "loras" / "pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors"
    f.write_bytes(b"x")
    got = resolve_dwd_adapter("pi_h3_1_5_2step", tmp_path)
    assert got == str(f)


def test_resolve_dwd_adapter_missing_returns_none(tmp_path, monkeypatch):
    (tmp_path / "dwd_adapters").mkdir()
    # 屏蔽真实 ~/.tela/models 兜底，只测入参目录
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "nohome")
    assert resolve_dwd_adapter("pi_h3", tmp_path) is None


def test_size_always_multiple_of_32():
    """tela 硬约束：宽高必须是 32 的正整数倍。"""
    b = TelaBackend()
    for size, aspect in [("480p", "9:16"), ("480p", "16:9"), ("720p", "9:16"), ("720p", "16:9")]:
        w, h = b._size_wh(size, aspect).split("x")
        assert int(w) % 32 == 0 and int(h) % 32 == 0, f"{size}/{aspect} 未对齐 32"


def test_render_rejects_request_without_keyframe(card, tmp_path):
    b = TelaBackend()
    req = RenderRequest(shot=card, first_frame=None, last_frame=None,
                        extra={"out_dir": str(tmp_path)})
    with pytest.raises(ValueError, match="关键帧"):
        b.render(req)