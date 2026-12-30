"""Project-scoped sound design tied to the actual selected video takes."""
import shutil
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from storyvision.api import workbench_runtime as workbench
from storyvision.core.audio.sound_studio_v12 import (
    DialogueLine,
    MixTrackGains,
    produce_film_soundtrack,
)
from storyvision.core.resources import check_cancelled
from storyvision.plugins.tts_edge import ZH_VOICES

router = APIRouter(prefix="/api/workbench", tags=["workbench-sound"])


class ObservedSoundEvent(BaseModel):
    shot_id: str
    take_id: str
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)
    observation: str = Field(min_length=4, max_length=1200)
    track: Literal["dialogue", "ambience", "foley"]
    recipe: str = ""
    speaker_id: str = ""
    text: str = Field(default="", max_length=500)
    rate_pct: int = Field(default=0, ge=-50, le=100)
    pitch_hz: int = Field(default=0, ge=-50, le=50)
    emotion: str = Field(default="calm", max_length=40)


class SoundProductionBody(BaseModel):
    events: list[ObservedSoundEvent] = Field(min_length=1, max_length=600)
    style: Literal["realistic_cinema", "handdrawn_anime", "natural_landscape"] = "realistic_cinema"
    mood: str = "warm"
    music_id: str = ""
    voices: dict[str, str] = Field(default_factory=dict, max_length=100)
    dialogue_db: float = Field(default=0, ge=-60, le=12)
    ambience_db: float = Field(default=-16, ge=-60, le=12)
    foley_db: float = Field(default=-12, ge=-60, le=12)
    music_db: float = Field(default=-14, ge=-60, le=12)


class SoundDirector:
    """Map observed take-local events to the approved edit, preserving evidence."""

    def plan(self, pid: str, body: SoundProductionBody) -> dict:
        edits = workbench.read_edit(pid).get("clips")
        if not edits:
            raise ValueError("请先保存明确采用版本与入出点的剪辑时间轴")
        timeline = {}
        cursor = 0.
        for edit in edits:
            take = next((row for row in workbench.takes(pid) if row["take_id"] == edit["take_id"] and row["shot_id"] == edit["shot_id"] and row["kind"] == "video"), None)
            if not take:
                raise ValueError("剪辑时间轴缺少已采用视频")
            if take["take_id"] in timeline:
                raise ValueError("声音时间轴中重复采用同一版本，请先明确每段的独立镜头")
            source = workbench.project_dir(pid) / take["file"]
            expected = take.get("quality", {}).get("sha256")
            if not expected or workbench.digest(source) != expected:
                raise ValueError("声音设计采用版本的完整性校验失败")
            duration = workbench.validate_video(source)["duration_s"]
            start = edit.get("in_s", 0)
            end = edit.get("out_s") or duration
            if end <= start or end > duration + .05:
                raise ValueError("剪辑时间轴入出点无效")
            timeline[take["take_id"]] = {"shot_id": take["shot_id"], "in_s": start, "out_s": end,
                                          "start_s": cursor, "source_sha256": expected}
            cursor += end - start
        events = []
        for event in body.events:
            take = timeline.get(event.take_id)
            if not take or take["shot_id"] != event.shot_id:
                raise ValueError("声音事件必须绑定当前采用的同项目镜头版本")
            if event.end_s <= event.start_s or event.start_s < take["in_s"] or event.end_s > take["out_s"]:
                raise ValueError("声音事件超出实际采用片段，需要重新观察画面对齐")
            if event.track == "dialogue" and (not event.text or not event.speaker_id):
                raise ValueError("对白事件需要角色 ID 和实际台词")
            if event.track != "dialogue" and not event.recipe:
                raise ValueError("环境音与拟音事件需要明确声音配方")
            ambience = {"rain", "wind", "water", "room", "engine", "crackle", "ocean", "creek", "birds", "train"}
            foley = ambience | {
                "thunder", "footsteps", "door", "heartbeat", "bell", "glass", "breath", "gear", "paper",
                "comedy_boing", "comedy_rimshot", "comedy_whoosh", "comedy_pop", "comedy_boom", "comedy_scratch", "sizzle_bbq",
            }
            if event.track in {"ambience", "foley"} and event.recipe not in (ambience if event.track == "ambience" else foley):
                raise ValueError("所选声音配方尚未实现")
            events.append({**event.model_dump(), "output_start_s": take["start_s"] + event.start_s - take["in_s"],
                           "duration_s": event.end_s-event.start_s, "source_sha256": take["source_sha256"],
                           "evidence_origin": "operator_observed_video_event"})
        normalized = [{"shot_id": row["shot_id"], "take_id": take_id, "in_s": row["in_s"], "out_s": row["out_s"]}
                      for take_id, row in timeline.items()]
        return {"total_duration_s": cursor, "events": events, "takes": timeline, "edit_clips": normalized,
                "automatic_event_understanding": "not_run", "lipsync": "not_applied"}


