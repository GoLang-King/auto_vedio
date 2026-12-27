# StoryVision V14.0-E — 独立环境质量验收系统报告 (`quality_gate.py`)

## 1. 七维度 100 分加权评分体系

| 评价维度 | 权重 | 核心测量方法（拒绝单纯锐度/纹理熵） |
|---|---:|---|
| 空间结构合理性 (`spatial_structure`) | 20 | `medianBlur(3)` 抗噪高频背景/主体比 (`bg_to_fg_ratio`) + Canny/Hough 建筑透视与正交直线结构统计 |
| 材质真实感 (`material_realism`) | 15 | 有效中频结构梯度减去高频噪声残差惩罚 (`noise_to_signal`)，防止满屏雪花噪点骗高分 |
| 环境细节有效性 (`detail_validity`) | 15 | 4×4 外圈 12 格平滑色块/糊团占比 (`flat_bg_ratio`，自动排除顶部亮天空) |
| 光影物理合理性 (`lighting_physics`) | 15 | 5%–95% 亮度动态范围 + 过曝死白/欠曝死黑像素惩罚 |
| 人物与环境融合 (`subject_environment_integration`) | 15 | 中心主体与背景外圈 LAB 色度/亮度协调度 + 下方 25% 地面接触阴影对比度 (`ground_shadow_contrast`) |
| 跨帧环境稳定性 (`temporal_env_stability`) | 10 | 视频外圈背景相邻帧结构连续性 + Farneback 背景光流矢量标准差（检测背景扭曲/融化） |
| 跨镜头场景连续性 (`cross_shot_continuity`) | 10 | 外圈背景区域与空场景母板的梯度余弦 + ORB 局部关键点匹配 |

## 2. 一票否决机制与真实样本校准记录

一票否决项（任一触发即 `passed=False`，同时返回 `defect_regions` 坐标网格与可执行 `rework_suggestions`）：
1. `unexpected_background_blur`：非允许浅景深镜头出现大面积背景虚化或糊团色块。
2. `architectural_structure_collapse`：非自然风景场景建筑/透视直线结构严重缺失。
3. `severe_background_warping`：视频背景跨帧发生严重扭曲或漂移。
4. `lighting_conflict`：人物与背景 LAB 色温及亮度严重冲突。
5. `missing_contact_shadow`：全景/建立镜头底部地面接触阴影严重缺失（人物悬浮风险）。
6. `cross_shot_scene_break`：同场景跨镜头相对空场景母板发生不可解释的结构剧变。

### 真实样本校准验证结果

| 校准样本 | 设定景别 | `bg/fg` 比值 | 糊团格子占比 | 综合分 | 触发一票否决 | 门禁结果 |
|---|---|---:|---:|---:|---|---|
| V12.1 `S03.png`（已知重虚化色块反例） | `medium` | `0.147` | `67%` | `69.9` | `unexpected_background_blur` | **REJECT (`False`)** |
| `char_zhouping_portrait.png`（定妆照误作中景） | `medium` | `0.088` | `67%` | `65.5` | `unexpected_background_blur` | **REJECT (`False`)** |
| V12.1 `S01.png`（实焦全景） | `full_body` | `1.266` | `0%` | `95.6` | 无 | **PASS (`True`)** |

> 声明：自动化环境质量门禁必须与局部背景放大切片的人工视觉复核结合使用，不单独替代人工最终审片。
