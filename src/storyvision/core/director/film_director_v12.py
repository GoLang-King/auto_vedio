"""StoryVision V12.0 — 11 角色专业 AI 导演系统（分阶段多专家编排）。

彻底废除固定 3 镜头模板，建立真实影视制作流程：
1. 编剧 Agent (Screenwriter)       -> 故事改编、场次剧本、对白与主题
2. 导演 Agent (Director)           -> 整体叙事弧线、情绪递进与视觉母题
3. 角色设计 Agent (Character)      -> 角色资产、五官/服装/多角度定妆规划
4. 美术指导 Agent (ArtDirector)    -> 统一场景空间、道具、画风规范
5. 分镜 Agent (Storyboard)         -> 按目标时长与参考节奏动态拆分多镜头（绝不固定3镜）
6. 摄影指导 Agent (Cinematography) -> 构图、景别、焦段、景深、光线与运镜
7. 表演指导 Agent (Performance)    -> 微表情、眼神、肢体动作与物体交互
8. 提示词 Agent (PromptCompiler)   -> 12 层继承规则编译为 Ref2VA/SDXL 实际模型提示词
9. 声音指导 Agent (SoundDirector)  -> 对白、环境音、拟音、配乐与静默设计
10. 剪辑 Agent (Editor)            -> 镜头衔接、节奏曲线与音画同步规划
11. 质量审查 Agent (QualityReview) -> 审片标准与问题镜头局部重生成策略

所有职责由同一个本地导演大模型（8899 qwen4-35b-a3b）分阶段串行承担，
不额外占用多模型显存，并全程记录每阶段真实调用的 Skills 调用链（skill_chain）。
"""

from __future__ import annotations

import json
import math
import os
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from storyvision.domains.video_strategies import resolve_strategy
from storyvision.skills.registry import get_skill_registry

DIRECTOR_ROLES: tuple[tuple[str, str, str], ...] = (
    ("screenwriter", "编剧 Agent", "screenwriting"),
    ("director", "导演 Agent", "directing"),
    ("character_designer", "角色设计 Agent", "character_design"),
    ("art_director", "美术指导 Agent", "art_direction"),
    ("storyboard_artist", "分镜 Agent", "storyboard_design"),
    ("cinematographer", "摄影指导 Agent", "cinematography"),
    ("performance_director", "表演指导 Agent", "character_modeling"),
    ("prompt_compiler", "提示词 Agent", "video_prompting"),
    ("sound_director", "声音指导 Agent", "music_sfx"),
    ("editor", "剪辑 Agent", "film_editing"),
    ("quality_reviewer", "质量审查 Agent", "visual_quality_audit"),
)


@dataclass
class CharacterAssetSpec:
    asset_id: str
    name: str
    age_build: str
    face_hair: str
    wardrobe: str
    angles_required: list[str] = field(default_factory=lambda: ["front_neutral", "side_profile", "three_quarter_expression"])
    reference_images: list[str] = field(default_factory=list)
    locked: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "name": self.name,
            "age_build": self.age_build,
            "face_hair": self.face_hair,
            "wardrobe": self.wardrobe,
            "angles_required": self.angles_required,
            "reference_images": self.reference_images,
            "locked": self.locked,
        }


@dataclass
class SceneAssetSpec:
    asset_id: str
    name: str
    spatial_layout: str
    light_direction: str
    color_palette: str
    key_props: list[str] = field(default_factory=list)
    reference_images: list[str] = field(default_factory=list)
    locked: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "name": self.name,
            "spatial_layout": self.spatial_layout,
            "light_direction": self.light_direction,
            "color_palette": self.color_palette,
            "key_props": self.key_props,
            "reference_images": self.reference_images,
            "locked": self.locked,
        }