def produce(pid: str, body: SoundProductionBody):
    plan = SoundDirector().plan(pid, body)
    music = None
    if body.music_id:
        item, music = workbench.asset(pid, body.music_id)
        if item["kind"] != "music" or item.get("source") == "project_sound_mix":
            raise ValueError("请选用原始配乐，不能把已完成的声音工程作为配乐再次混音")
        if workbench.digest(music) != item["sha256"]:
            raise ValueError("所选授权配乐完整性已改变")
    root = workbench.project_dir(pid)
    out = root / ("sound_" + uuid4().hex)
    out.mkdir()
    workbench.save(out / "observed-plan.json", plan)
    state = workbench.get_prompt_engine().get_timeline(pid)["state"]
    characters = state["layers"].get("4_character_scene_bible", {}).get("characters", [])
    characters = [{**row, "character_id": row.get("id")} for row in characters]
    known_roles = {"NARRATOR", *(row["character_id"] for row in characters)}
    if any(row["track"] == "dialogue" and row["speaker_id"] not in known_roles for row in plan["events"]):
        raise ValueError("对白需要绑定当前项目中的角色或旁白")
    speaker_names = {row["character_id"]: row.get("name", row["character_id"]) for row in characters}
    dialogue = [DialogueLine(f"L{index+1}", row["shot_id"], row["speaker_id"], speaker_names.get(row["speaker_id"], row["speaker_id"]), row["text"],
                             row["output_start_s"], row["duration_s"], emotion=row.get("emotion", "calm"), is_narration=row["speaker_id"] == "NARRATOR",
                             rate=f"{row['rate_pct']:+d}%", pitch=f"{row['pitch_hz']:+d}Hz")
                for index, row in enumerate(plan["events"]) if row["track"] == "dialogue"]
    cues = lambda track: [{"recipe": row["recipe"], "start_s": row["output_start_s"], "duration_s": row["duration_s"]}
                          for row in plan["events"] if row["track"] == track]
    check_cancelled()
    manifest = produce_film_soundtrack(out_dir=out, total_duration_s=plan["total_duration_s"],
        style=body.style, mood=body.mood, ambience_recipe="room", characters=characters,
        dialogue_lines=dialogue, ambience_cues=cues("ambience"), foley_cues=cues("foley"), music_file=music,
        voice_overrides=body.voices,
        tts_engine="chattts",
        gains=MixTrackGains(dialogue_db=body.dialogue_db, ambience_db=body.ambience_db,
                            foley_db=body.foley_db, music_db=body.music_db))
    check_cancelled()
    if not manifest["audio_metrics"]["non_silent"]:
        raise ValueError("混音未通过有效音轨检测")
    published = root / (out.name + "_mix.m4a")
    shutil.copyfile(manifest["master_m4a"], published)
    item = workbench.record_asset(pid, published, "画面事件多轨混音", "music", "project_sound_mix", "project_generated_audio")
    files = {}
    for track, raw in {**manifest["stems"], "subtitles": manifest["subtitles_srt"]}.items():
        path = Path(raw)
        files[track] = {"file": str(path.relative_to(root)), "sha256": workbench.digest(path), "bytes": path.stat().st_size}
    result = {"production_settings": body.model_dump(), "sound_files": files, "mix_asset": item, "sound_manifest": manifest, "observed_plan": plan,
              "quality_acceptance": "pending_actual_listening_and_video_event_review"}
    workbench.save(out / "production-result.json", result)
    workbench.save(root / "sound-selection.json", {"asset_id": item["id"], "sha256": item["sha256"],
        "edit_clips": plan["edit_clips"], "production_result": str((out / "production-result.json").relative_to(root))})
    return result


@router.post("/{pid}/sound", status_code=202)
def produce_sound(pid: str, body: SoundProductionBody):
    return workbench.new_job(pid, "sound", produce, pid, body)


@router.get("/{pid}/sound")
def read_sound(pid: str):
    root = workbench.project_dir(pid)
    selection = workbench.read(root / "sound-selection.json", {})
    if not selection:
        return {"production": None, "voice_choices": sorted(set(ZH_VOICES.values()))}
    result = workbench.read(root / selection["production_result"])
    if not result:
        raise HTTPException(409, "声音工程记录缺失")
    source = result["sound_manifest"].get("music", {}).get("source", "")
    source_file = Path(source[5:]).name if source.startswith("user:") else ""
    source_music_id = next((item["id"] for item in workbench.assets(pid) if item["file"] == source_file), "")
    return {"production": result, "source_music_id": source_music_id,
            "voice_choices": sorted(set(ZH_VOICES.values())), "tracks": {
        track: f"/api/workbench/{pid}/sound/stems/{track}" for track in result.get("sound_files", {})
    }}


@router.get("/{pid}/sound/stems/{track}")
def sound_stem(pid: str, track: str):
    data = read_sound(pid)
    entry = (data["production"] or {}).get("sound_files", {}).get(track)
    if not entry:
        raise HTTPException(404, "声音分轨不存在，请重新生成当前工程")
    root = workbench.project_dir(pid).resolve()
    path = (root / entry["file"]).resolve()
    if not path.is_relative_to(root) or not path.is_file() or workbench.digest(path) != entry["sha256"]:
        raise HTTPException(409, "声音分轨完整性校验失败")
    return FileResponse(path, media_type="text/plain; charset=utf-8" if track == "subtitles" else "audio/wav")
