"""StoryVision V11.4 分层 Prompt Engine 与可编辑提示词时间轴。

严格实现 12 层导演与提示词控制体系：
1. 用户创作意图 (user_intent)
2. 导演总体规划 (director_plan)
3. 故事结构 (story_structure)
4. 人物与场景设定 (character_scene_bible)
5. 美术及摄影风格 (art_cinematography)
6. 专业分镜 (storyboard_shots)
7. 镜头提示词 (shot_prompt)
8. 时间区间提示词 (interval_prompts)
9. 逐帧画面规划 (frame_plans)
10. 模型适配与提示词编译 (compiled_prompt)
11. Ref2VA / Tela 实际推理请求 (inference_request)
12. 生成结果与质量评估 (quality_feedback)

诚实声明：
- 当前本地视频生成模型（Tela / MiniMax H3 Ref2VA）原生接受镜头级提示词 + 参考图/首尾帧条件，
  不支持模型内部逐帧文本注入；
- 本引擎对用户编辑的单帧画面规划与时间区间，通过时序锚点编译写入整镜文本条件，
  镜头采用关键帧作为首帧条件并以整镜为单位重新生成，并在每条记录中显式标注 `control_mode`，绝不伪造“原生逐帧控制”。
"""

from __future__ import annotations

import difflib
import json
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from storyvision.skills.registry import get_skill_registry

