"""StoryVision V14.0-E — 面向 Codex 主线集成的非侵入式适配器与契约接口。

严格遵守任务书第十节代码边界：
- 不直接修改 Codex 负责的共享核心模块（总导演架构、主 Prompt Engine、主模型路由、工作台运行时、全局质量门禁）；
- 通过独立适配器类提供清晰的输入/输出契约，供 Codex 在最终集成阶段一键接入。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from storyvision.environment.art_direction import design_scene_environment, list_supported_scene_types
from storyvision.environment.dof_policy import resolve_dof_policy
from storyvision.environment.models import SceneEnvironmentSpec
from storyvision.environment.prompt_compiler import (
    compile_character_in_scene_prompt,
    compile_empty_scene_prompt,
    compile_ref2va_environment_video_prompt,
)
from storyvision.environment.quality_gate import review_environment_image, review_environment_video


class EnvironmentDirectorAdapter:
    """适配器 1：供总体导演架构在前期资产规划阶段生成结构化场景环境圣经。"""

    CONTRACT_VERSION = "1.0.0"

    def list_scene_types(self) -> list[dict[str, str]]:
        return list_supported_scene_types()

    def plan_scene(self, scene_type: str, *, scene_id: str | None = None, brief: str = "", use_llm: bool = False) -> dict[str, Any]:
        spec = design_scene_environment(scene_type, scene_id=scene_id, custom_brief=brief, use_llm=use_llm)
        return spec.to_dict()


class EnvironmentPromptAdapter:
    """适配器 2：供主 Prompt Engine 在编译镜头提示词时注入景深策略与环境优先结构槽。"""

    CONTRACT_VERSION = "1.0.0"

    def resolve_dof(self, shot_size_or_type: str) -> dict[str, Any]:
        return resolve_dof_policy(shot_size_or_type).to_dict()

    def compile_for_shot(
        self,
        spec: SceneEnvironmentSpec,
        *,
        mode: str,
        framing_type: str = "medium",
        character_description_en: str = "",
        action_start_en: str = "",
        action_process_en: str = "",
        action_end_en: str = "",
        camera_motion_en: str = "steady calibrated cinema tripod",
        has_scene_ref: bool = True,
        has_character_ref: bool = True,
    ) -> dict[str, Any]:
        if mode == "empty_scene_image":
            return compile_empty_scene_prompt(spec).to_dict()
        if mode == "character_in_scene_image":
            return compile_character_in_scene_prompt(
                spec,
                character_description_en=character_description_en,
                character_action_en=action_process_en or action_start_en,
                framing_type=framing_type,
                has_scene_plate=has_scene_ref,
            ).to_dict()
        return compile_ref2va_environment_video_prompt(
            spec,
            character_description_en=character_description_en,
            action_start_en=action_start_en,
            action_process_en=action_process_en,
            action_end_en=action_end_en,
            framing_type=framing_type,
            camera_motion_en=camera_motion_en,
            has_scene_ref=has_scene_ref,
            has_character_ref=has_character_ref,
        ).to_dict()


class EnvironmentReferenceAdapter:
    """适配器 3：规范 Ref2VA 多参考图槽位顺序，彻底防止人物定妆照背景污染正式镜头。"""

    CONTRACT_VERSION = "1.0.0"

    def bind_ref2va_slots(
        self,
        *,
        empty_scene_plate: Path | None,
        character_portrait: Path | None,
        fallback_keyframe: Path | None = None,
    ) -> dict[str, Any]:
        """返回标准化的 ref_paths 与槽位说明：<Picture 1> 始终为环境空间锚点，<Picture 2> 仅提供人物身份。"""
        refs: list[str] = []
        slots: list[dict[str, str]] = []
        if empty_scene_plate and Path(empty_scene_plate).is_file():
            refs.append(str(Path(empty_scene_plate).resolve()))
            slots.append({"slot": "<Picture 1>", "role": "empty_scene_spatial_anchor", "path": refs[-1]})
        elif fallback_keyframe and Path(fallback_keyframe).is_file():
            refs.append(str(Path(fallback_keyframe).resolve()))
            slots.append({"slot": "<Picture 1>", "role": "grounded_scene_keyframe", "path": refs[-1]})

        if character_portrait and Path(character_portrait).is_file():
            refs.append(str(Path(character_portrait).resolve()))
            slots.append({
                "slot": f"<Picture {len(refs)}>",
                "role": "character_identity_only_ignore_bg",
                "path": refs[-1],
            })
        return {
            "ref_paths": refs,
            "slots": slots,
            "use_first_frame": bool(len(slots) == 1 and slots[0]["role"] == "grounded_scene_keyframe"),
        }


class EnvironmentQualityGateAdapter:
    """适配器 4：供全局质量门禁接入 7 维度环境审核与一票否决检测。"""

    CONTRACT_VERSION = "1.0.0"

    def evaluate_image(
        self,
        image_path: Path,
        *,
        framing_type: str = "medium",
        scene_type: str = "chinese_commercial_street",
        reference_scene_plate: Path | None = None,
        has_character: bool = True,
    ) -> dict[str, Any]:
        return review_environment_image(
            image_path,
            framing_type=framing_type,
            scene_type=scene_type,
            reference_scene_plate=reference_scene_plate,
            has_character=has_character,
        ).to_dict()

    def evaluate_video(
        self,
        video_path: Path,
        *,
        framing_type: str = "medium",
        scene_type: str = "chinese_commercial_street",
        reference_scene_plate: Path | None = None,
        has_character: bool = True,
    ) -> dict[str, Any]:
        return review_environment_video(
            video_path,
            framing_type=framing_type,
            scene_type=scene_type,
            reference_scene_plate=reference_scene_plate,
            has_character=has_character,
        ).to_dict()
