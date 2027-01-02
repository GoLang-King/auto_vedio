"""Checkpointed orchestration of the workbench's existing business operations."""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from storyvision.core.file_lock import lock_fd, unlock_fd
from storyvision.api import workbench_runtime as workbench
from storyvision.api.workbench_sound import SoundProductionBody, produce_sound
from storyvision.core.resources import check_cancelled


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


class Plan(Step):
    action: Literal["plan"]
    body: workbench.DirectorBody


class Bind(Step):
    action: Literal["bind"]
    asset_id: str
    body: workbench.BindBody


class Analyze(Step):
    action: Literal["analyze"]
    asset_id: str
    body: workbench.ReferenceAnalysisBody


class VisualAsset(Step):
    action: Literal["visual_asset"]
    body: workbench.VisualAssetBody


class Render(Step):
    action: Literal["render"]
    body: workbench.RenderBody


class RenderAll(Step):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    action: Literal["render_all"]
    generate_assets: bool = True
    generate_keyframes: bool = True
    shot_ids: list[str] | None = None


class Edit(Step):
    action: Literal["edit_sources"]
    body: workbench.EditSourcesBody


class Export(Step):
    action: Literal["export"]
    body: workbench.ExportBody


class Sound(Step):
    action: Literal["sound"]
    body: SoundProductionBody


WorkflowStep = Annotated[Plan | Bind | Analyze | VisualAsset | Render | RenderAll | Edit | Sound | Export, Field(discriminator="action")]


class WorkflowConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
    workflow: Literal["novel", "materials_to_video", "auto_edit"]
    title: str = Field(default="", max_length=100)
    steps: list[WorkflowStep] = Field(min_length=1, max_length=600)

    @model_validator(mode="after")
    def unique_steps(self):
        if len({step.id for step in self.steps}) != len(self.steps):
            raise ValueError("工作流步骤 ID 必须唯一")
        if self.workflow != "auto_edit" and any(step.action == "edit_sources" for step in self.steps):
            raise ValueError("已有素材剪辑步骤属于 auto_edit 工作流")
        return self


