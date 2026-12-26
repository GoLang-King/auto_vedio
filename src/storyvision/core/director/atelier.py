"""Three-pass director: story, photography, and continuity review."""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError, field_validator

from storyvision.core.config import load_config
from storyvision.core.cost import BudgetExceeded, CostManager, UNIT_TOKEN_IN, UNIT_TOKEN_OUT
from storyvision.core.director.analyze import _enforce_director_rules, analyze_chapter, compact_shot_count
from storyvision.core.director.bible import MotionSpec, StoryBible
from storyvision.core.director.motion import reviewed_action
from storyvision.core.models import llm


class ShotDesign(BaseModel):
    subject: str = Field(min_length=15, max_length=1000)
    performance: str = Field(min_length=15, max_length=1000)
    set_design: str = Field(min_length=15, max_length=1000)
    light: str = Field(min_length=15, max_length=1000)
    optics: str = Field(min_length=15, max_length=1000)
    render: str = Field(min_length=15, max_length=1000)
    grade: str = Field(min_length=15, max_length=1000)
    image_prompt: str = Field(min_length=100, max_length=6000)
    video_prompt: str = Field(min_length=100, max_length=6000)
    continuity: str = Field(min_length=10, max_length=1000)
    review: str = Field(default="", max_length=1500)
    motion: MotionSpec | None = None

    @field_validator("motion", mode="before")
    @classmethod
    def optional_action_contract(cls, raw):
        if isinstance(raw, dict):
            try:
                return MotionSpec.model_validate(raw)
            except ValidationError:
                return None  # The reviewed natural-language prompt remains valid.
        return raw if isinstance(raw, MotionSpec) else None


FIELDS = (
    "subject=character silhouette, facial geometry, hair, clothes and prop identity, or explicitly no person; "
    "performance=gaze direction, eyelids, brows, lips, gesture and emotional change, only what is visible; "
    "set_design=foreground/midground/background, set materials and spatial blocking; "
    "light=key source direction and hardness, shadow fill, practicals and rim; "
    "optics=shot scale, camera height, framing, focus plane and depth; "
    "render=medium, material response, surface texture and level of stylization; "
    "grade=concrete shadow/midtone/highlight colors, contrast, rolloff, saturation, grain; "
    "image_prompt=ready-to-render static opening frame in English, before the physical event or lighting transition; "
    "video_prompt=ready-to-render English, start, one physical event and visible endpoint, camera and environment, continuity; "
    "continuity=unchanging spatial, identity, lighting and prop rules; review=Chinese rationale."
)


def validate_plan(bible: StoryBible, story: str, *, prompt_only: bool = False,
                  max_shots: int = 12, target_duration_s: float | None = None) -> None:
    if not prompt_only:
        _enforce_director_rules(bible, compact_shots=compact_shot_count(target_duration_s))
    elif len(bible.shots) < 1:
        raise ValueError("直接提示词制作至少应有一镜")
    if len(bible.shots) > max_shots:
        raise ValueError(f"单次制作最多 {max_shots} 镜；请按场景拆为多个片段")
    for shot in bible.shots:
        if not prompt_only and (not shot.source_text.strip() or shot.source_text not in story):
            raise ValueError(f"{shot.shot_id} 的原文摘录必须是逐字引用")
        if not shot.video_prompt.strip():
            raise ValueError(f"{shot.shot_id} 缺少视频提示词")


