"""Visual Asset Registry（全局视觉资产注册中心）。

管理贯穿整个影视项目的 9 类视觉资产，实现项目级约束与镜头级约束分离，
支持版本化、SHA256 文件完整性与去重、持久化存储及跨镜头一致性条件解析。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

AssetCategory = Literal[
    "character_identity",
    "character_wardrobe",
    "scene",
    "architecture",
    "prop",
    "natural_environment",
    "color_style",
    "lighting",
    "camera_lens",
]

VALID_CATEGORIES: frozenset[str] = frozenset(
    {
        "character_identity",
        "character_wardrobe",
        "scene",
        "architecture",
        "prop",
        "natural_environment",
        "color_style",
        "lighting",
        "camera_lens",
    }
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class VisualAsset:
    asset_id: str
    category: AssetCategory
    name: str
    description: str = ""
    reference_files: list[str] = field(default_factory=list)
    file_hashes: dict[str, str] = field(default_factory=dict)
    features: dict[str, Any] = field(default_factory=dict)
    prompt_anchor: str = ""
    negative_anchor: str = ""
    control_weight: float = 0.65
    version: int = 1
    scope: Literal["project", "shot"] = "project"
    tags: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VisualAsset":
        return cls(**data)


@dataclass
class ShotConstraintBundle:
    shot_id: str
    asset_ids: list[str]
    prompt_anchors: list[str]
    negative_anchors: list[str]
    primary_reference_image: str | None
    reference_images: list[str]
    control_weight: float
    camera_spec: dict[str, Any]
    lighting_spec: dict[str, Any]
    color_spec: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class VisualAssetRegistry:
    """项目级持久化视觉资产注册中心。"""

    def __init__(self, project_dir: Path, *, project_id: str = ""):
        self.project_dir = Path(project_dir)
        self.project_id = project_id or self.project_dir.name
        self.store_path = self.project_dir / "visual_assets_registry.json"
        self.assets: dict[str, VisualAsset] = {}
        self.shot_bindings: dict[str, list[str]] = {}
        self.project_defaults: list[str] = []
        if self.store_path.is_file():
            self.load()

    def register(
        self,
        *,
        asset_id: str,
        category: AssetCategory,
        name: str,
        description: str = "",
        reference_files: list[str | Path] | None = None,
        features: dict[str, Any] | None = None,
        prompt_anchor: str = "",
        negative_anchor: str = "",
        control_weight: float = 0.65,
        scope: Literal["project", "shot"] = "project",
        tags: list[str] | None = None,
    ) -> VisualAsset:
        if category not in VALID_CATEGORIES:
            raise ValueError(f"无效视觉资产类别: {category}，可选: {sorted(VALID_CATEGORIES)}")
        refs: list[str] = []
        hashes: dict[str, str] = {}
        for rf in reference_files or []:
            p = Path(rf)
            rs = str(p)
            refs.append(rs)
            if p.is_file():
                hashes[rs] = _sha256_file(p)

        now = time.time()
        if asset_id in self.assets:
            prev = self.assets[asset_id]
            ver = prev.version + 1
            created = prev.created_at
        else:
            ver = 1
            created = now

        asset = VisualAsset(
            asset_id=asset_id,
            category=category,
            name=name,
            description=description,
            reference_files=refs,
            file_hashes=hashes,
            features=dict(features or {}),
            prompt_anchor=prompt_anchor,
            negative_anchor=negative_anchor,
            control_weight=float(max(0.0, min(1.0, control_weight))),
            version=ver,
            scope=scope,
            tags=list(tags or []),
            created_at=created,
            updated_at=now,
        )
        self.assets[asset_id] = asset
        if scope == "project" and asset_id not in self.project_defaults:
            self.project_defaults.append(asset_id)
        self.save()
        return asset

    def find_duplicate_by_hash(self, file_path: Path) -> VisualAsset | None:
        if not file_path.is_file():
            return None
        digest = _sha256_file(file_path)
        for asset in self.assets.values():
            if digest in asset.file_hashes.values():
                return asset
        return None

    def bind_to_shot(self, shot_id: str, asset_ids: list[str]) -> list[str]:
        missing = [aid for aid in asset_ids if aid not in self.assets]
        if missing:
            raise KeyError(f"绑定失败，资产 ID 不存在: {missing}")
        ordered = list(dict.fromkeys(asset_ids))
        self.shot_bindings[shot_id] = ordered
        self.save()
        return ordered

    def remove_asset(self, asset_id: str) -> bool:
        if asset_id not in self.assets:
            return False
        del self.assets[asset_id]
        self.project_defaults = [a for a in self.project_defaults if a != asset_id]
        for sid in list(self.shot_bindings):
            self.shot_bindings[sid] = [a for a in self.shot_bindings[sid] if a != asset_id]
        self.save()
        return True

    def list_assets(self, *, category: str | None = None, tag: str | None = None) -> list[VisualAsset]:
        items = list(self.assets.values())
        if category:
            items = [a for a in items if a.category == category]
        if tag:
            items = [a for a in items if tag in a.tags]
        return items

    def resolve_shot_constraints(self, shot_id: str) -> ShotConstraintBundle:
        """合并项目级默认约束与镜头级绑定约束（镜头级覆盖同类别项目级资产）。"""
        shot_ids = self.shot_bindings.get(shot_id, [])
        shot_cats = {self.assets[a].category for a in shot_ids if a in self.assets}
        merged_ids: list[str] = []
        for aid in self.project_defaults:
            if aid in self.assets and self.assets[aid].category not in shot_cats:
                merged_ids.append(aid)
        for aid in shot_ids:
            if aid in self.assets and aid not in merged_ids:
                merged_ids.append(aid)

        prompts: list[str] = []
        negs: list[str] = []
        refs: list[str] = []
        weights: list[float] = []
        camera_spec: dict[str, Any] = {}
        lighting_spec: dict[str, Any] = {}
        color_spec: dict[str, Any] = {}

        for aid in merged_ids:
            a = self.assets[aid]
            if a.prompt_anchor:
                prompts.append(a.prompt_anchor)
            if a.negative_anchor:
                negs.append(a.negative_anchor)
            for rf in a.reference_files:
                if rf not in refs and Path(rf).is_file():
                    refs.append(rf)
                    weights.append(a.control_weight)
            if a.category == "camera_lens":
                camera_spec.update(a.features)
            elif a.category == "lighting":
                lighting_spec.update(a.features)
            elif a.category == "color_style":
                color_spec.update(a.features)

        return ShotConstraintBundle(
            shot_id=shot_id,
            asset_ids=merged_ids,
            prompt_anchors=prompts,
            negative_anchors=negs,
            primary_reference_image=refs[0] if refs else None,
            reference_images=refs,
            control_weight=round(sum(weights) / len(weights), 3) if weights else 0.65,
            camera_spec=camera_spec,
            lighting_spec=lighting_spec,
            color_spec=color_spec,
        )

    def save(self) -> None:
        self.project_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "project_id": self.project_id,
            "updated_at": time.time(),
            "project_defaults": self.project_defaults,
            "shot_bindings": self.shot_bindings,
            "assets": {k: v.to_dict() for k, v in self.assets.items()},
        }
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.store_path)

    def load(self) -> None:
        data = json.loads(self.store_path.read_text(encoding="utf-8"))
        self.project_id = str(data.get("project_id") or self.project_id)
        self.project_defaults = list(data.get("project_defaults") or [])
        self.shot_bindings = {str(k): list(v) for k, v in (data.get("shot_bindings") or {}).items()}
        self.assets = {str(k): VisualAsset.from_dict(v) for k, v in (data.get("assets") or {}).items()}