def config_hash(config: WorkflowConfig) -> str:
    return hashlib.sha256(json.dumps(config.model_dump(), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@contextmanager
def project_execution(project_id: str):
    path = workbench.project_dir(project_id) / "workflow.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        try:
            lock_fd(handle.fileno(), blocking=False)
        except BlockingIOError as exc:
            raise ValueError("此项目已有工作流正在执行") from exc
        try:
            yield
        finally:
            unlock_fd(handle.fileno())


def _execute(project_id: str, step: WorkflowStep):
    action = step.action
    operations = {
        "plan": workbench.director,
        "visual_asset": workbench.visual_asset,
        "render": workbench.generate,
        "edit_sources": workbench.edit_sources,
        "export": workbench.export,
        "sound": produce_sound,
    }
    if action == "bind":
        return workbench.bind(project_id, step.asset_id, step.body)
    if action == "analyze":
        return workbench.analyze_asset(project_id, step.asset_id, step.body)
    result = operations[action](project_id, step.body)
    return result


def _dependency(project_id: str, step: WorkflowStep) -> str:
    inputs = {"step": step.model_dump()}
    if step.action in {"render", "visual_asset", "export"}:
        timeline = workbench.get_prompt_engine().get_timeline(project_id)
        if step.action == "render":
            inputs["shot"] = next(shot for shot in timeline["state"]["shots"] if shot["shot_id"] == step.body.shot_id)
            bible = timeline["state"]["layers"].get("4_character_scene_bible", {})
            environment, _, paths = workbench._environment_for_shot(project_id, bible, step.body.shot_id)
            if environment:
                inputs["environment_revision"] = environment["revision"]
                inputs["environment_files"] = [workbench.digest(path) for path in paths]
                if step.body.environment_opening_take_id:
                    opening = workbench.environment_opening(project_id, step.body.shot_id,
                                                           step.body.environment_opening_take_id, environment)
                    inputs["environment_opening_sha256"] = workbench.digest(opening)
        elif step.action == "visual_asset":
            bible = timeline["state"]["layers"].get("4_character_scene_bible", {})
            pool = {"character": "characters", "scene": "scenes", "prop": "props"}[step.body.kind]
            inputs["asset_specification"] = next(row for row in bible.get(pool, []) if row["id"] == step.body.asset_id)
            inputs["style_bible"] = bible.get("style")
        else:
            inputs["timeline"] = timeline["state"]
            root = workbench.project_dir(project_id)
            if workbench.read(root / "project.json", {}).get("strict_shot_review"):
                clips = ([row.model_dump() for row in step.body.clips] if step.body.clips is not None
                         else workbench.read_edit(project_id).get("clips") or None)
                if clips is None:
                    selected = workbench.read(root / "selection.json", {})
                    ids = [selected.get(shot["shot_id"] + ":video") for shot in timeline["state"]["shots"]]
                else:
                    ids = [row["take_id"] for row in clips]
                inputs["edit_clips"] = clips
                inputs["shot_reviews"] = [workbench.read_shot_review(project_id, ident) for ident in ids if ident]
        relevant_targets = {"project"}
        if step.action == "render":
            sid = step.body.shot_id
            spec = next((row for row in timeline["state"]["layers"].get("4_character_scene_bible", {}).get("shots", [])
                         if row["shot_id"] == sid), {})
            relevant_targets.update([sid, spec.get("scene_id", ""), *spec.get("characters", []), *spec.get("props", [])])
        elif step.action == "visual_asset":
            relevant_targets.add(step.body.asset_id)
        inputs["assets"] = [row for row in workbench.assets(project_id) if step.action == "export" or any(
            binding["target"] in relevant_targets for binding in row.get("bindings", []))]
        inputs["asset_files"] = {}
        for row in inputs["assets"]:
            path = workbench.project_dir(project_id) / row["file"]
            inputs["asset_files"][row["id"]] = workbench.digest(path) if path.is_file() else None
        # Selected identity/keyframe versions are model inputs. Completed video
        # versions only affect export, keeping local regeneration shot-scoped.
        selected = workbench.read(workbench.project_dir(project_id) / "selection.json", {})
        own_key = ""
        if step.action == "visual_asset":
            own_key = step.body.asset_id + ":keyframe"
        elif step.action == "render" and step.body.kind == "keyframe":
            own_key = step.body.shot_id + ":keyframe"
        inputs["selected"] = {key: value for key, value in selected.items()
                              if key != own_key and (step.action == "export" or (
                                  step.action == "render" and key.endswith(":keyframe") and key.rsplit(":", 1)[0] in relevant_targets))}
        inputs["selected_files"] = {}
        for take in workbench.takes(project_id):
            if take["take_id"] in inputs["selected"].values():
                path = workbench.project_dir(project_id) / take["file"]
                inputs["selected_files"][take["take_id"]] = workbench.digest(path) if path.is_file() else None
    elif step.action in {"bind", "analyze"}:
        _, path = workbench.asset(project_id, step.asset_id)
        inputs["asset_sha256"] = workbench.digest(path)
    elif step.action == "edit_sources":
        inputs["sources"] = {aid: workbench.digest(workbench.asset(project_id, aid)[1]) for aid in step.body.asset_ids}
    elif step.action == "sound":
        inputs["characters"] = workbench.get_prompt_engine().get_timeline(project_id)["state"]["layers"].get("4_character_scene_bible", {}).get("characters", [])
        inputs["edit"] = workbench.read_edit(project_id).get("clips")
        inputs["selected_sources"] = {row["take_id"]: workbench.digest(workbench.project_dir(project_id) / row["file"])
                                      for row in workbench.takes(project_id)
                                      if row["take_id"] in {event.take_id for event in step.body.events}}
        if step.body.music_id:
            inputs["music_sha256"] = workbench.digest(workbench.asset(project_id, step.body.music_id)[1])
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _outputs_exist(project_id: str, result) -> bool:
    if not isinstance(result, dict):
        return True
    if result.get("file") and result.get("quality", {}).get("sha256"):
        path = workbench.project_dir(project_id) / result["file"]
        return path.is_file() and workbench.digest(path) == result["quality"]["sha256"]
    if result.get("download_url"):
        path = workbench.project_dir(project_id) / result["download_url"].rsplit("/", 1)[-1]
        expected = result.get("quality", {}).get("quality", {}).get("sha256")
        return path.is_file() and bool(expected) and workbench.digest(path) == expected
    if result.get("reference_id"):
        from storyvision.api.studio import _root
        return (_root() / "_references" / result["reference_id"] / "analysis.json").is_file()
    if result.get("mix_asset"):
        item = result["mix_asset"]
        path = workbench.project_dir(project_id) / item["file"]
        return path.is_file() and workbench.digest(path) == item["sha256"]
    return True


def _expand(config: WorkflowConfig):
    from storyvision.core.director.bible import Character, Prop, Scene
    models = {"characters": ("character", Character), "scenes": ("scene", Scene), "props": ("prop", Prop)}
    for step in config.steps:
        if step.action != "render_all":
            yield step
            continue
        timeline = workbench.get_prompt_engine().get_timeline(config.project_id)
        if step.generate_assets:
            plan = workbench.read(workbench.project_dir(config.project_id) / "director-plan.json", {})
            design = plan.get("environment_skill_input") or {}
            bible = timeline["state"]["layers"].get("4_character_scene_bible", {})
            for pool, (kind, model) in models.items():
                for raw in bible.get(pool, []):
                    item = model.model_validate(raw)
                    prompt = item.prompt_block() if kind != "prop" else f"{item.name}, {item.specification}"
                    suffix = hashlib.sha256(item.id.encode()).hexdigest()[:10]
                    yield VisualAsset(id=f"{step.id}-{kind}-{suffix}", action="visual_asset",
                                      body=workbench.VisualAssetBody(
                                          asset_id=item.id, kind=kind, prompt=prompt,
                                          environment_scene_type=design.get("scene_type") if kind == "scene" else None))
        available = {row["shot_id"] for row in timeline["state"]["shots"]}
        if step.shot_ids and not set(step.shot_ids) <= available:
            raise ValueError("render_all 指定了不存在的镜头")
        for shot in timeline["state"]["shots"]:
            sid = shot["shot_id"]
            if step.shot_ids is not None and sid not in step.shot_ids:
                continue
            suffix = hashlib.sha256(sid.encode()).hexdigest()[:10]
            kinds = ("keyframe", "video") if step.generate_keyframes else ("video",)
            for kind in kinds:
                yield Render(id=f"{step.id}-{suffix}-{kind}", action="render",
                             body=workbench.RenderBody(shot_id=sid, kind=kind))


def execute(config: WorkflowConfig) -> dict:
    pid = config.project_id
    root = workbench.project_dir(pid)
    path = root / "workflow-checkpoint.json"
    with project_execution(pid), workbench.inline_jobs():
        checkpoint = workbench.read(path, {})
        fingerprint = config_hash(config)
        if checkpoint and checkpoint.get("config_sha256") != fingerprint:
            workbench.save(root / "workflow-history" / (uuid4().hex + ".json"), {
                "config": workbench.read(root / "workflow.json"), "checkpoint": checkpoint,
                "replaced_by_config_sha256": fingerprint, "at": time.time(),
            })
        workbench.init_project(pid, workbench.ProjectBody(
            workbench={"novel": "novel", "materials_to_video": "production", "auto_edit": "materials"}[config.workflow],
            title=config.title))
        workbench.save(root / "workflow.json", config.model_dump())
        checkpoint.pop("error", None)
        checkpoint.pop("finished_at", None)
        checkpoint.update(config_sha256=fingerprint, status="running", updated_at=time.time())
        checkpoint.setdefault("steps", {})
        workbench.save(path, checkpoint)
        try:
            for step in _expand(config):
                check_cancelled()
                dependency = _dependency(pid, step)
                old = checkpoint["steps"].get(step.id, {})
                if old.get("status") == "completed" and old.get("input_sha256") == dependency and _outputs_exist(pid, old.get("result")):
                    continue
                checkpoint["current_step"] = step.id
                checkpoint["steps"][step.id] = {"status": "running", "input_sha256": dependency,
                                                   "action": step.action, "started_at": time.time()}
                workbench.save(path, checkpoint)
                result = _execute(pid, step)
                if isinstance(result, dict) and "job_id" in result:
                    if result["status"] == "cancelled":
                        from concurrent.futures import CancelledError
                        raise CancelledError(result.get("error", "用户已取消"))
                    if result["status"] != "completed":
                        raise RuntimeError(f"步骤 {step.id} {result['status']}，{result.get('error', '')}")
                    result = result.get("result")
                checkpoint["steps"][step.id].update(status="completed", result=result, finished_at=time.time())
                workbench.save(path, checkpoint)
            checkpoint.update(status="completed", quality_acceptance="pending", finished_at=time.time())
            return checkpoint
        except BaseException as exc:
            from concurrent.futures import CancelledError
            status = "cancelled" if isinstance(exc, CancelledError) else "failed"
            checkpoint.update(status=status, error=str(exc), updated_at=time.time())
            step_id = checkpoint.get("current_step")
            if step_id:
                checkpoint["steps"][step_id].update(status=status, error=str(exc))
            raise
        finally:
            workbench.save(path, checkpoint)
