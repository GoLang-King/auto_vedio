# StoryVision V14.0-E — Codex 主线集成契约与交付说明

## 1. 隔离开发与基线信息

- **独立开发分支**：`feature/v14-environment-realism`
- **基础稳定 Git SHA**：`e893ea3066a9bac38527a36372ebd3596cc56022`（`origin/develop`）
- **隔离工作目录**：`/home/user/projects/pyproject/auto_vedio_environment`
- **代码边界遵守情况**：**0 修改**正式项目中的共享核心模块（总导演架构、主 Prompt Engine、主模型路由、工作台运行时、全局 GPU 调度、全局质量门禁、正式部署配置）。所有新增能力均封装于独立命名空间与非侵入式适配器中。

## 2. 新增文件与接口清单

| 路径 | 职责 | 面向 Codex 的核心接口 |
|---|---|---|
| `skills/environment-art-direction/SKILL.md` | 专业环境美术指导 Skill 规范 | 可被 Skill Registry 直接发现注册 |
| `src/storyvision/environment/models.py` | 强类型环境数据结构 | `SceneEnvironmentSpec`, `SceneAssetBundle`, `EnvironmentReviewReport` |
| `src/storyvision/environment/art_direction.py` | 6 类现实场景结构化美术规划引擎 | `design_scene_environment()`, `list_supported_scene_types()` |
| `src/storyvision/environment/dof_policy.py` | 8 类镜头光学景深与反虚化治理 | `resolve_dof_policy()`, `DOF_POLICIES` |
| `src/storyvision/environment/prompt_compiler.py` | 环境优先提示词与多参考背景隔离编译 | `compile_empty_scene_prompt()`, `compile_character_in_scene_prompt()`, `compile_ref2va_environment_video_prompt()` |
| `src/storyvision/environment/scene_pipeline.py` | 空场景母板 → 多视角 → 材质切片 → Ref2VA 管线 | `build_scene_asset_bundle()`, `extract_material_crops()`, `render_environment_video_via_ref2va()` |
| `src/storyvision/environment/quality_gate.py` | 7 维度 100 分 + 一票否决环境审核 | `review_environment_image()`, `review_environment_video()` |
| `src/storyvision/environment/adapters.py` | 零冲突主线集成适配器（契约 v1.0.0） | `EnvironmentDirectorAdapter`, `EnvironmentPromptAdapter`, `EnvironmentReferenceAdapter`, `EnvironmentQualityGateAdapter` |
| `tests/environment/test_environment_realism.py` | 独立单元测试集 | `pytest -q tests/environment/test_environment_realism.py` |

## 3. 依赖清单

- **零新增第三方 Python 依赖**（完全复用正式 `.venv` 中既有的 `opencv-python`、`numpy`、`pytest`、`urllib` 与本地只读共享的 ComfyUI SDXL 1.0 + `controlnet-canny-sdxl-1.0-small` + Tela 0.5.21 Ref2VA）。
- **GPU 锁协议**：直接复用 `/home/user/.cache/storyvision/gpu-inference.lock`（`storyvision.visual_quality.gpu_lock.acquire_gpu_lock`），与 Codex 进程完全兼容。

## 4. 建议 Codex 最终集成顺序（零冲突）

1. **合并分支代码**：`git merge --no-ff origin/feature/v14-environment-realism`（因全部为新增独立文件，预期 **0 合并冲突**）。
2. **接入总导演前期规划**：在场景资产阶段调用 `EnvironmentDirectorAdapter().plan_scene(scene_type, brief=...)` 生成结构化 `SceneEnvironmentSpec`，并用 `build_scene_asset_bundle()` 先产出无人物空场景母板。
3. **接入主 Prompt Engine**：调用 `EnvironmentPromptAdapter().resolve_dof(shot_size)` 与 `compile_for_shot(...)`，确保中/全景环境提示词占比 `>= 65%` 且注入光圈与反虚化负向词。
4. **接入 Ref2VA 参考图路由**：调用 `EnvironmentReferenceAdapter().bind_ref2va_slots(empty_scene_plate=..., character_portrait=...)`，强制 `<Picture 1>` 为环境空间锚点、`<Picture 2>` 仅作人物身份参考并禁止把虚化定妆照设为 `first_frame`。
5. **接入全局质量门禁**：在图像和视频审片节点调用 `EnvironmentQualityGateAdapter().evaluate_image(...)` / `evaluate_video(...)`，命中 `unexpected_background_blur` 或 `severe_background_warping` 时自动消费 `rework_suggestions` 返工。

## 5. 验证命令与安全回滚方式

- **独立测试命令**：
  ```bash
  PYTHONPATH=src .venv/bin/pytest -q tests/environment/test_environment_realism.py
  ```
- **安全回滚方式**：因全部变更完全收敛于独立新增目录（`src/storyvision/environment/`、`skills/environment-art-direction/`、`tests/environment/`、`docs/v14-environment/`、`scripts/run_v14e_environment_ab.py`），如需回滚仅需 `git revert -m 1 <merge_sha>` 或移除上述 5 个路径，绝不影响任何既有功能。
