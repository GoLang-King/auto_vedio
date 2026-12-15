from __future__ import annotations

import importlib
import json

import pytest

from storyvision.core.director.reference import merge_references
from storyvision.core.director.routes import ROUTES
from storyvision.core.director.bible import StoryBible
from storyvision.core.director.atelier import validate_plan


def test_styles_are_independent_and_multiple_refs_keep_roles():
    assert len(ROUTES) >= 6
    first = {"palette": {"shadows":"#203040","midtones":"#778899","highlights":"#e0c0a0"},
             "luma_10_50_90":[.2,.45,.8],"chroma":.19,"median_shot_seconds":2.5,
             "visual":{"character_design":"dark coat"},"mode":"measured+vision"}
    second = {"palette": {"shadows":"#405060","midtones":"#99aabb","highlights":"#f0d0b0"},
              "luma_10_50_90":[.3,.5,.9],"chroma":.25,"median_shot_seconds":3.2,
              "visual":{"lighting":"side window light"},"mode":"measured+vision"}
    result = merge_references([("v01",first,"character"),("v02",second,"lighting")],"avoid hard specular")
    assert len(result["references"]) == 2
    assert result["references"][0]["visual_reading"]["character_design"] == "dark coat"
    assert result["references"][1]["role"] == "lighting"
    assert result["measured"]["chroma"] == .22
    assert result["user_style_notes"] == "avoid hard specular"
    from storyvision.core.director.reference import prompt_reference_block
    compiled = prompt_reference_block(result)
    assert "dark coat" in compiled and "side window light" in compiled


def test_prompt_only_starts_without_novel_or_llm(monkeypatch,tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    api=importlib.import_module("storyvision.api.app")
    studio=importlib.import_module("storyvision.api.studio")
    monkeypatch.setattr(api,"ARTIFACTS",tmp_path)
    submitted=[]
    monkeypatch.setattr(api._workers,"submit",lambda *args: submitted.append(args))
    client=TestClient(api.app)
    data={"mode":"prompt","prompt":"One continuous shot of a blue paper boat moving across a rain puddle.",
          "style_route":"noir"}
    response=client.post("/api/studio",json=data)
    assert response.status_code==202,response.text
    assert submitted
    submitted[0][0](*submitted[0][1:])
    job=response.json()["task_id"]
    detail=client.get("/api/studio/"+job).json()
    assert detail["status"]=="prompts"
    assert detail["plan"]["usage"]==[]
    assert len(detail["plan"]["bible"]["shots"])==1
    assert detail["plan"]["requested_model"]=="直达提示词（无导演 LLM）"
    bible=StoryBible.model_validate(detail["plan"]["bible"])
    validate_plan(bible,data["prompt"],prompt_only=True)
    assert client.post(f"/api/studio/{job}/stage",json={"stage":"keyframes"}).status_code==202


def test_reference_required_to_have_visual_evidence(monkeypatch,tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    api=importlib.import_module("storyvision.api.app")
    monkeypatch.setattr(api,"ARTIFACTS",tmp_path)
    rid="v"+"0"*16
    folder=tmp_path/"_references"/rid
    folder.mkdir(parents=True)
    (folder/"state.json").write_text('{"status":"done"}')
    (folder/"analysis.json").write_text(json.dumps({"palette":{},"visual":None}))
    response=TestClient(api.app).post("/api/studio",json={
        "mode":"prompt","prompt":"One continuous shot of a blue paper boat moving across a rain puddle.",
        "references":[{"id":rid,"role":"character"}]})
    assert response.status_code==409


def test_exported_shot_can_be_retaken_from_web(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    api = importlib.import_module("storyvision.api.app")
    studio = importlib.import_module("storyvision.api.studio")
    from storyvision.core.director.bible import Shot
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    calls = []
    monkeypatch.setattr(api._workers, "submit", lambda *args: calls.append(args))
    wd = tmp_path / "sretake"
    (wd / "input").mkdir(parents=True)
    bible = StoryBible(title="返工试拍", shots=[Shot(
        shot_id="S01", source_text="镜头", image_prompt="original image", video_prompt="original motion")])
    studio._save(wd / "input/studio.json", {"title": "返工试拍"})
    (wd / "input/story.txt").write_text("镜头", "utf-8")
    studio._save(wd / "input/plan.json", {"bible": bible.model_dump(), "reference": None})
    studio._save(wd / "input/approved.json", bible.model_dump())
    studio._save(wd / "studio_state.json", {"status": "done"})
    client = TestClient(api.app)
    response = client.post("/api/studio/sretake/shots/S01/redo", json={
        "kind": "clip", "image_prompt": "original image",
        "video_prompt": "revised motion", "seed": 345})
    assert response.status_code == 202, response.text
    assert calls[0][2] == "clips"
    assert calls[0][-1]["shot"] == "S01"
    assert client.get("/api/studio/sretake").json()["status"] == "running"
