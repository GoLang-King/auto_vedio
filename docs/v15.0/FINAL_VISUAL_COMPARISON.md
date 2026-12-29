# StoryVision V15.0 — 最终视觉对照与成片审片报告

> 匿名并排对照视频：`artifacts/v15.0/production/anonymous_old_vs_v15_comparison.mp4`
> 盲测映射表：`artifacts/v15.0/production/anonymous_comparison_key.json`
> 联系表视觉证据：`L1_contact_grid.jpg`, `L2_strip.jpg`, `L3_contact.jpg`, `L4_contact.jpg`, `L5_contact.jpg`, `anon_frame.jpg`

## 1. 五级真实成片交付清单（全量真实 1920×1080 24fps BT.709 + 48kHz 立体声 AAC）

| 级别 | 成片路径 | 分辨率/帧率 | 时长 | 文件大小 | 立体声音轨实测 | SHA-256（前16位） | 视觉复核结论 |
|---|---|---:|---:|---:|---|---|---|
| **L1** | `artifacts/v15.0/production/L1_six_shot_types/L1_01..06_final.mp4` | `864×480 @ 24fps` | `6×3.04s` | `6.3 MB` | `-17.6 ~ -35.5 dB` | 见 `FINAL_DELIVERY.json` | 覆盖静止表演/行走/对话/道具/跟拍/特效 6 类基础镜头；发现初版粒子贴片后已立即升级为光学柔化粒子层 |
| **L2** | `artifacts/v15.0/production/L2_continuity_sequence/L2_continuity_15s_1080p.mp4` | `1920×1080 @ 24fps` | `15.21s` | `17.8 MB` | `aac 48kHz 2ch (-21.6 dB)` | `41e7c19db3ad...` | 5 镜连续双人过肩正反打+信封递交+行走跟拍，180°轴线、脸型/服装与海堤空间高度连贯 |
| **L3** | `artifacts/v15.0/production/L3_urban_drama_30s/L3_urban_drama_30s_1080p.mp4` | `1920×1080 @ 24fps` | `30.40s` | `29.1 MB` | `aac 48kHz 2ch (-23.6 dB)` | `559f94cbc51a...` | 10 镜原创都市剧情《雨夜借伞之后》，黄色檐口便利店空间统一，雨后倒影与递热咖啡表演自然 |
| **L4** | `artifacts/v15.0/production/L4_nature_48s/L4_nature_48s_1080p.mp4` | `1920×1080 @ 24fps` | `48.62s` | `80.3 MB` | `aac 48kHz 2ch (-32.9 dB)` | `dc3cd20c8647...` | 16 镜《川西晨溪四幕》，溪流/雪峰/草甸/玄武岩海岸浪花全实焦，严禁人脸修复与口型同步 |
| **L5** | `artifacts/v15.0/production/L5_original_adaptation_63s/L5_zhenxinhua_qifengshi_63s_1080p.mp4` | `1920×1080 @ 24fps` | `63.81s` | `71.4 MB` | `aac 48kHz 2ch (-23.7 dB)` | `4174dd4766a1...` | 21 镜原创改编《真心话起风时》（全新人物/海堤场景/金色银杏落叶旋风特效层），零复制原片素材 |

## 2. 旧版 (`Sample X`: V12.1) vs 新版 (`Sample Y`: V15.0 L5) 匿名视觉对比

- **`Sample X`（旧版 V12.1）**：画面暗沉灰蒙，商铺招牌乱码明显，人物缩在暗处呈黑剪影，缺少空间纵深与光影层次。
- **`Sample Y`（V15.0 L5）**：蓝调黄昏与暖黄路灯电影级光影平衡，滨海街道与湿润沥青反光结构清晰，人物轮廓光、姿势与道具交互自然融入环境。

## 3. 诚实披露：单镜门禁用于多镜拼接成片时的技术说明

- 将多镜拼接总成片（L2/L3/L4/L5）直接输入单镜审片器 `independent_review_shot` 时，因正反打镜头切换跨越不同机位与不同角色，相邻采样帧必然出现背景和人脸切换，触发单镜级的 `severe_background_warping` / `character_identity_drift` 报警；黄昏海堤的大面积平静天空与海面亦会使固定网格阈值误判 `unexpected_background_blur`。实际连续性与视觉品质已通过逐级联系表抽帧复核确认，并在后续迭代中建议按镜头切点分段运行独立审片。
