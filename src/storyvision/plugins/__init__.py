"""插件系统：注册表 + 内置插件目录。

新增功能 = 在本目录加一个文件 + @registry.register(kind, name)，核心代码零改动。
"""

from __future__ import annotations

import importlib
import pkgutil
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable


class Registry:
    """按 kind 分组的插件注册表。"""

    def __init__(self) -> None:
        self._plugins: dict[str, dict[str, Any]] = defaultdict(dict)

    def register(self, kind: str, name: str | None = None) -> Callable:
        def deco(cls: Any) -> Any:
            key = name or cls.__name__
            if key in self._plugins[kind]:
                raise ValueError(f"duplicate plugin: {kind}/{key}")
            self._plugins[kind][key] = cls
            return cls

        return deco

    def get(self, kind: str, name: str) -> Any:
        try:
            return self._plugins[kind][name]
        except KeyError:
            known = ", ".join(sorted(self._plugins.get(kind, {}))) or "(none)"
            raise KeyError(f"unknown plugin {kind}/{name}; known: {known}") from None

    def names(self, kind: str) -> list[str]:
        return sorted(self._plugins.get(kind, {}))

    def all(self) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in self._plugins.items()}

    def autoload(self, package_name: str = "storyvision.plugins") -> None:
        """导入 plugins/ 下所有模块，触发 @registry.register 装饰器。

        幂等：重复调用不会因 duplicate plugin 抛错。
        """
        pkg = importlib.import_module(package_name)
        pkg_path = Path(pkg.__file__).parent
        for mod in pkgutil.iter_modules([str(pkg_path)]):
            if mod.name.startswith("_"):
                continue
            if mod.name in sys.modules:
                continue
            importlib.import_module(f"{package_name}.{mod.name}")


registry = Registry()
_AUTOLOADED = False


def autoload_plugins() -> None:
    """生产路径的插件发现入口（惰性 + 幂等）。

    不能在模块级直接 autoload：core/backends/base.py 会 `from storyvision.plugins
    import registry`，插件模块又反向 import base，模块级触发会形成循环导入。
    由核心入口（pipeline / cli）在用到注册表前调用。
    """
    global _AUTOLOADED
    if _AUTOLOADED:
        return
    _AUTOLOADED = True
    registry.autoload()