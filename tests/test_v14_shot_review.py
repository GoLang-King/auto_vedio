"""Offline contract checks; only the separate Chrome check uses native takes."""
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from storyvision.api import workbench_runtime as runtime
from storyvision.core.acceptance.shot_review import DIMENSIONS, ShotReview
from storyvision.core.workflow.production import WorkflowConfig, _dependency
from storyvision.prompts.engine import PromptEngine


@pytest.fixture
def scene(tmp_path, monkeypatch):
    pid = "v14_review_fixture"
    root = tmp_path / pid
    monkeypatch.setattr(runtime, "project_dir", lambda name: tmp_path / name)
    engine = PromptEngine(tmp_path / "prompts.db")
    monkeypatch.setattr(runtime, "get_prompt_engine", lambda: engine)
    runtime.init_project(pid, runtime.ProjectBody(workbench="novel", strict_shot_review=True))
    engine.build_project_plan(project_id=pid, user_intent="镜头审片回归", shots_input=[
        {"shot_id": "S01", "duration_s": 3}])
    ident = uuid4().hex
    src = root / "native-fixture.mp4"
    src.write_bytes(b"offline contract fixture")
    wire = root / "wire.json"
    runtime.save(wire, {"status": "completed", "job_id": "job", "output_file": src.name,
                        "request": {"prompt": "fixture"}})
    metadata = {"take_id": ident, "shot_id": "S01", "kind": "video", "provider": "tela_http",
                "file": src.name, "quality": {"decode": "PASS", "sha256": runtime.digest(src), "duration_s": 3},
                "provider_meta": {"prompt_manifest": wire.name, "job_id": "job"}}
    runtime.save(root / "takes.json", [metadata])
    runtime.save(root / "selection.json", {"S01:video": ident})
    return pid, ident, src, wire


def body(scene, *, basis="observed_playback", start=0, end=3, outcomes=None, defects=None):
    pid, ident, *_ = scene
    evidence = runtime.read_shot_review(pid, ident)
    return ShotReview.model_validate({
        "reviewer_id": "test-fixture", "basis": basis, "in_s": start, "out_s": end,
        "take_sha256": evidence["take_sha256"], "request_sha256": evidence["request_sha256"],
        "dimensions": {k: {"outcome": (outcomes or {}).get(k, "pass"), "at_s": 1.0,
                           "evidence": "offline contract observation"} for k in DIMENSIONS},
        "blocking_defects": defects or [],
    })


def test_review_blocks_default_export_and_preserves_opt_in(scene, monkeypatch):
    pid, ident, src, _ = scene
    assert runtime.init_project(pid, runtime.ProjectBody(workbench="novel", title="updated"))["strict_shot_review"]
    with pytest.raises(HTTPException, match="关闭门禁"):
        runtime.init_project(pid, runtime.ProjectBody(workbench="novel", strict_shot_review=False))
    with pytest.raises(HTTPException, match="pending"):
        runtime.enqueue_export(pid, runtime.ExportBody())
    receipt = runtime.record_shot_review(pid, ident, body(scene))
    assert receipt["status"] == "approved"
    assert list((src.parent / "shot_reviews" / "history").glob(f"{ident}-*.json"))
    monkeypatch.setattr(runtime, "new_job", lambda *args: args)
    assert runtime.enqueue_export(pid, runtime.ExportBody())[-1][0][1]["take_id"] == ident


@pytest.mark.parametrize(("basis", "outcomes", "defects", "status"), [
    ("sampled_frames", {}, [], "pending"),
    ("automated_observations", {}, [], "pending"),
    ("observed_playback", {"sound": "unknown"}, [], "pending"),
    ("observed_playback", {"camera": "fail"}, [], "rejected"),
    ("observed_playback", {}, ["action_incomplete"], "rejected"),
])
def test_unknown_sample_only_and_veto_never_approve(scene, basis, outcomes, defects, status):
    pid, ident, *_ = scene
    receipt = runtime.record_shot_review(pid, ident, body(scene, basis=basis, outcomes=outcomes, defects=defects))
    assert receipt["status"] == status
    with pytest.raises(HTTPException, match=status):
        runtime.enqueue_export(pid, runtime.ExportBody())


def test_approved_interval_does_not_cover_entire_take(scene, monkeypatch):
    pid, ident, *_ = scene
    runtime.record_shot_review(pid, ident, body(scene, start=.5, end=2))
    with pytest.raises(HTTPException, match="剪辑区间"):
        runtime.enqueue_export(pid, runtime.ExportBody())
    monkeypatch.setattr(runtime, "new_job", lambda *args: args)
    trim = runtime.ClipEdit(shot_id="S01", take_id=ident, in_s=.5, out_s=2)
    assert runtime.enqueue_export(pid, runtime.ExportBody(clips=[trim]))[-1][0][0] == trim


def test_review_is_scoped_and_request_change_invalidates_receipt(scene):
    pid, ident, src, wire = scene
    submitted = body(scene)
    runtime.record_shot_review(pid, ident, submitted)
    with pytest.raises(HTTPException, match="本项目"):
        runtime.read_shot_review("not_the_project", ident)
    new = runtime.read(wire, {})
    new["request"]["prompt"] = "changed"
    runtime.save(wire, new)
    assert runtime.read_shot_review(pid, ident)["review"] == {"status": "stale"}
    with pytest.raises(HTTPException, match="已变化"):
        runtime.record_shot_review(pid, ident, submitted)
    src.write_bytes(b"untracked mutation")
    with pytest.raises(HTTPException, match="完整性"):
        runtime.read_shot_review(pid, ident)


def test_invalid_wire_shape_is_conflict(scene):
    pid, ident, _, wire = scene
    runtime.save(wire, [])
    with pytest.raises(HTTPException, match="实际|推理请求"):
        runtime.read_shot_review(pid, ident)


def test_workflow_export_dependency_follows_review(scene):
    pid, ident, *_ = scene
    workflow = WorkflowConfig.model_validate({"project_id": pid, "workflow": "novel",
                                              "steps": [{"id": "master", "action": "export", "body": {}}]})
    step = workflow.steps[0]
    pending = _dependency(pid, step)
    runtime.record_shot_review(pid, ident, body(scene))
    approved = _dependency(pid, step)
    runtime.record_shot_review(pid, ident, body(scene, defects=["intent_mismatch"]))
    assert len({pending, approved, _dependency(pid, step)}) == 3


def test_out_of_interval_and_inappropriate_exemption_are_invalid(scene):
    spec = body(scene).model_dump()
    spec["dimensions"]["camera"]["outcome"] = "not_applicable"
    with pytest.raises(ValidationError, match="不适用"):
        ShotReview.model_validate(spec)
    spec["dimensions"]["camera"].update(outcome="pass", at_s=4)
    with pytest.raises(ValidationError, match="范围"):
        ShotReview.model_validate(spec)
