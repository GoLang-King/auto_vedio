# StoryVision V14.0-E — 独立场景资产生产管线设计报告

## 1. 端到端独立生产链路

```text
场景规划 (environment-art-direction Skill -> scene_spec.json)
  ↓
无人物空场景全景图 (plate_empty_wide.png, 1280×704, SDXL 1.0 + sdxl_vae_fp16_fix, Deep DOF f/9)
  ↓
场景质量门禁初审 (review_environment_image: 7 维度评分 + 反虚化/建筑几何一票否决)
  ↓
多视角场景资产 (front_medium / reverse_angle / side_lateral, 基于母板锚定材质与光色) + 局部材质放大切片
  ↓
人物融入与空间锁定 (ControlNet Canny SDXL 锁定建筑轮廓 + 环境优先提示词 + 接触阴影约束)
  ↓
原生视频生成 (Tela MiniMax H3 Ref2VA INT4: <Picture 1>=空场景/Canny锁定帧, <Picture 2>=人物定妆照并声明忽略其背景)
  ↓
视频环境连续性与稳定性终审 (review_environment_video: 跨帧背景光流扭曲度 + 跨镜头外圈结构连续性)
```

## 2. 本机 8GB 显存技术适用性评估（实测与架构核验）

| 候选技术 | 本机 8GB 硬件适用性 | 是否接入 | 实测结论与选型理由 |
|---|---|---|---|
| **无人物空场景母板 + 多视角资产** | **极高** | **已接入** | 彻底消除“人像先验吞噬背景”的根因，单张 1280×704 仅需 ~18s，显存安全。 |
| **ControlNet Canny (SDXL Small, 611MB)** | **极高** | **已接入** | 已验证本机权重就绪，能将空场景建筑垂直线、门窗框与道路几何刚性传递给人物融入关键帧。 |
| **Ref2VA 多参考图隔离 (`<Picture 1>` 场景 + `<Picture 2>` 人物)** | **高** | **已接入** | 显式将空场景放 `<Picture 1>`、人物定妆照放 `<Picture 2>` 并禁止把定妆照设为 `first_frame`，有效阻断定妆照模糊背景污染。 |
| **局部材质放大切片审核** | **极高（纯 CPU）** | **已接入** | 零显存开销，自动切出地面、建筑立面、生活区三张局部图供质量门禁与人工复核。 |
| **Depth ControlNet / 分割图控制** | 中（需额外下载 2.5GB 权重） | 暂不强制 | 现有 Canny SDXL Small 已覆盖硬边建筑与道路几何锁定；可作为后续扩展项留给集成接口。 |
| **Blender 2.5D 预演 / PBR 管线** | 低（重型外部依赖） | 不接入 | 对本机 8GB 快速生产链路维护成本过高，当前 SDXL 空场景 + Canny 结构锁定已能满足真实影视空间一致性。 |

## 3. 资产包标准输出 (`SceneAssetBundle`)

每个场景在独立输出目录产出完整可追溯资产包：
- `scene_spec.json`（完整空间/材质/生活化/物理光影规范）
- `scene_asset_bundle.json`（资产索引与各视角质量评分）
- `plate_empty_wide.png`（1280×704 无人物全景母板）
- `plate_front_medium.png` / `plate_reverse_angle.png` / `plate_side_lateral.png`（多视角空场景）
- `material_crops/crop_{ground_material,architecture_facade,lived_in_midground}.png`（局部材质切片）
- `plate_with_character_canny.png`（ControlNet Canny 空间锁定的人物融入关键帧）
