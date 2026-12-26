"""CLI client for the workflow API shared with the browser workbenches."""
import json
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import typer
import yaml

app = typer.Typer(help="校验并执行三个工作台的 JSON/YAML 生产工作流")


def request(method: str, path: str, url: str, data=None):
    raw = json.dumps(data, ensure_ascii=False).encode() if data is not None else None
    req = urllib.request.Request(url.rstrip("/") + path, data=raw, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read())
    except (urllib.error.URLError, ValueError) as exc:
        message = exc.read().decode("utf-8", "replace") if isinstance(exc, urllib.error.HTTPError) else str(exc)
        raise typer.BadParameter(message) from exc
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    return result


@app.command("validate")
def validate(config: Path):
    from storyvision.core.workflow.production import WorkflowConfig
    parsed = WorkflowConfig.model_validate(yaml.safe_load(config.read_text("utf-8")))
    typer.echo(parsed.model_dump_json(indent=2))


@app.command("schema")
def schema():
    from storyvision.core.workflow.production import WorkflowConfig
    typer.echo(json.dumps(WorkflowConfig.model_json_schema(), ensure_ascii=False, indent=2))


@app.command("run")
def run(config: Path, url: str = "http://127.0.0.1:8768"):
    from storyvision.core.workflow.production import WorkflowConfig
    parsed = WorkflowConfig.model_validate(yaml.safe_load(config.read_text("utf-8")))
    request("POST", "/api/workflows", url, parsed.model_dump())


@app.command("status")
def status(project: str, url: str = "http://127.0.0.1:8768"):
    request("GET", "/api/workflows/" + quote(project, safe=""), url)


@app.command("resume")
def resume(project: str, url: str = "http://127.0.0.1:8768"):
    request("POST", "/api/workflows/" + quote(project, safe="") + "/resume", url)


@app.command("cancel")
def cancel(project: str, url: str = "http://127.0.0.1:8768"):
    request("POST", "/api/workflows/" + quote(project, safe="") + "/cancel", url)
