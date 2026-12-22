"""V11.3 Visual Asset Registry（全局视觉资产注册中心）测试套件。"""

from __future__ import annotations

from pathlib import Path

import pytest

from storyvision.core.director.asset_registry import (
    VALID_CATEGORIES,
    VisualAssetRegistry,
)


@pytest.mark.parametrize("cat", sorted(VALID_CATEGORIES))
def test_register_all_nine_asset_categories(tmp_path: Path, cat: str):
    reg = VisualAssetRegistry(tmp_path, project_id="proj_all")
    a = reg.register(asset_id=f"id_{cat}", category=cat, name=f"Asset {cat}", prompt_anchor=f"anchor {cat}")
    assert a.category == cat
    assert a.version == 1
    assert f"id_{cat}" in reg.assets


def test_invalid_category_raises(tmp_path: Path):
    reg = VisualAssetRegistry(tmp_path)
    with pytest.raises(ValueError):
        reg.register(asset_id="bad", category="invalid_cat", name="Bad")  # type: ignore[arg-type]


def test_version_increment_and_persistence_across_reload(tmp_path: Path):
    reg = VisualAssetRegistry(tmp_path, project_id="p_persist")
    a1 = reg.register(asset_id="hero", category="character_identity", name="Hero v1", prompt_anchor="man in coat")
    assert a1.version == 1
    a2 = reg.register(asset_id="hero", category="character_identity", name="Hero v2", prompt_anchor="man in camel coat")
    assert a2.version == 2
    assert a2.created_at == a1.created_at

    # 重启恢复
    reg2 = VisualAssetRegistry(tmp_path)
    assert reg2.project_id == "p_persist"
    assert reg2.assets["hero"].version == 2
    assert reg2.assets["hero"].prompt_anchor == "man in camel coat"


def test_sha256_integrity_and_duplicate_detection(tmp_path: Path):
    f1 = tmp_path / "ref1.png"
    f2 = tmp_path / "ref2_copy.png"
    f3 = tmp_path / "ref3_diff.png"
    f1.write_bytes(b"fake-png-content-123456")
    f2.write_bytes(b"fake-png-content-123456")
    f3.write_bytes(b"different-png-content-789")

    reg = VisualAssetRegistry(tmp_path)
    a = reg.register(asset_id="sc1", category="scene", name="Station", reference_files=[f1])
    assert str(f1) in a.file_hashes
    assert len(a.file_hashes[str(f1)]) == 64

    dup = reg.find_duplicate_by_hash(f2)
    assert dup is not None and dup.asset_id == "sc1"
    assert reg.find_duplicate_by_hash(f3) is None


def test_shot_binding_overrides_project_default_same_category(tmp_path: Path):
    f_proj = tmp_path / "proj_light.png"
    f_shot = tmp_path / "shot_light.png"
    f_proj.write_bytes(b"a")
    f_shot.write_bytes(b"b")

    reg = VisualAssetRegistry(tmp_path)
    reg.register(asset_id="char_a", category="character_identity", name="A", prompt_anchor="woman in navy", scope="project")
    reg.register(asset_id="light_day", category="lighting", name="Day", prompt_anchor="daylight", reference_files=[f_proj], features={"kelvin": 5600}, scope="project")
    reg.register(asset_id="light_night", category="lighting", name="Night", prompt_anchor="rainy night amber", reference_files=[f_shot], features={"kelvin": 3200}, scope="shot")

    reg.bind_to_shot("S01", ["light_night"])
    b = reg.resolve_shot_constraints("S01")
    assert "char_a" in b.asset_ids
    assert "light_night" in b.asset_ids
    assert "light_day" not in b.asset_ids
    assert b.lighting_spec["kelvin"] == 3200
    assert b.primary_reference_image == str(f_shot)


def test_bind_missing_asset_raises(tmp_path: Path):
    reg = VisualAssetRegistry(tmp_path)
    with pytest.raises(KeyError):
        reg.bind_to_shot("S01", ["nonexistent"])


def test_remove_asset_cleans_defaults_and_bindings(tmp_path: Path):
    reg = VisualAssetRegistry(tmp_path)
    reg.register(asset_id="p1", category="prop", name="Lantern", scope="project")
    reg.bind_to_shot("S01", ["p1"])
    assert reg.remove_asset("p1") is True
    assert reg.remove_asset("p1") is False
    assert "p1" not in reg.project_defaults
    assert "p1" not in reg.shot_bindings["S01"]


def test_list_assets_filter_by_category_and_tag(tmp_path: Path):
    reg = VisualAssetRegistry(tmp_path)
    reg.register(asset_id="c1", category="camera_lens", name="50mm", features={"focal_mm": 50}, tags=["cinema", "wide"])
    reg.register(asset_id="c2", category="color_style", name="Teal", features={"lut": "kodak"}, tags=["cinema"])
    assert len(reg.list_assets(category="camera_lens")) == 1
    assert len(reg.list_assets(tag="cinema")) == 2
    assert len(reg.list_assets(tag="wide")) == 1


def test_control_weight_clamping(tmp_path: Path):
    reg = VisualAssetRegistry(tmp_path)
    a_hi = reg.register(asset_id="hi", category="scene", name="Hi", control_weight=2.5)
    a_lo = reg.register(asset_id="lo", category="scene", name="Lo", control_weight=-0.5)
    assert a_hi.control_weight == 1.0
    assert a_lo.control_weight == 0.0