PROMPT_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS prompt_timelines (
    project_id TEXT PRIMARY KEY,
    fps INTEGER NOT NULL DEFAULT 24,
    current_version INTEGER NOT NULL DEFAULT 1,
    cursor_version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prompt_versions (
    project_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (project_id, version)
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def frame_to_timecode(frame_index: int, fps: int = 24) -> str:
    frame_index = max(0, int(frame_index))
    total_s = frame_index / max(1, fps)
    mins = int(total_s // 60)
    secs = int(total_s % 60)
    f = frame_index % max(1, fps)
    return f"{mins:02d}:{secs:02d}.{f:02d} ({total_s:.2f}s)"


@dataclass
class CompiledInferenceRequest:
    shot_id: str
    engine: str
    control_mode: str
    positive_prompt: str
    negative_prompt: str
    reference_assets: list[str]
    time_intervals: list[dict[str, Any]]
    keyframe_anchors: list[dict[str, Any]]
    model_params: dict[str, Any]
    compiled_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "shot_id": self.shot_id,
            "engine": self.engine,
            "control_mode": self.control_mode,
            "positive_prompt": self.positive_prompt,
            "negative_prompt": self.negative_prompt,
            "reference_assets": self.reference_assets,
            "time_intervals": self.time_intervals,
            "keyframe_anchors": self.keyframe_anchors,
            "model_params": self.model_params,
            "compiled_at": self.compiled_at,
        }


class PromptEngine:
    """独立分层 Prompt Engine，支持版本管理、diff 对比、撤销/重做与真实模型请求编译。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        base = Path(os.environ.get("STORYVISION_WEB_DIR", "./artifacts/web"))
        self.db_path = Path(db_path) if db_path else (base / "prompts_v114.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(PROMPT_SCHEMA)
                conn.commit()
            finally:
                conn.close()

    def build_project_plan(
        self,
        *,
        project_id: str,
        user_intent: str,
        style: str = "realistic_cinema",
        shots_input: list[dict[str, Any]] | None = None,
        reference_assets: list[str] | None = None,
        engine: str = "ref2va",
        fps: int = 24,
        use_llm: bool = False,
    ) -> dict[str, Any]:
        """从用户意图通过 Skill Registry 编译完整 12 层导演与提示词时间轴，并持久化为 v1。"""
        reg = get_skill_registry()
        is_landscape = any(k in (user_intent + " " + style).lower() for k in ("风景", "山", "海", "森林", "草原", "landscape", "nature"))
        dir_rec = reg.invoke("directing", {"intent": user_intent, "style": style}, stage="director", use_llm=use_llm)
        style_rec = reg.invoke("visual_style", {"style_route": style, "intent": user_intent}, stage="director", use_llm=use_llm)
        skill_trace = [dir_rec.to_dict(), style_rec.to_dict()]
        if is_landscape:
            ls_rec = reg.invoke("landscape_photography", {"landscape_brief": user_intent, "style": style}, stage="director", use_llm=use_llm)
            skill_trace.append(ls_rec.to_dict())

        raw_shots = shots_input or [
            {"shot_id": "S01", "duration_s": 5.0, "description": user_intent, "camera": "slow dolly in", "shot_size": "wide"},
        ]
        shots_out: list[dict[str, Any]] = []
        cursor_frame = 0
        refs = list(reference_assets or [])
        for idx, item in enumerate(raw_shots, 1):
            shot_id = str(item.get("shot_id") or f"S{idx:02d}")
            dur_s = max(1.0, float(item.get("duration_s") or 5.0))
            n_frames = max(fps, int(round(dur_s * fps)))
            desc = str(item.get("description") or user_intent)
            cam = str(item.get("camera") or "steady cinematic pan")
            shot_size = str(item.get("shot_size") or "medium wide")

            vid_rec = reg.invoke("video_prompting", {"shot_spec": desc, "style": style}, stage="prompt", use_llm=use_llm)
            tmp_rec = reg.invoke("temporal_prompting", {"shot_spec": desc, "style": style}, stage="prompt", use_llm=use_llm)
            skill_trace.extend([vid_rec.to_dict(), tmp_rec.to_dict()])

            # 构建时间区间（按三段均匀切分，可由用户在时间轴自由修改）
            t1 = round(dur_s / 3.0, 2)
            t2 = round(dur_s * 2.0 / 3.0, 2)
            intervals = [
                {"interval_id": f"{shot_id}_I1", "start_s": 0.0, "end_s": t1, "prompt": f"Opening: {desc} ({shot_size})"},
                {"interval_id": f"{shot_id}_I2", "start_s": t1, "end_s": t2, "prompt": f"Progression: {desc} with {cam}"},
                {"interval_id": f"{shot_id}_I3", "start_s": t2, "end_s": round(dur_s, 2), "prompt": f"Settle: continuous natural motion, hold composition"},
            ]
            # 关键帧规划（首帧、中帧、尾帧；支持用户对任意帧号添加/修改）
            frame_overrides: dict[str, dict[str, Any]] = {
                str(cursor_frame): {
                    "frame_index": cursor_frame,
                    "timecode": frame_to_timecode(cursor_frame, fps),
                    "description": f"首帧锚点: {desc}",
                    "is_keyframe": True,
                },
                str(cursor_frame + n_frames // 2): {
                    "frame_index": cursor_frame + n_frames // 2,
                    "timecode": frame_to_timecode(cursor_frame + n_frames // 2, fps),
                    "description": f"中段动作帧: {cam}",
                    "is_keyframe": True,
                },
                str(cursor_frame + n_frames - 1): {
                    "frame_index": cursor_frame + n_frames - 1,
                    "timecode": frame_to_timecode(cursor_frame + n_frames - 1, fps),
                    "description": f"尾帧衔接: 保持主体与光影连续",
                    "is_keyframe": True,
                },
            }
            for interval in intervals:
                interval["source"] = "editor_scaffold"
            for frame_plan in frame_overrides.values():
                frame_plan["source"] = "editor_scaffold"
            shot_obj: dict[str, Any] = {
                "shot_id": shot_id,
                "start_frame": cursor_frame,
                "end_frame": cursor_frame + n_frames - 1,
                "frame_count": n_frames,
                "duration_s": round(dur_s, 2),
                "shot_size": shot_size,
                "camera": cam,
                "director_note": desc,
                "shot_prompt": str(item.get("video_prompt") or item.get("shot_prompt") or vid_rec.output.get("motion_prompt") or desc),
                "image_prompt": str(item.get("image_prompt") or desc),
                "negative_prompt": "plastic skin, flicker, warped anatomy, oversharpened halo, watermark",
                "reference_assets": list(item.get("reference_assets") or refs),
                "model_params": {
                    "engine": engine,
                    "steps": 6 if engine == "ref2va" else 2,
                    "lora_weight": 1.0 if engine == "ref2va" else 0.0,
                    "seed": int(item.get("seed") or (1000 + idx)),
                    "width": int(item.get("width") or 864),
                    "height": int(item.get("height") or 480),
                },
                "intervals": intervals,
                "frame_plans": frame_overrides,
                "quality_feedback": {},
            }
            shot_obj["compiled_request"] = self.compile_shot_request(shot_obj).to_dict()
            shots_out.append(shot_obj)
            cursor_frame += n_frames

        state = {
            "project_id": project_id,
            "fps": fps,
            "layers": {
                "1_user_intent": user_intent,
                "2_director_plan": dir_rec.output,
                "3_story_structure": {"arc": "setup -> progression -> resolution", "shot_count": len(shots_out)},
                "4_character_scene_bible": {"reference_assets": refs, "style": style},
                "5_art_cinematography": style_rec.output,
            },
            "shots": shots_out,
            "skill_trace": skill_trace,
        }
        return self._save_new_version(project_id, state, fps=fps, note="初始化分层导演规划与提示词时间轴")

    def import_director_plan(self, project_id: str, plan: dict, user_intent: str, style: str = "auto", *, aspect: str = "16:9") -> dict:
        """Keep the reviewed V11.3 image/video prompts and full director provenance."""
        bible = plan["bible"]
        width, height = {"16:9": (864, 480), "9:16": (480, 864), "1:1": (640, 640)}[aspect]
        shots = [{**s, "width": width, "height": height, "duration_s": s["duration"], "description": s.get("visual") or s.get("action"),
                  "camera": s.get("camera_movement")} for s in bible["shots"]]
        timeline = self.build_project_plan(project_id=project_id, user_intent=user_intent,
                                           style=style, shots_input=shots)
        state = timeline["state"]
        state["layers"]["2_director_plan"] = {"source": "atelier.make_plan", "usage": plan.get("usage"),
                                                  "requested_model": plan.get("requested_model"), "design": plan.get("design")}
        state["layers"]["3_story_structure"] = {"timeline": bible.get("timeline"), "logline": bible.get("logline")}
        state["layers"]["4_character_scene_bible"] = bible
        state["director_reference"] = plan.get("reference")
        return self._save_new_version(project_id, state, note="导入真实导演审核结果，保留独立图像及视频提示词")

    def edit_image_prompt(self, project_id: str, shot_id: str, image_prompt: str) -> dict:
        timeline = self.get_timeline(project_id)
        state = timeline["state"]
        shot = next((s for s in state["shots"] if s["shot_id"] == shot_id), None)
        if shot is None:
            raise KeyError(shot_id)
        shot["image_prompt"] = image_prompt
        return self._save_new_version(project_id, state, note=f"修改 {shot_id} 图片提示词")

    def compile_shot_request(self, shot: dict[str, Any], *, environment: dict | None = None) -> CompiledInferenceRequest:
        """把镜头提示词 + 时间区间 + 逐帧画面规划编译成模型真实可用的推理请求。"""
        base_prompt = str(shot.get("shot_prompt") or "").strip()
        intervals = [row for row in shot.get("intervals", []) if row.get("source") != "editor_scaffold"]
        frame_plans = {key: row for key, row in (shot.get("frame_plans") or {}).items()
                       if row.get("source") != "editor_scaffold"}
        interval_clauses = [
            f"[{iv.get('start_s', 0)}s-{iv.get('end_s', 0)}s] {iv.get('prompt', '').strip()}"
            for iv in intervals if str(iv.get("prompt") or "").strip()
        ]
        sorted_frames = sorted(frame_plans.values(), key=lambda x: int(x.get("frame_index", 0)))
        frame_clauses = [
            f"(frame {fp.get('frame_index')} @ {fp.get('timecode')}): {fp.get('description')}"
            for fp in sorted_frames if str(fp.get("description") or "").strip()
        ]
        has_sub_shot_edits = bool(interval_clauses or frame_clauses)
        compiled_parts = [base_prompt]
        if interval_clauses:
            compiled_parts.append("Temporal beats: " + "; ".join(interval_clauses))
        if frame_clauses:
            compiled_parts.append("Keyframe anchors: " + " | ".join(frame_clauses[:6]))
        if environment:
            compiled_parts.append(environment["text"])
        compiled_positive = ". ".join(p for p in compiled_parts if p)

        params = dict(shot.get("model_params") or {})
        engine = str(params.get("engine") or "ref2va")
        control_mode = (
            "shot_text_conditioning_only"
            if has_sub_shot_edits
            else "shot_level_native"
        )
        return CompiledInferenceRequest(
            shot_id=str(shot.get("shot_id") or "S01"),
            engine=engine,
            control_mode=control_mode,
            positive_prompt=compiled_positive,
            negative_prompt=", ".join(filter(None, [str(shot.get("negative_prompt") or ""),
                                                    environment["negative"] if environment else ""])),
            reference_assets=(environment["reference_ids"] if environment
                              else list(shot.get("reference_assets") or [])),
            time_intervals=intervals,
            keyframe_anchors=sorted_frames,
            model_params=params,
        )

    def _save_new_version(self, project_id: str, state: dict[str, Any], *, fps: int = 24, note: str = "") -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT current_version, cursor_version, fps FROM prompt_timelines WHERE project_id=?",
                    (project_id,),
                ).fetchone()
                now = _now()
                if not row:
                    ver = 1
                    conn.execute(
                        "INSERT INTO prompt_timelines (project_id, fps, current_version, cursor_version, updated_at) VALUES (?,?,?,?,?)",
                        (project_id, fps, ver, ver, now),
                    )
                else:
                    # 如果之前撤销过，再编辑则截断 redo 分支
                    cursor_v = int(row["cursor_version"])
                    conn.execute(
                        "DELETE FROM prompt_versions WHERE project_id=? AND version>?",
                        (project_id, cursor_v),
                    )
                    ver = cursor_v + 1
                    fps = int(row["fps"])
                    conn.execute(
                        "UPDATE prompt_timelines SET current_version=?, cursor_version=?, updated_at=? WHERE project_id=?",
                        (ver, ver, now, project_id),
                    )
                conn.execute(
                    "INSERT INTO prompt_versions (project_id, version, note, state_json, created_at) VALUES (?,?,?,?,?)",
                    (project_id, ver, note, json.dumps(state, ensure_ascii=False), now),
                )
                conn.commit()
                return self.get_timeline(project_id)
            finally:
                conn.close()

    def get_timeline(self, project_id: str, *, version: int | None = None) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                meta = conn.execute(
                    "SELECT * FROM prompt_timelines WHERE project_id=?",
                    (project_id,),
                ).fetchone()
                if not meta:
                    raise KeyError(f"提示词时间轴不存在: {project_id}")
                target_v = int(version) if version is not None else int(meta["cursor_version"])
                vrow = conn.execute(
                    "SELECT * FROM prompt_versions WHERE project_id=? AND version=?",
                    (project_id, target_v),
                ).fetchone()
                if not vrow:
                    raise KeyError(f"版本 v{target_v} 不存在")
                versions = [
                    {"version": r["version"], "note": r["note"], "created_at": r["created_at"]}
                    for r in conn.execute(
                        "SELECT version, note, created_at FROM prompt_versions WHERE project_id=? ORDER BY version ASC",
                        (project_id,),
                    ).fetchall()
                ]
                state = json.loads(vrow["state_json"])
                return {
                    "project_id": project_id,
                    "fps": int(meta["fps"]),
                    "current_version": int(meta["current_version"]),
                    "cursor_version": int(meta["cursor_version"]),
                    "viewing_version": target_v,
                    "can_undo": int(meta["cursor_version"]) > 1,
                    "can_redo": int(meta["cursor_version"]) < int(meta["current_version"]),
                    "versions": versions,
                    "state": state,
                }
            finally:
                conn.close()

    def inspect_frame(self, project_id: str, frame_index: int) -> dict[str, Any]:
        """查看任意帧编号、精确时间码、预期画面描述、所属镜头实际提示词及参考参数。"""
        tl = self.get_timeline(project_id)
        fps = int(tl["fps"])
        frame_index = max(0, int(frame_index))
        state = tl["state"]
        for shot in state.get("shots", []):
            if int(shot["start_frame"]) <= frame_index <= int(shot["end_frame"]):
                rel_s = round((frame_index - int(shot["start_frame"])) / max(1, fps), 3)
                matched_iv = None
                for iv in shot.get("intervals", []):
                    if float(iv["start_s"]) <= rel_s <= float(iv["end_s"]):
                        matched_iv = iv
                        break
                explicit_fp = (shot.get("frame_plans") or {}).get(str(frame_index))
                expected_desc = (
                    explicit_fp["description"]
                    if explicit_fp
                    else (matched_iv["prompt"] if matched_iv else shot["director_note"])
                )
                return {
                    "project_id": project_id,
                    "frame_index": frame_index,
                    "timecode": frame_to_timecode(frame_index, fps),
                    "shot_id": shot["shot_id"],
                    "shot_relative_s": rel_s,
                    "expected_frame_description": expected_desc,
                    "has_explicit_frame_override": explicit_fp is not None,
                    "active_interval": matched_iv,
                    "image_prompt": shot.get("image_prompt", ""),
                    "shot_prompt": shot["shot_prompt"],
                    "compiled_request": shot["compiled_request"],
                    "reference_assets": shot.get("reference_assets", []),
                    "model_params": shot.get("model_params", {}),
                }
        raise KeyError(f"帧号 {frame_index} 超出项目时间轴范围")

    def edit_frame(self, project_id: str, frame_index: int, description: str, *, is_keyframe: bool = True) -> dict[str, Any]:
        tl = self.get_timeline(project_id)
        state = tl["state"]
        fps = int(tl["fps"])
        hit = False
        for shot in state.get("shots", []):
            if int(shot["start_frame"]) <= frame_index <= int(shot["end_frame"]):
                shot.setdefault("frame_plans", {})[str(frame_index)] = {
                    "frame_index": frame_index,
                    "timecode": frame_to_timecode(frame_index, fps),
                    "description": description.strip(),
                    "source": "user_edit",
                    "is_keyframe": is_keyframe,
                }
                shot["compiled_request"] = self.compile_shot_request(shot).to_dict()
                hit = True
                break
        if not hit:
            raise KeyError(f"帧号 {frame_index} 不属于任何镜头")
        return self._save_new_version(project_id, state, fps=fps, note=f"编辑第 {frame_index} 帧画面规划")

    def edit_interval(
        self, project_id: str, shot_id: str, start_s: float, end_s: float, prompt: str
    ) -> dict[str, Any]:
        if end_s <= start_s:
            raise ValueError("区间结束时间必须大于开始时间")
        tl = self.get_timeline(project_id)
        state = tl["state"]
        hit = False
        for shot in state.get("shots", []):
            if shot["shot_id"] == shot_id:
                intervals = list(shot.get("intervals") or [])
                replaced = False
                for iv in intervals:
                    if abs(float(iv["start_s"]) - start_s) < 0.05 and abs(float(iv["end_s"]) - end_s) < 0.05:
                        iv["prompt"] = prompt.strip()
                        iv["source"] = "user_edit"
                        replaced = True
                        break
                if not replaced:
                    intervals.append({
                        "interval_id": f"{shot_id}_{uuid4().hex[:6]}",
                        "start_s": round(start_s, 2),
                        "end_s": round(end_s, 2),
                        "prompt": prompt.strip(),
                    })
                    intervals.sort(key=lambda x: float(x["start_s"]))
                shot["intervals"] = intervals
                shot["compiled_request"] = self.compile_shot_request(shot).to_dict()
                hit = True
                break
        if not hit:
            raise KeyError(f"镜头 {shot_id} 不存在")
        return self._save_new_version(project_id, state, fps=int(tl["fps"]), note=f"修改镜头 {shot_id} 区间 [{start_s}s-{end_s}s]")

    def edit_shot_prompt(
        self,
        project_id: str,
        shot_id: str,
        *,
        shot_prompt: str | None = None,
        negative_prompt: str | None = None,
        reference_assets: list[str] | None = None,
        model_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        tl = self.get_timeline(project_id)
        state = tl["state"]
        hit = False
        for shot in state.get("shots", []):
            if shot["shot_id"] == shot_id:
                if shot_prompt is not None:
                    shot["shot_prompt"] = shot_prompt.strip()
                if negative_prompt is not None:
                    shot["negative_prompt"] = negative_prompt.strip()
                if reference_assets is not None:
                    shot["reference_assets"] = list(reference_assets)
                if model_params is not None:
                    shot["model_params"] = {**shot.get("model_params", {}), **model_params}
                shot["compiled_request"] = self.compile_shot_request(shot).to_dict()
                hit = True
                break
        if not hit:
            raise KeyError(f"镜头 {shot_id} 不存在")
        return self._save_new_version(project_id, state, fps=int(tl["fps"]), note=f"更新镜头 {shot_id} 提示词与参数")

    def undo(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                meta = conn.execute("SELECT cursor_version FROM prompt_timelines WHERE project_id=?", (project_id,)).fetchone()
                if not meta:
                    raise KeyError(f"提示词时间轴不存在: {project_id}")
                cur = int(meta["cursor_version"])
                if cur > 1:
                    conn.execute(
                        "UPDATE prompt_timelines SET cursor_version=?, updated_at=? WHERE project_id=?",
                        (cur - 1, _now(), project_id),
                    )
                    conn.commit()
                return self.get_timeline(project_id)
            finally:
                conn.close()

    def redo(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                meta = conn.execute(
                    "SELECT current_version, cursor_version FROM prompt_timelines WHERE project_id=?",
                    (project_id,),
                ).fetchone()
                if not meta:
                    raise KeyError(f"提示词时间轴不存在: {project_id}")
                cur = int(meta["cursor_version"])
                top = int(meta["current_version"])
                if cur < top:
                    conn.execute(
                        "UPDATE prompt_timelines SET cursor_version=?, updated_at=? WHERE project_id=?",
                        (cur + 1, _now(), project_id),
                    )
                    conn.commit()
                return self.get_timeline(project_id)
            finally:
                conn.close()

    def diff_versions(self, project_id: str, v_from: int, v_to: int) -> dict[str, Any]:
        a = self.get_timeline(project_id, version=v_from)["state"]
        b = self.get_timeline(project_id, version=v_to)["state"]
        shot_diffs: list[dict[str, Any]] = []
        shots_a = {s["shot_id"]: s for s in a.get("shots", [])}
        shots_b = {s["shot_id"]: s for s in b.get("shots", [])}
        for sid in sorted(set(shots_a) | set(shots_b)):
            pa = (shots_a.get(sid) or {}).get("compiled_request", {}).get("positive_prompt", "")
            pb = (shots_b.get(sid) or {}).get("compiled_request", {}).get("positive_prompt", "")
            if pa != pb:
                diff_lines = list(difflib.unified_diff(
                    pa.splitlines(), pb.splitlines(),
                    fromfile=f"{sid}@v{v_from}", tofile=f"{sid}@v{v_to}", lineterm="",
                ))
                shot_diffs.append({
                    "shot_id": sid,
                    "before": pa,
                    "after": pb,
                    "unified_diff": diff_lines,
                })
        return {
            "project_id": project_id,
            "v_from": v_from,
            "v_to": v_to,
            "changed_shots": len(shot_diffs),
            "diffs": shot_diffs,
        }


_DEFAULT_ENGINE: PromptEngine | None = None
_ENGINE_LOCK = threading.Lock()


def get_prompt_engine() -> PromptEngine:
    global _DEFAULT_ENGINE
    with _ENGINE_LOCK:
        if _DEFAULT_ENGINE is None:
            _DEFAULT_ENGINE = PromptEngine()
        return _DEFAULT_ENGINE
