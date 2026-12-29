"""Offline boundary tests; separate evidence covers the native backend."""
from pathlib import Path

from fastapi import HTTPException
from PIL import Image
import pytest

from storyvision.api import workbench_runtime as w
from storyvision.core.acceptance.shot_review import DIMENSIONS, ENVIRONMENT_CHECKS, ShotReview
from storyvision.environment.production import SceneBinding, scene_prompt_context
from storyvision.prompts.engine import PromptEngine


@pytest.fixture
def planned(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "project_dir", lambda pid: tmp_path / pid)
    compiler = PromptEngine(tmp_path / "prompts.db")
    monkeypatch.setattr(w, "get_prompt_engine", lambda: compiler)
    pid = "environment_fixture"
    root = w.project_dir(pid)
    w.init_project(pid, w.ProjectBody(workbench="novel"))
    bible = {"scenes": [{"id": "SC01", "name": "雨后便利店"}, {"id": "SC02", "name": "天台"}],
             "characters": [{"id": "C1"}], "props": [{"id": "P1"}],
             "shots": [{"shot_id": "S01", "scene_id": "SC01", "duration": 3, "characters": ["C1"], "props": ["P1"],
                        "camera_movement": "slow lateral tracking", "shot_size": "full_body",
                        "video_prompt": "She takes two steps, then shuts the umbrella."},
                       {"shot_id": "S02", "scene_id": "SC01", "duration": 3, "characters": [], "props": [],
                        "video_prompt": "Rain drips from the awning."},
                       {"shot_id": "S03", "scene_id": "SC02", "duration": 3, "characters": [],
                        "video_prompt": "A leaf rocks in the wind."}]}
    compiler.import_director_plan(pid, {"bible": bible}, "作者输入：屋檐下的人轻声呼唤")
    media = {}
    for name in ("plate", "portrait", "prop"):
        path = root / f"{name}.png"
        Image.new("RGB", (80, 64), (40, 70, 90)).save(path)
        media[name] = w.record_asset(pid, path, name, "image", "local_upload", "unit fixture")["id"]
    return pid, compiler, bible, media


def test_scene_plate_shared_but_cast_and_prop_are_shot_scoped(planned):
    pid, compiler, bible, media = planned
    body = SceneBinding(scene_type="after_rain_city_street", plate_id=media["plate"], portrait_ids={"C1": media["portrait"]},
                        prop_ids={"P1": media["prop"]}, continuity_anchor="Yellow awning, doorway right of the drain.")
    row = w.set_environment_scene(pid, "SC01", body)
    assert w.read(w.project_dir(pid) / "project.json")["strict_shot_review"]
    profile, slots, paths = w._environment_for_shot(pid, bible, "S01")
    assert profile["revision"] == row["revision"]
    assert [i["role"] for i in slots] == ["scene", "character", "prop"]
    assert [i.name for i in paths] == ["plate.png", "portrait.png", "prop.png"]
    assert [x["id"] for x in w._environment_for_shot(pid, bible, "S02")[1]] == [media["plate"]]
    assert w._environment_for_shot(pid, bible, "S03") == (None, [], [])
    shot = compiler.get_timeline(pid)["state"]["shots"][0]
    context = scene_prompt_context(profile, shot, slots)
    compiled = compiler.compile_shot_request(shot, environment=context)
    assert "She takes two steps" in compiled.positive_prompt
    assert "Yellow awning" in compiled.positive_prompt
    assert "<Picture 2> is character C1" in compiled.positive_prompt
    assert compiled.reference_assets == [media["plate"], media["portrait"], media["prop"]]


def test_missing_cast_and_tampered_reference_fail(planned):
    pid, _, bible, media = planned
    body = SceneBinding(scene_type="after_rain_city_street", plate_id=media["plate"],
                        continuity_anchor="Keep the awning and doorway unchanged.")
    w.set_environment_scene(pid, "SC01", body)
    with pytest.raises(HTTPException, match="角色未绑定"):
        w._environment_for_shot(pid, bible, "S01")
    (w.project_dir(pid) / "plate.png").write_bytes(b"changed")
    with pytest.raises(HTTPException, match="完整性"):
        w._environment_for_shot(pid, bible, "S02")


def test_joint_review_does_not_pass_environment_failure():
    default = {"outcome": "pass", "at_s": 1, "evidence": "test fixture observation"}
    payload = {"reviewer_id": "fixture", "basis": "observed_playback", "take_sha256": "a"*64,
               "request_sha256": "b"*64, "in_s": 0, "out_s": 3, "dimensions": {k: default for k in DIMENSIONS},
               "environment": {k: default for k in ENVIRONMENT_CHECKS}}
    payload["environment"]["lighting_and_contact"] = {**default, "outcome": "fail"}
    assert ShotReview.model_validate(payload).status == "rejected"
    payload["environment"]["lighting_and_contact"] = {**default, "outcome": "unknown"}
    assert ShotReview.model_validate(payload).status == "pending"


def test_scene_opening_cannot_be_reused_after_rebinding(planned):
    pid, _, _, media = planned
    body = SceneBinding(scene_type="after_rain_city_street", plate_id=media["plate"],
                        portrait_ids={"C1":media["portrait"]}, continuity_anchor="Fixed storefront and doorway in the west.")
    scene = w.set_environment_scene(pid, "SC01", body)
    assert w.set_environment_scene(pid, "SC01", body)["revision"] == scene["revision"]
    root = w.project_dir(pid)
    path = root/"opening.png"
    Image.new("RGB", (80,64)).save(path)
    ident = "a"*32
    w.save(root/"takes.json", [{"take_id":ident,"shot_id":"S01","kind":"keyframe","provider":"tela_http",
                              "file":path.name,"request":"opening-request.json",
                              "quality":{"decode":"PASS","sha256":w.digest(path)}}])
    w.save(root/"opening-request.json", {"status":"completed","environment":{"scene_revision":scene["revision"],"scene_id":"SC01"}})
    assert w.environment_opening(pid,"S01",ident,scene)==path
    with pytest.raises(HTTPException, match="本镜头"):
        w.environment_opening(pid,"S02",ident,scene)
    different=w.set_environment_scene(pid,"SC01",body.model_copy(update={"continuity_anchor":"A different continuity anchor."}))
    with pytest.raises(HTTPException, match="不同场景版本"):
        w.environment_opening(pid,"S01",ident,different)
