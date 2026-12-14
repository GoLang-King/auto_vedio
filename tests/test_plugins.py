"""测试：插件注册表 + 事件总线 + 配置加载。"""

from storyvision.core.events import bus
from storyvision.core.backends.base import VideoBackend
from storyvision.plugins import registry


def test_backend_plugins_registered():
    registry.autoload()
    assert "tela" in registry.names("video_backend")
    assert "wan" in registry.names("video_backend")
    cls = registry.get("video_backend", "tela")
    assert issubclass(cls, VideoBackend)
    assert cls.supports_first_last_frame is True


def test_event_bus():
    got = []

    @bus.subscribe("shot.accepted")
    def _h(evt):
        got.append(evt)

    bus.emit("shot.accepted", {"shot_id": "s04"})
    assert got == [{"shot_id": "s04"}]


def test_config_defaults():
    from storyvision.core.config import load_config

    cfg = load_config(path="/nonexistent.yaml")
    assert cfg["video"]["default_backend"] == "tela"