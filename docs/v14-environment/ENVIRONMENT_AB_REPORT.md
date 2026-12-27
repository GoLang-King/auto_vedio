# StoryVision V14.0-E — 环境质量专项 A–I 控制变量实验报告

> 实验脚本：`scripts/run_v14e_environment_ab.py`
> 完整机器可读指标：`artifacts/v14-environment/v14e_experiment_results.json`
> 图像局部放大对照：`artifacts/v14-environment/ab_image_crops_comparison.jpg`
> 视频局部放大对照：`artifacts/v14-environment/ab_video_crops_comparison.jpg`
> 固定随机种子：`seed=140888`（同硬件 RTX 4060 8GB，跨进程共享 GPU 锁 `gpu-inference.lock`）

## 1. 代表性场景（雨后城市街道）图像 A–G 控制变量实测结果

| 实验组 | 控制变量 | 图像模型与分辨率 | 环境综合分 | `bg/fg` 清晰度比 | 糊团占比 (`flat`) | 门禁结果 | 视觉复核（重点看人物之外的环境） |
|---|---|---|---:|---:|---:|---|---|
| **Group A** | 当前生产流程基线（旧提示词+无景深约束） | SDXL 1.0 (1280×704) | `94.7` | `0.514` | `17%` | 人工复核不通过 | **严重背景虚化**：人物清晰，左右两侧商铺、街道、灯光全部糊成红黄绿色块 |
| **Group B** | 仅优化环境提示词 (`environment-art-direction`) | SDXL 1.0 (1280×704) | `96.0` | `0.583` | **`0%`** | PASS | 背景立即出现真实便利店货架、绿色雨棚、架空电线、湿润沥青倒影与停放轿车 |
| **Group C** | 仅改变景深策略 (`DofPolicy medium f/5.6`) | SDXL 1.0 (1280×704) | `96.0` | **`0.903`** (+75.7%) | **`0%`** | PASS | 人物与街道中景同步清晰，左右玻璃橱窗货架、行人与地面湿润倒影可辨，无散景糊团 |
| **Group D** | 独立无人物空场景母板 + 多视角资产 | SDXL 1.0 (1280×704) | `96.0` | **`1.265`** (+146%) | **`0%`** | PASS | 建筑立面、雨棚、电线、货架与积水倒影纤毫毕现，可直接作为跨镜头空间母板 |
| **Group F** | ControlNet Canny Small (strength=0.58) 锁定建筑几何 | SDXL 1.0 + Canny (1280×704) | `96.3` | **`1.201`** | `8%` | PASS | 建筑结构与 Group D 刚性一致；但在 0.55+ 强度下部分纯建筑场景有轻微描边感且压制中景人物尺寸 |
| **Group G** | 更换图像模型对照（SD1.5 DreamShaper 8） | DreamShaper 8 (896×512) | `86.1` | `0.229` | `17%` | **REJECT** (`unexpected_background_blur`) | 蓝调氛围尚可，但细节分辨率与建筑结构精细度显著弱于 SDXL 1.0，且人物被遗漏 |

## 2. 原生视频 Ref2VA 控制变量实测结果（Group A / E / I / H）

| 视频组 | 输入参考与分辨率配置 | 推理耗时 | 环境综合分 | `bg/fg` 比值 | 跨帧背景稳定性 (`temp_cont`) | 门禁结果 | 视觉复核结论 |
|---|---|---:|---:|---:|---:|---|---|
| **Video A (基线)** | 单图基线 `group_A_baseline.png` (864×480, 6 steps) | `89.3s` | `89.6` | `0.731` | `0.9647` | **REJECT** (`unexpected_background_blur`) | 整个视频背景保持大面积模糊色块，人物与背景严重割裂 |
| **Video E (双参考防污染)** | `<Picture 1>=空场景母板` + `<Picture 2>=重虚化定妆照` (`use_first_frame=False`, 864×480) | `89.4s` | **`99.8`** | **`1.167`** | **`0.9960`** | **PASS** | **突破性验证**：定妆照的棚拍模糊背景被完全隔离，穿卡其风衣人物自然融入清晰雨后便利店场景，脚下倒影真实，背景零扭曲 |
| **Video I (综合最优 864×480)** | Canny 空间锁定帧 + 环境刚性锁定词 (864×480, 6 steps) | `87.3s` | `97.7` | `1.170` | `0.9939` | **PASS** | 人物持伞自然站立于湿润人行道，地面接触阴影与倒影真实，背景建筑与货架跨帧纹丝不动 |
| **Video H (原生高分对照)** | 同 Group I，原生分辨率提升至 **1024×576** (6 steps) | `118.9s` | `97.3` | `1.141` | `0.9950` | **PASS** | RTX 4060 8GB 0 OOM 通过；相比 864×480 多耗 36% 时间，远景货架/红绿灯纹理更清晰 |

## 3. 六类原创现实场景资产生成验证汇总

全部 6 类场景均已在 `artifacts/v14-environment/six_scenes/` 生成完整资产包（`scene_spec.json` + 1280×704 无人物空场景母板 + 3 张局部材质放大切片 + 人物融入图）：
1. `chinese_commercial_street`（普通中国城市商业街）
2. `old_residential_compound`（老旧居民小区）
3. `ordinary_home_interior`（普通家庭室内）
4. `night_public_road`（夜晚公共道路）
5. `after_rain_city_street`（雨后城市街道，含 4 视角母板 + 4 条原生 Ref2VA 对照视频）
6. `natural_landscape`（自然风景，纯自然地貌与溪流岩石实焦无虚化）

## 4. 关键工程结论（供 Codex 生产默认配置）

- **最推荐默认生产路线**：`environment-art-direction` 结构化场景规划 → SDXL 1.0 生成无人物空场景母板（1280×704，`DofPolicy` 深景深）→ **Ref2VA 双参考防污染模式（`<Picture 1>=空场景母板` + `<Picture 2>=人物定妆照`，`use_first_frame=False`）**；该路线综合分最高（`99.8`），既避免 Canny Small 0.55+ 带来的轻微建筑描边感，又彻底阻断定妆照虚化背景污染，且不增加推理耗时（`89.4s`）。
- **高质量档位可选**：在关键大场面/环境建立镜头中，可将 Ref2VA 原生分辨率提升至 `1024×576`（8GB 显存 0 OOM，单镜 `118.9s`）。
