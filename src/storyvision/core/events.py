"""事件总线：模块间通过事件解耦，新增消费者不改生产者。

用法::

    from storyvision.core.events import bus

    @bus.subscribe("shot.accepted")
    def on_shot_accepted(evt): ...

    bus.emit("shot.accepted", {"shot_id": "s04", "path": ...})
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Callable]] = defaultdict(list)

    def subscribe(self, event: str) -> Callable:
        def deco(fn: Callable) -> Callable:
            self._subs[event].append(fn)
            return fn

        return deco

    def emit(self, event: str, payload: dict[str, Any] | None = None) -> None:
        payload = payload or {}
        for fn in self._subs.get(event, []):
            fn(payload)

    def events(self) -> list[str]:
        return sorted(self._subs)


bus = EventBus()

# 约定事件名（生产者只管 emit，消费者按需订阅）：
#   shot.keyframe_ready / shot.render_started / shot.candidates / shot.accepted / shot.failed
#   budget.over / qc.technical_fail / qc.content_flag / publish.submitted / publish.published