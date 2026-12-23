"""StoryVision V11.4 模块化单体领域边界与可替换 Provider 抽象。

明确划分 15 个核心业务领域，并通过依赖倒置（Protocol + Registry）隔离模型、
爬虫、配乐、超分、质量评估与代理实现，避免未来替换引擎时大范围重构。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

DOMAINS: tuple[str, ...] = (
    "projects",
    "sessions",
    "director",
    "narrative",
    "storyboard",
    "prompts",
    "skills",
    "assets",
    "search",
    "music",
    "generation",
    "editing",
    "quality",
    "rendering",
    "workers",
)

DOMAIN_BOUNDARIES: dict[str, dict[str, Any]] = {
    "projects": {"owner": "storyvision.api.production", "responsibility": "项目生命周期、元数据与历史持久化"},
    "sessions": {"owner": "storyvision.domains.sessions", "responsibility": "三工作台会话隔离、重新开始与 SSE 事件流"},
    "director": {"owner": "storyvision.core.director", "responsibility": "导演总体规划、参考拆解与视觉规范编译"},
    "narrative": {"owner": "storyvision.core.director.bible", "responsibility": "小说文本解析、故事结构与人物/场景设定"},
    "storyboard": {"owner": "storyvision.core.director.local_storyboard", "responsibility": "正/反向分镜、0.1s 切点复核与时间轴校验"},
    "prompts": {"owner": "storyvision.prompts.engine", "responsibility": "分层 Prompt Engine、版本对比、撤销重做与帧级规划"},
    "skills": {"owner": "storyvision.skills.registry", "responsibility": "23 类专业影视 Skill Registry 动态路由与校验"},
    "assets": {"owner": "storyvision.core.director.asset_registry", "responsibility": "全局视觉资产注册中心与跨镜头引用绑定"},
    "search": {"owner": "storyvision.adapters.resilience", "responsibility": "多源开放素材检索、主备切换与降级"},
    "music": {"owner": "storyvision.adapters.crawlers.music", "responsibility": "开放配乐/音效搜索与音频混音路由"},
    "generation": {"owner": "storyvision.plugins.video_tela", "responsibility": "SDXL/Tela/Ref2VA 图像与视频生成 Provider"},
    "editing": {"owner": "storyvision.core.editors.assemble", "responsibility": "多镜头剪辑合成、字幕与音画同步"},
    "quality": {"owner": "storyvision.visual_quality.evaluator", "responsibility": "客观技术指标、代理指标与视觉质量评估"},
    "rendering": {"owner": "storyvision.visual_quality.pipeline_4k", "responsibility": "分块超分、色彩管理、4K 断点续渲染与编码"},
    "workers": {"owner": "storyvision.core.taskstore", "responsibility": "持久化任务队列、GPU 锁调度与后台执行器"},
}


@runtime_checkable
class VideoGenerationProvider(Protocol):
    name: str
    def health(self) -> bool: ...
    def render(self, request: Any) -> Any: ...


@runtime_checkable
class ImageGenerationProvider(Protocol):
    name: str
    def health(self) -> bool: ...
    def generate(self, prompt: str, **kwargs: Any) -> Any: ...


@runtime_checkable
class DirectorLLMProvider(Protocol):
    name: str
    def health(self) -> bool: ...
    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> str: ...


@runtime_checkable
class MediaSearchProvider(Protocol):
    name: str
    kind: str  # image | video | music | sfx
    def search(self, query: str, *, limit: int = 10, proxy: str | None = None) -> list[dict[str, Any]]: ...


@runtime_checkable
class UpscaleProvider(Protocol):
    name: str
    def upscale(self, input_path: str, output_path: str, **kwargs: Any) -> dict[str, Any]: ...


@runtime_checkable
class QualityEvaluatorProvider(Protocol):
    name: str
    def evaluate(self, video_path: str, **kwargs: Any) -> dict[str, Any]: ...


@dataclass
class ProviderDescriptor:
    category: str
    name: str
    factory: Callable[..., Any]
    priority: int = 100
    capabilities: dict[str, Any] = field(default_factory=dict)
    fallback_only: bool = False


class DomainProviderRegistry:
    """统一可替换 Provider 注册中心。"""

    def __init__(self) -> None:
        self._items: dict[str, dict[str, ProviderDescriptor]] = {}

    def register(
        self,
        category: str,
        name: str,
        factory: Callable[..., Any],
        *,
        priority: int = 100,
        capabilities: dict[str, Any] | None = None,
        fallback_only: bool = False,
    ) -> None:
        self._items.setdefault(category, {})[name] = ProviderDescriptor(
            category=category,
            name=name,
            factory=factory,
            priority=priority,
            capabilities=dict(capabilities or {}),
            fallback_only=fallback_only,
        )

    def list_providers(self, category: str | None = None) -> list[dict[str, Any]]:
        categories = [category] if category else sorted(self._items.keys())
        out: list[dict[str, Any]] = []
        for cat in categories:
            entries = sorted(self._items.get(cat, {}).values(), key=lambda x: (x.priority, x.name))
            for item in entries:
                out.append({
                    "category": item.category,
                    "name": item.name,
                    "priority": item.priority,
                    "fallback_only": item.fallback_only,
                    "capabilities": item.capabilities,
                })
        return out

    def get(self, category: str, name: str) -> ProviderDescriptor | None:
        return self._items.get(category, {}).get(name)

    def resolve_chain(self, category: str) -> list[ProviderDescriptor]:
        entries = list(self._items.get(category, {}).values())
        return sorted(entries, key=lambda x: (x.fallback_only, x.priority, x.name))


GLOBAL_PROVIDERS = DomainProviderRegistry()


def architecture_manifest() -> dict[str, Any]:
    return {
        "version": "V11.4",
        "architecture": "modular-monolith",
        "domain_count": len(DOMAINS),
        "domains": [
            {"name": d, **DOMAIN_BOUNDARIES[d]} for d in DOMAINS
        ],
        "providers": GLOBAL_PROVIDERS.list_providers(),
    }
