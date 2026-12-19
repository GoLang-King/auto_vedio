"""Three-pass director: story, photography, and continuity review."""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

from storyvision.core.config import load_config
from storyvision.core.cost import BudgetExceeded, CostManager, UNIT_TOKEN_IN, UNIT_TOKEN_OUT
from storyvision.core.director.analyze import _enforce_director_rules, analyze_chapter
from storyvision.core.director.bible import StoryBible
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


FIELDS = (
    "subject=character silhouette, facial geometry, hair, clothes and prop identity, or explicitly no person; "
    "performance=gaze direction, eyelids, brows, lips, gesture and emotional change, only what is visible; "
    "set_design=foreground/midground/background, set materials and spatial blocking; "
    "light=key source direction and hardness, shadow fill, practicals and rim; "
    "optics=shot scale, camera height, framing, focus plane and depth; "
    "render=medium, material response, surface texture and level of stylization; "
    "grade=concrete shadow/midtone/highlight colors, contrast, rolloff, saturation, grain; "
    "image_prompt=ready-to-render first frame in English; "
    "video_prompt=ready-to-render English, start, one physical event and visible endpoint, camera and environment, continuity; "
    "continuity=unchanging spatial, identity, lighting and prop rules; review=Chinese rationale."
)


def validate_plan(bible: StoryBible, story: str, *, prompt_only: bool = False) -> None:
    if not prompt_only:
        _enforce_director_rules(bible)
    elif len(bible.shots) != 1:
        raise ValueError("直接提示词制作应是一镜")
    if len(bible.shots) > 12:
        raise ValueError("单次制作最多 12 镜；请按场景拆为多个片段")
    for shot in bible.shots:
        if not prompt_only and (not shot.source_text.strip() or shot.source_text not in story):
            raise ValueError(f"{shot.shot_id} 的原文摘录必须是逐字引用")
        if not shot.video_prompt.strip():
            raise ValueError(f"{shot.shot_id} 缺少视频提示词")


def make_plan(story: str, *, workdir: Path, title: str, brief: str,
              reference: dict | None, budget: float | None = None, progress=lambda _: None,
              route: dict | None = None, target_duration_s: float | None = None) -> dict:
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

    style = {"creative_brief": brief, "reference": reference or {}, "style_route": route or {}}
    if target_duration_s:
        style["target_duration_s"] = round(float(target_duration_s), 1)
        extra_dur = f"用户设定目标成片总时长约 {round(float(target_duration_s), 1)} 秒，请合理规划镜头数量与各镜时长（单镜 2.5–10 秒）使全片总时长接近该目标。"
        style["creative_brief"] = f"{brief}\n{extra_dur}".strip() if brief else extra_dur
    progress("第一轮 · 改编、角色档案、场景和分镜")
    bible = analyze_chapter(story, **settings, before_call=before, after_call=after,
                            director_context=style, strict_source=True, token_limit=16384)
    if target_duration_s and bible.shots:
        want = float(target_duration_s)
        cur_total = sum(max(1.5, float(s.duration or 3.0)) for s in bible.shots)
        if cur_total > 0:
            ratio = want / cur_total
            for s in bible.shots:
                scaled = round(max(2.0, min(12.0, float(s.duration or 3.0) * ratio)), 2)
                s.duration = scaled
    if title.strip():
        bible.title = title.strip()
    if route and not reference:
        bible.style = "; ".join(str(route[k]) for k in ("medium", "palette", "lighting", "texture"))
    from storyvision.core.director.reference import prompt_reference_block
    reference_block = prompt_reference_block(reference)
    design = {}
    warnings = []
    for index in range(0, len(bible.shots), 2):
        batch = bible.shots[index:index+2]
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
            messages = [
                {"role": "system", "content": (
                    f"You are a short-drama {stage}. Only design these target shots: {ids}. "
                    f"Return JSON in exactly this shape: {json.dumps(sample)}. "
                    f"Field definitions: {FIELDS} "
                    "Do not introduce plot or copy identities from reference. Reference supplies visual language only. "
                    "Use verifiable details rather than adjective lists. Maintain original cast and layouts. "
                    "Keep image prompt static; video prompt should not ask the renderer to paint text or cut. "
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
                    return {k: ShotDesign.model_validate(rows[k]) for k in ids}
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
            shot.image_prompt = "\n".join([
                row.image_prompt, f"Subject: {row.subject}", f"Performance: {row.performance}",
                f"Set: {row.set_design}", f"Lighting: {row.light}", f"Optics: {row.optics}",
                f"Rendering: {row.render}", f"Grade: {row.grade}",
                f"Framing contract: {shot.shot_size}; camera angle: {shot.camera_angle}; "
                f"camera movement: {shot.camera_movement}; duration: {shot.duration:.1f}s.",
                reference_block,
            ])
            shot.video_prompt = (
                f"{row.video_prompt}\nFraming contract: {shot.shot_size}; camera angle: {shot.camera_angle}; "
                f"camera movement: {shot.camera_movement}; duration: {shot.duration:.1f}s."
                f"\nContinuity: {row.continuity}"
            ) + (
                "\n" + reference_block if reference_block else "")
            shot.continuity = row.continuity
            shot.motion = None
            design[shot.shot_id] = row.model_dump(exclude={"image_prompt", "video_prompt"})
    validate_plan(bible, story)
    return {"bible": bible.model_dump(), "design": design, "usage": calls, "warnings": warnings,
            "requested_model": settings["model"], "reference": reference}