def _call_llm_json(system: str, user: str, *, timeout_s: float = 40.0) -> tuple[dict[str, Any] | None, str]:
    url = os.environ.get("STORYVISION_LLM_URL", "http://127.0.0.1:8899/v1/chat/completions")
    model = os.environ.get("STORYVISION_LLM_MODEL", "qwen4-35b-a3b")
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.3,
        "response_format": {"type": "json_object"},
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        content = str(d["choices"][0]["message"]["content"]).strip()
        if content.startswith("```"):
            content = content.strip("`")
            if content.lower().startswith("json"):
                content = content[4:].strip()
        return json.loads(content), f"llm:{model}"
    except Exception as exc:
        return None, f"fallback:{str(exc)[:140]}"


def _load_reference_template(reference_template_id: str | None) -> dict[str, Any] | None:
    if not reference_template_id:
        return None
    tpl_file = Path("/home/user/projects/pyproject/auto_vedio/docs/v12.0/references/reusable_templates.json")
    if not tpl_file.is_file():
        return None
    try:
        data = json.loads(tpl_file.read_text("utf-8"))
        return data.get(reference_template_id)
    except Exception:
        return None


def compile_12_layer_shot_prompt(
    *,
    world_theme: str,
    overall_style: str,
    character_anchors: str,
    scene_space: str,
    lighting_color: str,
    composition: str,
    camera_motion: str,
    character_action: str,
    expression: str,
    temporal_progression: str,
    keyframe_condition: str,
    negative_constraints: str,
) -> dict[str, Any]:
    """严格按 V12.0 第六节 12 层继承关系编译模型提示词。"""
    layers = {
        "01_theme_worldview": world_theme,
        "02_overall_style": overall_style,
        "03_character_identity": character_anchors,
        "04_scene_space": scene_space,
        "05_lighting_color": lighting_color,
        "06_composition": composition,
        "07_camera_motion": camera_motion,
        "08_character_action": character_action,
        "09_character_expression": expression,
        "10_temporal_change": temporal_progression,
        "11_keyframe_condition": keyframe_condition,
        "12_negative_and_params": negative_constraints,
    }
    positive_parts = [
        v.strip() for k, v in layers.items()
        if k != "12_negative_and_params" and isinstance(v, str) and v.strip()
    ]
    return {
        "layers_12": layers,
        "compiled_positive": ". ".join(positive_parts),
        "compiled_negative": negative_constraints,
    }


def compile_concise_ref2va_prompt(
    *,
    style: str,
    shot_size: str,
    camera_motion: str,
    subject_anchor: str,
    action_start: str,
    action_process: str,
    action_end: str,
    scene_lighting: str,
    has_character_ref: bool,
) -> str:
    """V12.1 精炼结构化动作提示词编译器（起始状态 -> 动作过程 -> 结束状态），避免臃肿形容词堆叠导致模型忽略核心动作。"""
    ref_clause = (
        "Keep exact face, hair, age, and wardrobe of the person in <Picture 1>, positioned in the composition of <Picture 2>."
        if has_character_ref
        else "Animate <Picture 1> directly with continuous physical realism."
    )
    style_tag = {
        "handdrawn_anime": "2D hand-drawn cel animation, consistent ink outlines and painted watercolor background, no 3D CGI",
        "natural_landscape": "35mm documentary nature cinematography, authentic physics of wind, water, and clouds, natural exposure",
    }.get(style, "35mm naturalistic live-action cinema, authentic human skin and fabrics, motivated lighting")
    parts = [
        ref_clause,
        f"{shot_size}, {camera_motion}.",
        f"Subject: {subject_anchor}." if subject_anchor else "",
        f"Start: {action_start}. Action: {action_process}. End: {action_end}.",
        f"Lighting & space: {scene_lighting}.",
        style_tag + ".",
    ]
    return " ".join(p.strip() for p in parts if p.strip())