def make_plan(story: str, *, workdir: Path, title: str, brief: str,
              reference: dict | None, budget: float | None = None, progress=lambda _: None,
              route: dict | None = None, target_duration_s: float | None = None,
              design_props: bool = False) -> dict:
    wd = workdir
    settings = llm.llm_settings()
    cfg = load_config()
    pricing = dict(cfg.get("pricing") or {})
    if budget is not None:
        pricing["budget_cny"] = budget
    ledger = wd / "cost" / "cost_ledger.json"
    cm = CostManager(pricing, ledger=ledger, project_id=wd.name)
    cm.restore()
    calls = []
    from urllib.parse import urlsplit
    loopback = urlsplit(settings["base_url"]).hostname in {"127.0.0.1", "localhost", "::1"}

    def before(messages, limit, settings):
        if loopback or cm.budget_cny is None:
            return
        i = cm.unit_price("llm", UNIT_TOKEN_IN)
        o = cm.unit_price("llm", UNIT_TOKEN_OUT)
        if i is None or o is None or pricing.get("llm_price_endpoint") != settings["base_url"]:
            raise BudgetExceeded("请在 pricing 中配置本次导演模型端点及价格")
        cm.require_budget((len(json.dumps(messages, ensure_ascii=False).encode()) + 128) * i
                          + limit * o, what="分镜与提示词")

    def after(usage, _):
        calls.append(usage)
        if loopback:
            for key, unit in (("prompt_tokens", UNIT_TOKEN_IN), ("completion_tokens", UNIT_TOKEN_OUT)):
                cm.record(stage="director", service="llm_relay", model=usage["model"],
                          bucket="remote", units=usage[key], unit=unit, price=None,
                          note="回环 relay 可能转发外部上游；未配单价记 UNKNOWN，不计为零")
        else:
            cm.tokens("director", "llm", model=usage["model"], prompt_tokens=usage["prompt_tokens"],
                      completion_tokens=usage["completion_tokens"])
        cm.write(ledger, ledger.with_name("COST_REPORT.md"))

    # Provenance hashes are for local export validation, not a director-model input.
    visual_context = {k: v for k, v in (reference or {}).items() if k != "reference_only_sha256"}
    style = {"creative_brief": brief, "reference": visual_context, "style_route": route or {}}
    desired_shots: int | None = None
    max_allowed = 12
    compact_shots = compact_shot_count(target_duration_s)
    if target_duration_s:
        want = float(target_duration_s)
        # Keep each shot in the 4.5-7.5s narrative sweet spot by scaling shot count for long videos
        # (up to 150 shots for 15-20 minute theater-length films).
        desired_shots = max(4, min(150, round(want / 6.2)))
        max_allowed = max(12, min(160, desired_shots + 8))
        style["target_duration_s"] = round(want, 1)
        extra_dur = (
            f"用户设定目标成片总时长约 {round(want, 1)} 秒（约 {desired_shots} 个镜头，每镜 4.0–7.5 秒）。"
            "根据原文和画面叙事需要安排对白、旁白、环境声和有意留白。对白窗口应容纳完整语句，避免复述画面。"
        )
        if compact_shots:
            desired_shots = max_allowed = compact_shots
            extra_dur = (f"成片 {want:g} 秒、恰好 {compact_shots} 镜："
                         "选原文中的一个动作或反应形成连续小事件；允许只用环境声。")
        style["creative_brief"] = f"{brief}\n{extra_dur}".strip() if brief else extra_dur
    progress("第一轮 · 改编、角色档案、场景和分镜")
    if desired_shots and desired_shots > 14 and len(story) >= 200:
        # Multi-act chunked storyboarding for long-form videos (2–20 min):
        # keeps each LLM call crisp (~10-12 shots) while preserving shared cast & scenes.
        from storyvision.core.director.analyze import _coverage_segments
        act_count = max(2, min(12, round(desired_shots / 11)))
        act_segs = _coverage_segments(story, act_count)
        per_act = max(5, min(14, round(desired_shots / max(1, len(act_segs)))))
        merged_bible: StoryBible | None = None
        for act_i, seg in enumerate(act_segs, 1):
            progress(f"第一轮 · 长片分幕改编（第 {act_i}/{len(act_segs)} 幕）")
            chunk_text = story[seg["start"]:seg["end"]].strip()
            if len(chunk_text) < 20:
                continue
            act_ctx = dict(style)
            if merged_bible is not None:
                act_ctx["locked_cast_and_scenes"] = {
                    "characters": [c.model_dump() for c in merged_bible.characters],
                    "scenes": [sc.model_dump() for sc in merged_bible.scenes],
                    "props": [p.model_dump() for p in merged_bible.props],
                    "note": "请优先复用已有角色 ID 与场景 ID，保持人物服装外观完全连续；仅在出现新角色/新地点时新增 ID。",
                }
            part = analyze_chapter(
                chunk_text, **settings, max_retries=2, before_call=before, after_call=after,
                director_context=act_ctx, strict_source=True, token_limit=16384,
                target_shots_override=per_act, max_shots=max(12, per_act + 2), design_props=design_props,
            )
            if merged_bible is None:
                merged_bible = part
            else:
                # Merge characters & scenes without ID collisions, remapping shot refs cleanly.
                char_by_name = {c.name: c.id for c in merged_bible.characters}
                char_map: dict[str, str] = {}
                for c in part.characters:
                    if c.name in char_by_name:
                        char_map[c.id] = char_by_name[c.name]
                    elif any(x.id == c.id for x in merged_bible.characters):
                        new_id = f"C{len(merged_bible.characters) + 1}"
                        char_map[c.id] = new_id
                        merged_bible.characters.append(c.model_copy(update={"id": new_id}))
                        char_by_name[c.name] = new_id
                    else:
                        char_map[c.id] = c.id
                        merged_bible.characters.append(c)
                        char_by_name[c.name] = c.id
                scene_by_name = {sc.name: sc.id for sc in merged_bible.scenes}
                scene_map: dict[str, str] = {}
                for sc in part.scenes:
                    if sc.name in scene_by_name:
                        scene_map[sc.id] = scene_by_name[sc.name]
                    elif any(x.id == sc.id for x in merged_bible.scenes):
                        new_id = f"S{len(merged_bible.scenes) + 1}"
                        scene_map[sc.id] = new_id
                        merged_bible.scenes.append(sc.model_copy(update={"id": new_id}))
                        scene_by_name[sc.name] = new_id
                    else:
                        scene_map[sc.id] = sc.id
                        merged_bible.scenes.append(sc)
                        scene_by_name[sc.name] = sc.id
                prop_by_name = {p.name: p.id for p in merged_bible.props}
                used_prop_ids = set(prop_by_name.values())
                prop_map = {}
                for prop in part.props:
                    if prop.name in prop_by_name:
                        prop_map[prop.id] = prop_by_name[prop.name]
                        continue
                    index = len(used_prop_ids) + 1
                    prop_id = f"P{index}"
                    while prop_id in used_prop_ids:
                        index += 1
                        prop_id = f"P{index}"
                    prop_map[prop.id] = prop_id
                    used_prop_ids.add(prop_id)
                    prop_by_name[prop.name] = prop_id
                    merged_bible.props.append(prop.model_copy(update={"id": prop_id}))
                for sh in part.shots:
                    merged_bible.shots.append(sh.model_copy(update={
                        "scene_id": scene_map.get(sh.scene_id, sh.scene_id),
                        "characters": [char_map.get(cid, cid) for cid in sh.characters],
                        "props": [prop_map.get(pid, pid) for pid in sh.props],
                    }))
                merged_bible.timeline.extend(part.timeline)
        assert merged_bible is not None
        for idx_s, sh in enumerate(merged_bible.shots, 1):
            sh.shot_id = f"S{idx_s:02d}"
        bible = merged_bible
    else:
        bible = analyze_chapter(
            story, **settings, max_retries=2, before_call=before, after_call=after,
            director_context=style, strict_source=True, token_limit=16384,
            target_shots_override=desired_shots, max_shots=max_allowed, compact_shots=compact_shots, design_props=design_props,
        )
    used_props = {pid for shot in bible.shots for pid in shot.props}
    bible.props = [p for p in bible.props if p.id in used_props]
    if len(bible.props) > 120:
        raise ValueError("剧情使用的独立道具超过 120 个，需缩小单项目的制作规模")
    if target_duration_s and bible.shots:
        want = float(target_duration_s)
        cur_total = sum(max(2.0, float(s.duration or 3.5)) for s in bible.shots)
        if cur_total > 0:
            ratio = want / cur_total
            # Keep every shot within the 2.2-6.0s sweet spot (never bloat to 12s!)
            for s in bible.shots:
                scaled = round(max(2.2, min(6.0, float(s.duration or 3.5) * ratio)), 2)
                s.duration = scaled
    if title.strip():
        bible.title = title.strip()
    if route and not reference:
        bible.style = "; ".join(str(route[k]) for k in ("medium", "palette", "lighting", "texture"))
    from storyvision.core.director.reference import prompt_reference_block
    reference_block = prompt_reference_block(reference)
    design = {}
    warnings = []
    batch_size = 3 if len(bible.shots) >= 15 else 2
    for index in range(0, len(bible.shots), batch_size):
        batch = bible.shots[index:index+batch_size]
        context = {
            **style, "look": bible.look.model_dump() if bible.look else bible.style,
            "logline": bible.logline, "characters": [x.model_dump() for x in bible.characters],
            "scenes": [x.model_dump() for x in bible.scenes],
            "timeline": [x.model_dump() for x in bible.timeline],
            "adjacent_shots": [
                {k: x.model_dump()[k] for k in ("shot_id", "scene_id", "visual", "action", "continuity")}
                for x in bible.shots if x not in batch
            ],
            "prior_designed_shots": {k: {f: v[f] for f in ("subject", "light", "grade", "continuity")}
                                     for k, v in list(design.items())[-4:]},
            "shots": [x.model_dump() for x in batch],
        }

        def generate(stage, extra, targets=None):
            targets = targets or batch
            ids = [s.shot_id for s in targets]
            sample = {"shots": [{"shot_id": sid, **{k: "..." for k in ShotDesign.model_fields}}
                                for sid in ids]}
            for row in sample["shots"]:
                row["motion"] = {k: "..." for k in MotionSpec.model_fields}
            messages = [
                {"role": "system", "content": (
                    f"You are a short-drama {stage}. Only design these target shots: {ids}. "
                    f"Return JSON in exactly this shape: {json.dumps(sample)}. "
                    f"Field definitions: {FIELDS} "
                    "Fill motion as an object with initial, event, result, camera, atmosphere. "
                    "The result must be visibly reached in this shot, not 'begins to', a mood, or an offscreen event. "
                    "For a handoff name who grips the object and who releases it; keep the same object attached to the correct fingers. "
                    "Make camera instructions compatible with the single planned move and with the physical action. "
                    "Do not introduce plot or copy identities from reference. Reference supplies visual language only. "
                    "Use verifiable details rather than adjective lists. Maintain original cast and layouts. "
                    "Keep image_prompt entirely in motion.initial, including opening lighting and prop ownership. "
                    "Exclude event/result states and moving-camera instructions from image_prompt. "
                    "Video prompt should not ask the renderer to paint text or cut. "
                    "Preserve character identity, costume and physical prop geometry across shots; "
                    "track a prop's position and state when a story beat changes it. "
                    "Honor the planned shot_size, camera_angle, camera_movement and duration for every "
                    "target shot. Vary framing, camera height, lens, gaze direction, blocking and lighting "
                    "between adjacent shots: never flatten a sequence into repeated medium eye-level "
                    "tripod compositions. Each optics field must restate the planned shot scale and angle; "
                    "each video prompt must visibly change action or camera motion where planned. "
                    "For on-screen writing, reserve clean area and use the post-production subtitle layer. "
                    "A single named character must appear only once in the first frame. Never depict the same "
                    "character both as a foreground shoulder or reflection and as a second full body in depth. "
                    "If using an over-the-shoulder view of a lone character, show only that one continuous body "
                    "from behind; otherwise choose a single-position medium shot. Do not request pseudo-writing "
                    "on letters, screens or signs in generated pixels: use an unmarked surface for post text. "
                    "In a reference, honor the declared role of that clip rather than blending all roles. "
                    "Review must explain what was improved. Adjacent shots are context only."
                )},
                {"role": "user", "content": json.dumps({**context, "shots": [s.model_dump() for s in targets], **extra}, ensure_ascii=False)},
            ]
            for attempt in range(2):
                before(messages, 8192, settings)
                usage = {}
                try:
                    raw = llm._chat(messages, **settings, max_tokens=8192, usage_out=usage, temperature=.45)
                    data = llm._extract_json(raw)
                    if not isinstance(data, dict):
                        raise ValueError("顶层结构需要 JSON object")
                    rows = data.get("shots", data)
                    if isinstance(rows, list):
                        rows = {str(row["shot_id"]): row for row in rows}
                    if not isinstance(rows, dict) or not set(ids).issubset(rows):
                        raise ValueError(f"需要镜头 {ids}；实际收到 {list(rows) if isinstance(rows, dict) else type(rows).__name__}")
                    parsed = {}
                    for key in ids:
                        motion = MotionSpec.model_validate(rows[key].get("motion"))
                        if not all(value.strip() for value in (motion.initial, motion.event, motion.result)):
                            raise ValueError(f"{key} needs nonempty initial, event and result motion fields")
                        parsed[key] = ShotDesign.model_validate({**rows[key], "motion": motion})
                    return parsed
                except (ValueError, TypeError, KeyError) as exc:
                    if attempt:
                        raise RuntimeError(f"{stage} 输出不符合提示词结构：{exc}") from exc
                    messages.append({"role": "user", "content": f"Retry full JSON. Required IDs {ids}. Fix: {exc}"})
                finally:
                    if usage:
                        after(usage, settings)

        names = " / ".join(s.shot_id for s in batch)
        progress(f"第二轮 · 摄影与表演 {names}")
        try:
            draft = generate("director of photography", {})
        except BudgetExceeded:
            raise
        except (RuntimeError, OSError):
            draft = {}
            for shot in batch:
                draft.update(generate("director of photography", {}, targets=[shot]))
        progress(f"第三轮 · 连续性复核 {names}")
        try:
            reviewed = generate("continuity editor", {"draft": {k: v.model_dump() for k, v in draft.items()},
                                                       "review_notes": "Check reference, grounding, continuity, cause and effect; fix vague details. For each shot count visible people in the first frame: one named character cannot occupy both foreground and background. Remove impossible over-the-shoulder geometry and keep letters/screens blank for exact text added in post."})
        except (ValueError, RuntimeError, OSError) as exc:
            if isinstance(exc, BudgetExceeded):
                raise
            warnings.append(f"{names} 复核未完成；保留已校验摄影稿：{str(exc)[:180]}")
            reviewed = draft
        for shot in batch:
            row = reviewed[shot.shot_id]
            # The reviewed image field describes the opening frame. The other
            # design fields may contain later actions or lighting transitions.
            shot.image_prompt = "\n".join([
                row.image_prompt,
                f"Opening state: {row.motion.initial}",
                f"Framing: {shot.shot_size}; camera angle: {shot.camera_angle}.",
                reference_block,
            ])
            shot.video_prompt = (
                f"{reviewed_action(row.motion, row.video_prompt)}\nFraming contract: {shot.shot_size}; camera angle: {shot.camera_angle}; "
                f"camera movement: {shot.camera_movement}; duration: {shot.duration:.1f}s."
                f"\nContinuity: {row.continuity}"
            ) + (
                "\n" + reference_block if reference_block else "")
            shot.continuity = row.continuity
            shot.motion = row.motion
            design[shot.shot_id] = row.model_dump(exclude={"image_prompt", "video_prompt"})
    validate_plan(bible, story, max_shots=max(60, len(bible.shots)), target_duration_s=target_duration_s)
    return {"bible": bible.model_dump(), "design": design, "usage": calls, "warnings": warnings,
            "requested_model": settings["model"], "reference": reference}
