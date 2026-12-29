# StoryVision V15.0 — 跨镜头连续性引擎报告

> 核心模块：`src/storyvision/v15/continuity_engine.py`

## 1. `SceneState` 与 `ShotState` 状态传递架构
- **`SceneState`**：维护整场戏的空场景母板、多机位参考板（`wide / front / reverse / side`）、光源色温、180° 轴线规则、道具空间位置与环境声场。
- **`ShotState`**：记录每个镜头的机位、景别、出场角色、服装、站位朝向、道具归属、情绪终点、视线方向与动作结束状态。

## 2. 拒绝正反打机械沿用尾帧
- `plan_next_shot_conditioning()` 严格区分：
  - **正反打 (`is_reverse_cut=True`) 或景别/机位切换**：强制设置 `rejected_naive_prev_tail_carry=True`、`use_first_frame=False`，改用对应机位的空场景板 + 当前角色定妆照 + 状态继承约束；
  - **同机位同景别连续动作接续**：才允许使用上一镜尾帧衔接。
- **L2 实测验证**（`artifacts/v15.0/production/L2_continuity_sequence/L2_continuity_15s_1080p.mp4`）：5 个连续镜头（行走跟拍 → 过肩反打苏晴 → 过肩正打阿哲递信 → 过肩反打苏晴接信 → 全景余韵金叶飘起）在 180° 轴线、人物脸型/服装、信封道具交接和黄昏海堤空间上实现高度连贯。
