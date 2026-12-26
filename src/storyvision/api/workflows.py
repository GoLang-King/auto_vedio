"""Workflow configuration API using the same workbench production operations."""
from fastapi import APIRouter, HTTPException

from storyvision.api import workbench_runtime as workbench
from storyvision.core.workflow.production import WorkflowConfig, execute

router = APIRouter(prefix="/api/workflows", tags=["workflows"])


@router.get("/schema")
def workflow_schema():
    return WorkflowConfig.model_json_schema()


@router.post("", status_code=202)
def start_workflow(body: WorkflowConfig):
    return workbench.new_job(body.project_id, "workflow", execute, body)


@router.get("/{project_id}")
def workflow_status(project_id: str):
    checkpoint = workbench.read(workbench.project_dir(project_id) / "workflow-checkpoint.json")
    if not checkpoint:
        raise HTTPException(404, "工作流检查点尚未创建")
    return checkpoint


@router.post("/{project_id}/resume", status_code=202)
def resume_workflow(project_id: str):
    saved = workbench.read(workbench.project_dir(project_id) / "workflow.json")
    if not saved:
        raise HTTPException(404, "工作流配置不存在")
    return start_workflow(WorkflowConfig.model_validate(saved))


@router.post("/{project_id}/cancel")
def cancel_workflow(project_id: str):
    jobs = [workbench.read(path) for path in (workbench.project_dir(project_id) / "jobs").glob("*.json")]
    active = [row for row in jobs if row and row.get("kind") == "workflow"
              and row.get("status") in {"queued", "waiting_resources", "running"}]
    return {"jobs": [workbench.cancel_job(project_id, row["job_id"]) for row in active]}
