"""StoryVision V11.4 专业影视 Skill Registry（23 类内置专业影视 Skills）。

关键设计：
- 这不是给外部 IDE 用的静态 SKILL.md，而是 StoryVision 运行时自身的 Skill Registry。
- 导演大模型（默认走本地 LLM Relay 127.0.0.1:8899）在规划与编译阶段动态选择并调用对应 Skills，
  将专业影视知识编译成视频模型（Ref2VA / Tela / SDXL）真正支持的提示词与参考条件。
- 支持版本管理、结构化输入/输出校验、调用日志、安全审查（不泄露密钥、不外传用户素材）、
  显式失败降级以及 Skill 开启/关闭的 A/B 对比。
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class FilmSkillSpec:
    skill_id: str
    title_zh: str
    category: str
    version: str
    stages: tuple[str, ...]
    required_inputs: tuple[str, ...]
    output_fields: tuple[str, ...]
    system_instruction: str
    model_targets: tuple[str, ...] = ("ref2va", "tela", "sdxl")
    upstream_reference: str = "storyvision-builtin"
    security_reviewed: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "title_zh": self.title_zh,
            "category": self.category,
            "version": self.version,
            "stages": list(self.stages),
            "required_inputs": list(self.required_inputs),
            "output_fields": list(self.output_fields),
            "model_targets": list(self.model_targets),
            "upstream_reference": self.upstream_reference,
            "security_reviewed": self.security_reviewed,
        }


BUILTIN_23_SKILLS: tuple[FilmSkillSpec, ...] = (
    FilmSkillSpec(
        "novel_analysis", "小说文本分析", "narrative", "1.0.0",
        ("intake", "narrative"), ("text",), ("themes", "beats", "characters", "locations"),
        "拆解小说叙事弧线、核心冲突、出场人物、时空锚点与情绪转折，输出结构化故事要素。",
    ),
    FilmSkillSpec(
        "novel_adaptation", "小说影视化改编", "narrative", "1.0.0",
        ("narrative", "director"), ("text",), ("visual_scenes", "dialogue_cuts", "pacing"),
        "将文学内心描写转译为可拍摄的视觉动作、环境意象与镜头语言，避免纯旁白堆砌。",
    ),
    FilmSkillSpec(
        "screenwriting", "剧本编写", "narrative", "1.0.0",
        ("narrative",), ("premise",), ("scenes", "actions", "dialogues"),
        "编写标准场次剧本：场景头（内/外、日/夜）、可见动作、精炼对白与节奏停顿。",
    ),
    FilmSkillSpec(
        "directing", "导演系统", "direction", "1.0.0",
        ("director",), ("intent",), ("vision", "visual_rules", "shot_strategy", "mood"),
        "统筹全片视觉母题、镜头调度、人物表演基调与剪辑节奏，建立统一的导演规范。",
    ),
    FilmSkillSpec(
        "storyboard_design", "专业分镜", "storyboard", "1.0.0",
        ("storyboard",), ("director_plan",), ("shots", "shot_sizes", "camera_moves", "durations"),
        "按起承转合设计专业分镜表：景别、机位、轴线关系、运动轨迹、时长与前后衔接。",
    ),
    FilmSkillSpec(
        "reverse_storyboard", "视频反向分镜", "storyboard", "1.0.0",
        ("reference", "storyboard"), ("video_path",), ("cuts", "shot_table", "rhythm_profile"),
        "对参考视频执行 0.1 秒粒度切点检测、硬切/转场/运动区分及视觉语法反推。",
        upstream_reference="pher9527/video-storyboard-skill (MIT)",
    ),
    FilmSkillSpec(
        "image_prompting", "图片生成提示词", "prompting", "1.0.0",
        ("keyframe", "prompt"), ("shot_spec",), ("positive_prompt", "negative_prompt", "composition"),
        "为 SDXL/关键帧模型编译高信息密度静态画面提示词：主体细节、材质、光学景深与负向抑制。",
        model_targets=("sdxl",),
    ),
    FilmSkillSpec(
        "video_prompting", "视频生成提示词", "prompting", "1.0.0",
        ("video", "prompt"), ("shot_spec",), ("motion_prompt", "camera_prompt", "physics_constraints"),
        "为 MiniMax H3 Ref2VA / Tela 编译动态视频提示词：明确主体动作、镜头运镜、物理连续性与自然节律。",
        model_targets=("ref2va", "tela"),
        upstream_reference="apimodels/muse-video-prompts (CC-BY-4.0)",
    ),
    FilmSkillSpec(
        "temporal_prompting", "时序画面提示词", "prompting", "1.0.0",
        ("timeline", "prompt"), ("shot_spec",), ("intervals", "frame_anchors", "transitions"),
        "将单镜头拆分为起势/发展/收势时间区间与关键帧锚点，确保长镜头运动平滑无跳变。",
    ),
    FilmSkillSpec(
        "cinematography", "摄影与运镜", "visual", "1.0.0",
        ("director", "storyboard", "prompt"), ("shot_spec",), ("lens_mm", "camera_motion", "depth_of_field"),
        "定义等效焦段、光圈景深、推拉摇移跟升降轨迹及摄影机惯性，杜绝不物理的抽搐运镜。",
    ),
    FilmSkillSpec(
        "art_direction", "美术指导", "visual", "1.0.0",
        ("director", "asset"), ("world_spec",), ("production_design", "materials", "set_dressing"),
        "规范场景陈设、建筑年代感、表面磨损质感与前后景层次，消除廉价塑料 CG 观感。",
    ),
    FilmSkillSpec(
        "visual_style", "画风设计", "visual", "1.0.0",
        ("director", "prompt"), ("style_route",), ("style_tokens", "forbidden_tokens", "color_script"),
        "严格隔离写实真人电影、二维手绘动画、真人文艺片与自然风景纪录片画风，防止风格漂移。",
    ),
    FilmSkillSpec(
        "character_design", "人物设定", "character", "1.0.0",
        ("asset", "narrative"), ("character_brief",), ("identity_anchors", "age_build", "wardrobe"),
        "建立不可变的人物视觉锚点（五官特征、发型、体态、服装色彩材质），保证跨镜头身份稳定。",
    ),
    FilmSkillSpec(
        "character_modeling", "人物建模", "character", "1.0.0",
        ("asset", "keyframe"), ("character_brief",), ("anatomy_rules", "skin_hair_texture", "pose_notes"),
        "强化人物自然皮肤纹理、发丝细节与真实比例，避免过度磨皮与廉价动漫脸混入真人镜头。",
    ),
    FilmSkillSpec(
        "scene_modeling", "场景建模", "environment", "1.0.0",
        ("asset", "keyframe"), ("scene_brief",), ("spatial_layout", "depth_layers", "landmarks"),
        "构建前中后三层空间纵深与固定地标参照物，保证同场景多机位空间关系一致。",
    ),
    FilmSkillSpec(
        "prop_design", "道具设计", "asset", "1.0.0",
        ("asset",), ("prop_brief",), ("prop_material", "scale_ref", "usage_action"),
        "明确关键叙事道具的尺寸比例、材质反光与人物握持方式，避免运动中形变。",
    ),
    FilmSkillSpec(
        "character_costume_sheet", "人物定妆照", "character", "1.0.0",
        ("asset", "keyframe"), ("character_brief",), ("turnaround_prompt", "costume_details", "lighting"),
        "生成中性光、多角度、高保真服装纹理的人物定妆参考图提示词，供 Ref2VA/IP-Adapter 复用。",
    ),
    FilmSkillSpec(
        "landscape_photography", "自然风景摄影", "environment", "1.0.0",
        ("director", "prompt", "video"), ("landscape_brief",), ("atmosphere", "water_cloud_physics", "lens_optics"),
        "采用真实自然风光摄影规范：大气透视、太阳高度角、水体波浪与反射物理、云雾流动与微风植被。",
    ),
    FilmSkillSpec(
        "lighting_color", "灯光与色彩", "visual", "1.0.0",
        ("director", "prompt", "rendering"), ("mood",), ("key_light", "color_palette", "contrast_curve"),
        "设计主光/辅光/轮廓光方向、色温反差、暗部保留层次与 BT.709 影调规范。",
    ),
    FilmSkillSpec(
        "music_sfx", "配乐与音效", "audio", "1.0.0",
        ("audio", "editing"), ("mood",), ("bgm_style", "ambient_sfx", "tempo_bpm"),
        "匹配场景情绪与剪辑节奏设计配乐风格、自然环境音与动效声景。",
    ),
    FilmSkillSpec(
        "film_editing", "影视剪辑", "editing", "1.0.0",
        ("editing", "storyboard"), ("shots",), ("cut_rhythm", "transitions", "duration_budget"),
        "控制镜头时长分布、动作剪辑点、自然切镜与转场克制性，避免无效重复画面。",
    ),
    FilmSkillSpec(
        "cross_shot_continuity", "跨镜头连续性", "continuity", "1.0.0",
        ("storyboard", "prompt", "quality"), ("asset_registry",), ("continuity_locks", "reference_bindings"),
        "绑定 Visual Asset Registry 中的人物、场景、光照与地貌锚点，确保跨镜切换不漂移。",
    ),
    FilmSkillSpec(
        "visual_quality_audit", "视觉质量审查", "quality", "1.0.0",
        ("quality",), ("metrics",), ("defects", "prompt_patches", "pass_verdict"),
        "根据清晰度、时序闪烁、运动连续性与语义一致性指标定位画面缺陷，输出可执行的局部重生成补丁。",
    ),
)

_FORBIDDEN_SECURITY_PATTERNS = (
    "sk-", "api_key", "authorization: bearer", "password=", "secret_key", "aws_secret",
)


@dataclass
class SkillInvocationRecord:
    skill_id: str
    version: str
    stage: str
    mode: str  # llm | deterministic_fallback
    degraded: bool
    degradation_reason: str
    elapsed_ms: float
    input_keys: list[str]
    output: dict[str, Any]
    validation_ok: bool
    validation_errors: list[str] = field(default_factory=list)
    ts: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "version": self.version,
            "stage": self.stage,
            "mode": self.mode,
            "degraded": self.degraded,
            "degradation_reason": self.degradation_reason,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "input_keys": self.input_keys,
            "output": self.output,
            "validation_ok": self.validation_ok,
            "validation_errors": self.validation_errors,
            "ts": self.ts,
        }


class SkillRegistry:
    """StoryVision 运行时专业影视 Skill 注册中心与执行器。"""

    def __init__(self, log_path: str | Path | None = None, llm_url: str | None = None) -> None:
        self._skills: dict[str, FilmSkillSpec] = {s.skill_id: s for s in BUILTIN_23_SKILLS}
        default_dir = Path(os.environ.get("STORYVISION_WEB_DIR", "./artifacts/web"))
        self.log_path = Path(log_path) if log_path else (default_dir / "skill_invocations.jsonl")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.llm_url = (llm_url or os.environ.get("STORYVISION_LLM_URL") or "http://127.0.0.1:8899/v1/chat/completions").strip()
        self._lock = threading.Lock()
        self._recent: list[dict[str, Any]] = []

    def list_skills(self, *, category: str | None = None, stage: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for spec in self._skills.values():
            if category and spec.category != category:
                continue
            if stage and stage not in spec.stages:
                continue
            out.append(spec.to_dict())
        return out

    def get(self, skill_id: str) -> FilmSkillSpec | None:
        return self._skills.get(skill_id)

    def select_skills(
        self,
        *,
        stage: str,
        style: str = "realistic",
        has_reference_video: bool = False,
        is_landscape: bool = False,
        has_characters: bool = True,
    ) -> list[FilmSkillSpec]:
        """按当前制作阶段与题材动态选择适用 Skills。"""
        selected: list[FilmSkillSpec] = []
        for spec in self._skills.values():
            if stage not in spec.stages:
                continue
            if spec.skill_id == "reverse_storyboard" and not has_reference_video:
                continue
            if spec.skill_id == "landscape_photography" and not is_landscape and style != "landscape":
                continue
            if spec.skill_id in {"character_design", "character_modeling", "character_costume_sheet"} and not has_characters:
                continue
            selected.append(spec)
        return selected

    def security_audit_payload(self, payload: dict[str, Any]) -> tuple[bool, list[str]]:
        raw = json.dumps(payload, ensure_ascii=False).lower()
        violations = [p for p in _FORBIDDEN_SECURITY_PATTERNS if p in raw]
        return (len(violations) == 0), violations

    def _validate_output(self, spec: FilmSkillSpec, output: dict[str, Any]) -> tuple[bool, list[str]]:
        errors: list[str] = []
        if not isinstance(output, dict):
            return False, ["Skill 输出必须为 JSON 对象"]
        for k in spec.output_fields:
            if k not in output or output[k] in (None, "", []):
                errors.append(f"缺少必填输出字段: {k}")
        return len(errors) == 0, errors

    def _call_director_llm(self, spec: FilmSkillSpec, inputs: dict[str, Any], *, timeout_s: float = 30.0) -> dict[str, Any]:
        prompt = (
            f"你是 StoryVision 专业影视 Skill [{spec.title_zh} / {spec.skill_id} v{spec.version}]。\n"
            f"职责：{spec.system_instruction}\n"
            f"请严格返回纯 JSON 对象，必须包含以下键：{list(spec.output_fields)}。\n"
            f"输入数据：{json.dumps(inputs, ensure_ascii=False)[:2400]}"
        )
        body = json.dumps({
            "model": os.environ.get("STORYVISION_LLM_MODEL", "qwen4-35b-a3b"),
            "messages": [
                {"role": "system", "content": spec.system_instruction},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }).encode("utf-8")
        req = urllib.request.Request(
            self.llm_url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = str(data["choices"][0]["message"]["content"]).strip()
        if content.startswith("```"):
            content = content.strip("`")
            if content.lower().startswith("json"):
                content = content[4:].strip()
        return json.loads(content)

    def _deterministic_compile(self, spec: FilmSkillSpec, inputs: dict[str, Any]) -> dict[str, Any]:
        """当本地 LLM Relay 不可用或超时时的确定性结构化专业编译降级。"""
        subject = str(
            inputs.get("subject")
            or inputs.get("intent")
            or inputs.get("text")
            or inputs.get("premise")
            or inputs.get("shot_spec")
            or inputs.get("landscape_brief")
            or "cinematic scene"
        )[:300]
        style = str(inputs.get("style_route") or inputs.get("style") or "realistic_cinema")
        out: dict[str, Any] = {}
        for field_name in spec.output_fields:
            if field_name in ("positive_prompt", "motion_prompt"):
                out[field_name] = (
                    f"{subject}, natural physical motion, grounded lighting, authentic optical texture, "
                    f"coherent spatial depth, {style} visual discipline"
                )
            elif field_name in ("negative_prompt", "forbidden_tokens"):
                out[field_name] = (
                    "plastic skin, oversharpened halo, anime artifacts in live action, temporal flicker, "
                    "warped anatomy, static freeze frame, watermark"
                )
            elif field_name == "camera_prompt":
                out[field_name] = "steady cinematic tripod or slow calibrated dolly pan, 35mm-50mm prime lens optics"
            elif field_name == "physics_constraints":
                out[field_name] = ["consistent gravity & inertia", "continuous fluid/cloud flow", "stable background geometry"]
            elif field_name == "intervals":
                out[field_name] = [
                    {"t_start": 0.0, "t_end": 1.7, "beat": "establishing spatial anchor and initial motion"},
                    {"t_start": 1.7, "t_end": 3.5, "beat": "primary physical progression with steady camera"},
                    {"t_start": 3.5, "t_end": 5.2, "beat": "natural settling and continuity hold for cut"},
                ]
            elif field_name == "lens_mm":
                out[field_name] = "35mm anamorphic natural perspective"
            elif field_name == "atmosphere":
                out[field_name] = "layered aerial haze, realistic horizon scattering, true directional sunlight"
            elif field_name == "water_cloud_physics":
                out[field_name] = "coherent wave crests, wind-driven cloud drift, physically aligned surface specular reflection"
            elif field_name == "lens_optics":
                out[field_name] = "natural dynamic range, subtle organic film grain, zero artificial HDR halo"
            elif field_name == "continuity_locks":
                out[field_name] = ["lock character wardrobe & facial proportions", "preserve sun azimuth & color temperature"]
            elif field_name == "pass_verdict":
                out[field_name] = "needs_review"
            else:
                out[field_name] = f"[{spec.skill_id}:{field_name}] {subject[:120]}"
        return out

    def invoke(
        self,
        skill_id: str,
        inputs: dict[str, Any],
        *,
        stage: str = "director",
        use_llm: bool = True,
    ) -> SkillInvocationRecord:
        spec = self._skills.get(skill_id)
        if not spec:
            raise KeyError(f"未知 Skill: {skill_id}")

        safe, violations = self.security_audit_payload(inputs)
        if not safe:
            raise ValueError(f"Skill 输入未通过安全审查，检测到敏感模式: {violations}")

        t0 = time.monotonic()
        mode = "deterministic_fallback"
        degraded = False
        reason = ""
        output: dict[str, Any]
        if use_llm:
            try:
                output = self._call_director_llm(spec, inputs)
                mode = "llm"
            except Exception as exc:
                degraded = True
                reason = f"导演 LLM 不可用或返回异常，已显式降级至结构化编译: {str(exc)[:180]}"
                output = self._deterministic_compile(spec, inputs)
        else:
            output = self._deterministic_compile(spec, inputs)

        ok, val_errs = self._validate_output(spec, output)
        if not ok:
            # 补齐缺失字段并标记降级校验修正
            fallback = self._deterministic_compile(spec, inputs)
            for k in spec.output_fields:
                if k not in output or output[k] in (None, "", []):
                    output[k] = fallback[k]
            ok, val_errs = self._validate_output(spec, output)
            degraded = True
            reason = (reason + "; " if reason else "") + "LLM 输出缺字段已按 Schema 补全"

        rec = SkillInvocationRecord(
            skill_id=spec.skill_id,
            version=spec.version,
            stage=stage,
            mode=mode,
            degraded=degraded,
            degradation_reason=reason,
            elapsed_ms=(time.monotonic() - t0) * 1000.0,
            input_keys=sorted(inputs.keys()),
            output=output,
            validation_ok=ok,
            validation_errors=val_errs,
        )
        self._record(rec)
        return rec

    def _record(self, rec: SkillInvocationRecord) -> None:
        d = rec.to_dict()
        with self._lock:
            self._recent.append(d)
            if len(self._recent) > 200:
                self._recent = self._recent[-200:]
            try:
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(d, ensure_ascii=False) + "\n")
            except Exception:
                pass

    def recent_invocations(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._recent[-limit:])


_DEFAULT_REGISTRY: SkillRegistry | None = None
_REG_LOCK = threading.Lock()


def get_skill_registry() -> SkillRegistry:
    global _DEFAULT_REGISTRY
    with _REG_LOCK:
        if _DEFAULT_REGISTRY is None:
            _DEFAULT_REGISTRY = SkillRegistry()
        return _DEFAULT_REGISTRY
