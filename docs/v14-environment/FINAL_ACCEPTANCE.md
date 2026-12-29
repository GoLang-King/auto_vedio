# StoryVision V14.0-E — 环境真实感专项最终验收报告

## 1. 交付总览

- **项目负责人**：马曦晨
- **专项职责**：环境真实感与场景资产生成独立攻坚（与 Codex V14.0 并行隔离开发）
- **基础稳定 Git SHA**：`e893ea3066a9bac38527a36372ebd3596cc56022`（`origin/develop`）
- **独立开发分支**：`feature/v14-environment-realism`
- **隔离工作目录**：`/home/user/projects/pyproject/auto_vedio_environment`
- **隔离纪律核验**：
  - 正式项目目录 `/home/user/projects/pyproject/auto_vedio`：**0 修改、0 清理、0 冲突**；
  - 正式 8767 服务与 systemd 配置：**0 触碰、0 重启**；
  - GPU 协调：全部推理通过共享跨进程锁 `/home/user/.cache/storyvision/gpu-inference.lock` 与隔离 ComfyUI 8189 完成，实验结束后隔离 ComfyUI 已优雅关闭释放显存。

## 2. 核心验收指标达成情况

| 验收项 | 要求 | 实测结果 | 状态 |
|---|---|---|---|
| 根因审计与 12 条假设核验 | 源码 + 真实产物证据链 | 已完成并量化定位 `S03.png` `bg/fg=0.147` 糊团根因（`ROOT_CAUSE_REPORT.md`） | **VERIFIED** |
| 专业环境美术 Skill | 5 大维度结构化输出 | `skills/environment-art-direction/SKILL.md` + `art_direction.py`（6 类原创场景） | **VERIFIED** |
| 景深与反虚化治理 | 8 类镜头分级策略 | `dof_policy.py` 覆盖 8 类镜头，实测仅改景深即可使 `bg/fg` 从 `0.514` 升至 `0.903` | **VERIFIED** |
| 独立场景资产管线 | 空场景 → 审核 → 多视角 → 材质切片 → 视频 | `scene_pipeline.py` 完整跑通全部 6 类原创场景 | **VERIFIED** |
| A–I 控制变量真实实验 | 同种子图像 + 原生视频 + 局部放大对照 | 6 组图像 + 4 条原生 Ref2VA 视频 + 2 张局部放大拼图全部落盘，`V_E` 综合分 **`99.8`**、跨帧稳定性 **`0.9960`** | **VERIFIED** |
| 7 维度环境质量门禁 | 100 分加权 + 一票否决 + 样本校准 | 精准拦截 `S03.png`、虚化定妆照、`Group G` 与 `Video A` 基线，放行真实清晰环境 | **VERIFIED** |
| Codex 非侵入式集成契约 | 独立适配器 + 零共享模块冲突 | `adapters.py` (v1.0.0) + `CODEX_INTEGRATION_CONTRACT.md` | **VERIFIED** |
| 自动化单元测试 | 独立测试全绿 | `tests/environment/test_environment_realism.py` **5/5 PASSED** | **VERIFIED** |

## 3. 诚实披露的技术边界与后续建议

1. **ControlNet Canny Small 强度边界**：在 `0.55–0.58` 强度下对纯建筑场景重绘人物时，容易出现轻微建筑插画描边感并压制人物生成尺寸；实测证明 **Group E（SDXL 纯文生无人物空场景母板 + Ref2VA `<Picture 1>=空场景` + `<Picture 2>=人物定妆照`）** 是当前 8GB 硬件下的最优主路线。
2. **864×480 vs 1024×576 权衡**：`1024×576` 在远景文字与货架纹理上更清晰且 0 OOM，但单镜耗时由 `87–89s` 增至 `118.9s`，建议 Codex 集成时将 `864×480` 设为常规镜头默认、`1024×576` 用于关键环境建立镜头。
