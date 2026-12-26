"""Exercise real orchestration, checkpoints and cancellation without model calls."""
import json

import pytest
from PIL import Image

from storyvision.api import workbench_runtime as workbench
from storyvision.core.resources import ResourceBusy, cancellation_scope
from storyvision.core.workflow.production import WorkflowConfig, execute, project_execution


@pytest.fixture
def binding(tmp_path, monkeypatch):
    monkeypatch.setattr(workbench, "project_dir", lambda pid: tmp_path / pid)
    root = tmp_path / "workflow_unit"
    root.mkdir()
    path = root / "reference.png"
    Image.new("RGB", (64, 64), "red").save(path)
    item = workbench.record_asset("workflow_unit", path, "unit", "image", "local_upload", "user_attested")
    config = WorkflowConfig.model_validate({"project_id": "workflow_unit", "workflow": "novel", "steps": [
        {"id": "bind", "action": "bind", "asset_id": item["id"], "body": {"purpose": "style"}}]})
    return root, config


def test_workflow_resumes_completed_business_step(binding, monkeypatch):
    root, config = binding
    first = execute(config)
    assert first["status"] == "completed"
    assert first["quality_acceptance"] == "pending"
    assert workbench.assets(config.project_id)[0]["bindings"] == [{"purpose": "style", "target": "project"}]
    monkeypatch.setattr(workbench, "bind", lambda *a: pytest.fail("completed binding reran"))
    assert execute(config)["steps"] == first["steps"]
    changed = config.model_copy(update={"title": "different config"})
    assert execute(changed)["status"] == "completed"
    assert list((root / "workflow-history").glob("*.json"))


def test_inline_stage_keeps_parent_cancellation(binding):
    root, config = binding
    cancelled = False
    with cancellation_scope(lambda: cancelled), workbench.inline_jobs():
        def stage():
            nonlocal cancelled
            cancelled = True
        child = workbench.new_job(config.project_id, "unit", stage)
        assert child["status"] == "cancelled"
    assert json.loads(next((root / "jobs").glob("*.json")).read_text())["status"] == "cancelled"


def test_project_workflow_lock_is_exclusive(binding):
    _, config = binding
    with project_execution(config.project_id), pytest.raises(ValueError, match="已有工作流"), project_execution(config.project_id):
        pytest.fail("concurrent project writer")


def test_job_rejection_is_persisted(binding, monkeypatch):
    from storyvision.api import app as api
    root, config = binding
    def full(*args):
        raise ResourceBusy("full")
    monkeypatch.setattr(api._workers, "submit", full)
    with pytest.raises(ResourceBusy):
        workbench.new_job(config.project_id, "unit", lambda: None)
    saved = json.loads(next((root / "jobs").glob("*.json")).read_text())
    assert saved["status"] == "rejected"


def test_workflow_schema_rejects_ambiguous_operations():
    with pytest.raises(ValueError):
        WorkflowConfig.model_validate({"project_id": "../invalid", "workflow": "novel", "steps": []})


def test_workflow_resume_clears_previous_failure(binding, monkeypatch):
    root, config = binding
    original = workbench.bind
    def failure(*args):
        raise ValueError("interrupted binding")
    monkeypatch.setattr(workbench, "bind", failure)
    with pytest.raises(ValueError, match="interrupted binding"):
        execute(config)
    assert workbench.read(root / "workflow-checkpoint.json")["status"] == "failed"
    monkeypatch.setattr(workbench, "bind", original)
    resumed = execute(config)
    assert resumed["status"] == "completed"
    assert "error" not in resumed
