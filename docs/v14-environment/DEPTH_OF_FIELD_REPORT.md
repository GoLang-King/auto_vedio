# StoryVision V14.0-E — 摄影景深与背景虚化专项治理报告

## 1. 治理核心原则

1. **区分两种本质不同的“模糊”**：
   - **合理的光学浅景深**：仅出现在明确叙事需要的人物近景/情绪特写中，且焦外仍保持与真实场景一致的空间透视、建筑轮廓与色温层次。
   - **生成缺陷型模糊（必须否决）**：在全景、中景、双人对话等镜头中，因模型默认人像先验导致背景退化为无形态色块糊团（如基线 `S03.png`，背景/主体高频清晰度比仅 `0.147`，67% 背景区域为糊团）。
2. **禁止一刀切**：不强制所有镜头全景深，也不靠后期全局锐化伪造细节。

## 2. 八类镜头摄影景深策略表（`src/storyvision/environment/dof_policy.py`）

| 镜头类型 (`framing_type`) | 中文名称 | 光圈 (`f-stop`) | 推荐焦段 | 是否允许浅景深 | 背景/主体清晰度下限 | 糊团区域占比上限 |
|---|---|---:|---:|---:|---:|---:|
| `establishing` | 环境建立镜头 | `f/8 - f/11` | `24–35mm` | 否 | `0.55` | `22%` |
| `full_body` | 人物全景 | `f/5.6 - f/8` | `28–35mm` | 否 | `0.48` | `25%` |
| `medium` | 人物中景 | `f/5.6` | `35–50mm` | 否 | `0.40` | `28%` |
| `two_shot_dialogue` | 双人对话 | `f/5.6 - f/6.3` | `35–50mm` | 否 | `0.42` | `28%` |
| `medium_closeup` | 人物近景 | `f/3.5 - f/4` | `50–65mm` | 适度允许 | `0.25` | `38%` |
| `emotional_closeup` | 情绪特写 | `f/2.8` | `75–85mm` | 允许（叙事需要） | `0.14` | `55%` |
| `environmental_narrative` | 环境叙事镜头 | `f/8` | `28–40mm` | 否 | `0.52` | `22%` |
| `natural_landscape` | 自然风景 | `f/8 - f/11` | `24–50mm` | 否（依靠空气透视） | `0.55` | `20%` |

## 3. 提示词正负向双轨执行机制

- **正向光学注入**：自动在环境提示词中注入精确焦段与光圈（例如 `40mm cinema lens at f/5.6, balanced cinema depth of field where the subject is crisp and the background room or street retains clear architectural geometry`）。
- **负向反虚化注入**：针对禁止浅景深的镜头，强制在负向提示词注入 `shallow depth of field, heavy bokeh, creamy portrait bokeh, out-of-focus color blobs, blurred street background`，直接压制 SDXL 的商业人像虚化先验。
- **门禁联动**：`review_environment_image` 与 `review_environment_video` 直接读取该镜头的 `DofPolicy` 阈值，对超出允许虚化范围的镜头触发 `unexpected_background_blur` 一票否决并返回精准光圈返工建议。