def plan_film_v12(
    *,
    title: str,
    story_or_concept: str,
    style: str = "realistic_cinema",
    target_duration_s: float = 60.0,
    reference_template_id: str | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    """执行 V12.1 升级版 11 角色 AI 导演规划：全片状态机 + 逐镜6问 + 180°轴线 + 结构化动作提示词 + 声音声线锁定。"""
    from storyvision.core.audio.sound_studio_v12 import lock_character_voices

    strategy = resolve_strategy(style)
    ref_tpl = _load_reference_template(reference_template_id)
    reg = get_skill_registry()
    skill_chain: list[dict[str, Any]] = []

    # 按目标时长与推荐单镜时长动态计算镜头数（严禁固定 3 镜头）
    lo, hi = strategy.recommended_shot_s
    avg_shot = (lo + hi) / 2.0
    target_shots = max(4, min(36, int(math.ceil(max(12.0, target_duration_s) / avg_shot))))

    # 1. 记录核心 Skills 调用链（真实经过 SkillRegistry 校验与日志落盘）
    for role_id, role_zh, skill_id in DIRECTOR_ROLES:
        rec = reg.invoke(
            skill_id,
            {
                "intent": f"{title}: {story_or_concept[:300]}",
                "text": story_or_concept[:600],
                "premise": title,
                "style_route": strategy.strategy_id,
                "shot_spec": f"{title} ({target_duration_s}s, {target_shots} shots)",
                "landscape_brief": story_or_concept[:300],
            },
            stage=role_id,
            use_llm=False,
        )
        skill_chain.append({
            "role_id": role_id,
            "role_zh": role_zh,
            "skill_id": skill_id,
            "version": rec.version,
            "validation_ok": rec.validation_ok,
            "output_summary": {k: str(v)[:140] for k, v in rec.output.items()},
        })

    # 2. 两阶段分治调用本地导演大模型（qwen4-35b-a3b），强化全片故事状态与 6 问约束
    llm_plan = None
    llm_mode = "deterministic_structured"
    stage_decisions: dict[str, Any] = {}
    if use_llm:
        ref_note = f"\n参考模板规律：{json.dumps(ref_tpl.get('summary'), ensure_ascii=False)[:600]}" if ref_tpl else ""
        style_ban = (
            "禁止堆叠无剧情价值的建筑、车辆和街道空镜头，主角必须持续驱动故事。"
            if strategy.strategy_id == "handdrawn_anime"
            else "禁止连续堆叠无意义的人物面部特写，必须交替中景/全景/过肩正反打/道具互动推进叙事，遵守180度轴线与视线匹配。"
            if strategy.strategy_id == "realistic_cinema"
            else "聚焦高运动复杂度自然物理变化（海浪拍岸、溪流奔涌、云雾翻腾、草甸随风起伏），严禁人物入镜。"
        )
        stage_a_prompt = (
            f"为原创作品《{title}》建立全片故事状态与影视资产圣经（精炼纯JSON）：\n"
            f"内容：{story_or_concept[:1200]}\n画风：{strategy.label_zh}，时长：{target_duration_s}秒。{ref_note}\n"
            f"硬性创作纪律：{style_ban}\n"
            f"返回 JSON 键：theme_worldview, director_vision, "
            f"film_state(含 story_background, character_relationships, character_motivations, dramatic_conflict, emotion_arc, prop_states, time_location_progression), "
            f"script_beats(4-6条), "
            f"characters(数组: asset_id, name, gender, age_build, face_hair, wardrobe), "
            f"scenes(数组: asset_id, name, spatial_layout, light_direction, color_palette, key_props), "
            f"sound_design(dialogue_notes, ambient_sfx, music_mood, silence_beats)。"
        )
        stage_a, mode_a = _call_llm_json(
            "你是电影编剧、导演、角色设计、美术指导与声音指导专家。严格输出精炼纯 JSON。",
            stage_a_prompt,
            timeout_s=65.0,
        )
        stage_decisions["stage_a_creative_bible"] = {"mode": mode_a, "ok": stage_a is not None}

        if stage_a:
            plan_shot_n = min(target_shots, 12)
            stage_b_prompt = (
                f"基于以下全片状态与资产圣经，拆分 {plan_shot_n} 个严格连贯的新镜头（纯JSON）：\n"
                f"资产与状态：{json.dumps(stage_a, ensure_ascii=False)[:1800]}\n"
                f"硬性纪律：{style_ban}\n"
                f"每个镜头必须回答6问(why_needed, plot_advancement, character_action, emotion_shift, transition_from_prev, inherit_to_next)，"
                f"并给出精炼英文动作三段(action_start_en, action_process_en, action_end_en)及中文台词/旁白(dialogue_zh, speaker_id, foley_recipe)。\n"
                f"返回 JSON 键：editing_rhythm, shots(长度{plan_shot_n}数组，每项含 shot_id, duration_s, scene_id, character_ids, "
                f"shot_size, lens_mm, camera_motion, lighting_color, action_start_en, action_process_en, action_end_en, "
                f"expression, dialogue_zh, speaker_id, foley_recipe, why_needed, plot_advancement, emotion_shift, transition_from_prev, inherit_to_next, "
                f"keyframe_prompt_en)。"
            )
            stage_b, mode_b = _call_llm_json(
                "你是电影分镜师、摄影指导、表演指导、提示词工程师与剪辑师。严格输出精炼纯 JSON。",
                stage_b_prompt,
                timeout_s=75.0,
            )
            stage_decisions["stage_b_storyboard_and_prompts"] = {"mode": mode_b, "ok": stage_b is not None}
            if stage_b and isinstance(stage_b.get("shots"), list) and len(stage_b["shots"]) >= 4:
                llm_plan = {**stage_a, "shots": stage_b["shots"], "editing_rhythm": stage_b.get("editing_rhythm", "")}
                llm_mode = mode_b
            else:
                llm_mode = f"{mode_a}+stage_b_{mode_b}"
        else:
            llm_mode = mode_a

    # 3. 校验并装配 12 层继承提示词 + 全片状态机 + 角色/场景资产库 + 声线锁定
    if llm_plan and isinstance(llm_plan.get("shots"), list) and len(llm_plan["shots"]) >= 4:
        theme = str(llm_plan.get("theme_worldview") or f"Original cinematic story: {title}")
        vision = str(llm_plan.get("director_vision") or "Grounded emotional progression with coherent visual continuity")
        film_state = llm_plan.get("film_state") or {}
        chars_raw = llm_plan.get("characters") or []
        scenes_raw = llm_plan.get("scenes") or []
        sound_design = llm_plan.get("sound_design") or {}
        raw_shots = llm_plan["shots"]
    else:
        theme = f"Original cinematic work '{title}': {story_or_concept[:160]}"
        vision = "Three-act visual progression: quiet atmospheric setup -> character/environment escalation -> resonant closure"
        film_state = {
            "story_background": story_or_concept[:200],
            "character_relationships": "central protagonist navigating emotional turning point",
            "character_motivations": "resolve unspoken tension and reach quiet closure",
            "dramatic_conflict": "inner hesitation versus time passing",
            "emotion_arc": "restraint -> recognition -> quiet release",
            "prop_states": ["primary narrative prop retained consistently across shots"],
            "time_location_progression": "continuous single-evening or seasonal progression",
        }
        chars_raw = [] if strategy.strategy_id == "natural_landscape" else [{
            "asset_id": "CHAR_01", "name": "主角", "gender": "女", "age_build": "young adult, natural posture",
            "face_hair": "authentic facial features, natural dark hair", "wardrobe": "textured everyday coat",
        }]
        scenes_raw = [{
            "asset_id": "SCENE_01", "name": f"{title} 主场景",
            "spatial_layout": "clear foreground, midground subject, atmospheric background depth",
            "light_direction": "motivated natural side-key light", "color_palette": "filmic restrained palette",
            "key_props": ["primary narrative prop"],
        }]
        sound_design = {"music_mood": "nostalgia", "ambient_sfx": "rain" if strategy.strategy_id == "realistic_cinema" else "wind", "silence_beats": ["pre-climax pause"]}
        per_dur = round(target_duration_s / target_shots, 2)
        beats = ["establishing atmosphere", "entering focal space", "subtle turning detail", "deepening tension", "emotional pivot", "quiet aftermath"]
        raw_shots = [
            {
                "shot_id": f"S{i:02d}",
                "duration_s": per_dur,
                "scene_id": scenes_raw[0]["asset_id"],
                "character_ids": [c["asset_id"] for c in chars_raw],
                "shot_size": ["wide", "medium wide", "medium", "over-the-shoulder"][(i - 1) % 4],
                "lens_mm": ["28mm", "35mm", "50mm", "50mm"][(i - 1) % 4],
                "camera_motion": ["slow dolly in", "calibrated lateral pan", "steady tripod", "gentle tracking"][(i - 1) % 4],
                "lighting_color": "natural directional light with preserved shadows",
                "action_start_en": f"Subject begins {beats[(i - 1) % len(beats)]}",
                "action_process_en": f"Moves naturally through the frame advancing beat {i}",
                "action_end_en": "Settles into a motivated look toward the next spatial cue",
                "expression": "subtle authentic emotion, natural eye line",
                "dialogue_zh": "",
                "speaker_id": chars_raw[0]["asset_id"] if chars_raw else "NARRATOR",
                "foley_recipe": "footsteps" if chars_raw else "wind",
                "why_needed": f"Advance narrative beat {i} without redundant filler",
                "plot_advancement": beats[(i - 1) % len(beats)],
                "emotion_shift": "gradual deepening",
                "transition_from_prev": "180-degree axis and eyeline preserved",
                "inherit_to_next": "exact wardrobe, prop state, and light direction",
                "keyframe_prompt_en": f"{strategy.positive_grammar}, {title}, shot {i}, {beats[(i - 1) % len(beats)]}",
            }
            for i in range(1, target_shots + 1)
        ]

    characters = [
        {
            **CharacterAssetSpec(
                asset_id=str(c.get("asset_id") or f"CHAR_{idx:02d}"),
                name=str(c.get("name") or f"角色{idx}"),
                age_build=str(c.get("age_build") or "natural proportions"),
                face_hair=str(c.get("face_hair") or "authentic facial texture"),
                wardrobe=str(c.get("wardrobe") or "consistent wardrobe"),
            ).to_dict(),
            "gender": str(c.get("gender") or ""),
        }
        for idx, c in enumerate(chars_raw, 1)
    ]
    voice_map = lock_character_voices(characters)
    for ch in characters:
        ch["locked_voice"] = voice_map.get(ch["asset_id"], voice_map["NARRATOR"])

    scenes = [
        SceneAssetSpec(
            asset_id=str(s.get("asset_id") or f"SCENE_{idx:02d}"),
            name=str(s.get("name") or f"场景{idx}"),
            spatial_layout=str(s.get("spatial_layout") or "layered foreground-midground-background"),
            light_direction=str(s.get("light_direction") or "natural directional key"),
            color_palette=str(s.get("color_palette") or "cinematic balanced palette"),
            key_props=list(s.get("key_props") or []),
        ).to_dict()
        for idx, s in enumerate(scenes_raw, 1)
    ]
    char_by_id = {c["asset_id"]: c for c in characters}
    scene_by_id = {s["asset_id"]: s for s in scenes}

    compiled_shots: list[dict[str, Any]] = []
    for idx, s in enumerate(raw_shots, 1):
        sid = str(s.get("shot_id") or f"S{idx:02d}")
        c_ids = [cid for cid in list(s.get("character_ids") or []) if cid in char_by_id]
        c_text = "; ".join(
            f"{char_by_id[cid]['name']} ({char_by_id[cid]['age_build']}, {char_by_id[cid]['face_hair']}, {char_by_id[cid]['wardrobe']})"
            for cid in c_ids
        )
        sc = scene_by_id.get(str(s.get("scene_id") or "")) or (scenes[0] if scenes else {})
        sc_text = f"{sc.get('name', '')}: {sc.get('spatial_layout', '')}" if sc else "coherent continuous environment"

        act_start = str(s.get("action_start_en") or s.get("action") or "Subject enters poised in frame")
        act_proc = str(s.get("action_process_en") or s.get("video_motion_prompt_en") or "Performs natural continuous movement")
        act_end = str(s.get("action_end_en") or s.get("temporal_change") or "Completes gesture with motivated gaze")

        concise_video_prompt = compile_concise_ref2va_prompt(
            style=strategy.strategy_id,
            shot_size=f"{s.get('shot_size', 'medium')} shot ({s.get('lens_mm', '35mm')})",
            camera_motion=str(s.get("camera_motion") or "steady cinema camera"),
            subject_anchor=c_text or sc_text,
            action_start=act_start,
            action_process=act_proc,
            action_end=act_end,
            scene_lighting=str(s.get("lighting_color") or sc.get("light_direction") or "motivated natural light"),
            has_character_ref=bool(c_ids),
        )

        compiled = compile_12_layer_shot_prompt(
            world_theme=theme,
            overall_style=strategy.positive_grammar,
            character_anchors=c_text or "environment-led composition without stray characters",
            scene_space=sc_text,
            lighting_color=str(s.get("lighting_color") or sc.get("light_direction") or "natural film lighting"),
            composition=f"{s.get('shot_size', 'medium')} shot, {s.get('lens_mm', '35mm')} cinema lens",
            camera_motion=str(s.get("camera_motion") or "steady calibrated cinema camera"),
            character_action=f"{act_start} -> {act_proc} -> {act_end}",
            expression=str(s.get("expression") or "natural subtle expression"),
            temporal_progression=f"{act_start} -> {act_end}",
            keyframe_condition=(
                "Lock character identity/wardrobe from <Picture 1> and staging from <Picture 2>"
                if c_ids else "Animate <Picture 1> preserving natural physics and lighting"
            ),
            negative_constraints=strategy.negative_grammar,
        )
        compiled_shots.append({
            "shot_id": sid,
            "duration_s": round(max(2.0, float(s.get("duration_s") or avg_shot)), 2),
            "scene_id": sc.get("asset_id", ""),
            "character_ids": c_ids,
            "shot_size": str(s.get("shot_size") or "medium"),
            "lens_mm": str(s.get("lens_mm") or "35mm"),
            "camera_motion": str(s.get("camera_motion") or "steady"),
            "dialogue_zh": str(s.get("dialogue_zh") or ""),
            "speaker_id": str(s.get("speaker_id") or (c_ids[0] if c_ids else "NARRATOR")),
            "foley_recipe": str(s.get("foley_recipe") or ""),
            "dialogue_or_audio": str(s.get("dialogue_or_audio") or s.get("dialogue_zh") or ""),
            "director_six_questions": {
                "why_needed": str(s.get("why_needed") or "Advances visual narrative beat"),
                "plot_advancement": str(s.get("plot_advancement") or act_proc[:120]),
                "character_action": f"{act_start} -> {act_proc} -> {act_end}",
                "emotion_shift": str(s.get("emotion_shift") or "sustained emotional progression"),
                "transition_from_prev": str(s.get("transition_from_prev") or "180-degree axis and eyeline preserved"),
                "inherit_to_next": str(s.get("inherit_to_next") or "wardrobe, prop state, and light direction"),
            },
            "keyframe_prompt": str(s.get("keyframe_prompt_en") or compiled["compiled_positive"]),
            "video_prompt": concise_video_prompt,
            "negative_prompt": compiled["compiled_negative"],
            "prompt_12_layers": compiled["layers_12"],
            "control_granularity": "shot_and_multi_ref_condition_ref2va",
            "locks": {"character": True, "wardrobe": True, "style": True, "scene": True},
        })

    return {
        "version": "V12.1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "title": title,
        "llm_mode": llm_mode,
        "stage_decisions": stage_decisions,
        "strategy": strategy.to_dict(),
        "reference_template_id": reference_template_id,
        "roles_executed": [{"role_id": r[0], "role_zh": r[1], "skill_id": r[2]} for r in DIRECTOR_ROLES],
        "skill_chain": skill_chain,
        "theme_worldview": theme,
        "director_vision": vision,
        "film_state": film_state,
        "sound_design": sound_design,
        "voice_map": voice_map,
        "asset_library": {
            "characters": characters,
            "scenes": scenes,
        },
        "target_duration_s": target_duration_s,
        "shot_count": len(compiled_shots),
        "shots": compiled_shots,
    }
