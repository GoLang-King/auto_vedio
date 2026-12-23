"""StoryVision V11.4 领域包入口。"""

from storyvision.domains.contracts import (
    DOMAINS,
    DOMAIN_BOUNDARIES,
    GLOBAL_PROVIDERS,
    DomainProviderRegistry,
    architecture_manifest,
)

__all__ = [
    "DOMAINS",
    "DOMAIN_BOUNDARIES",
    "GLOBAL_PROVIDERS",
    "DomainProviderRegistry",
    "architecture_manifest",
]
