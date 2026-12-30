---
name: xiaren-comedy-production
description: StoryVision V16 虾仁沙雕二维剧情喜剧生产规范（统一时钟 9 类普通话口形强制对齐、1:2.4 分层换装木偶、预备-爆发-停住-回弹四阶段动作、动态道具与系列化继承）。
---

# Xiaren 2D Comedy Production Skill (`xiaren-comedy-production` · V16.0)

## 1. 角色分层资产与表演物理（Section 03）
- **脸型与头身比**：废除呆板正圆头，采用 `1:2.4` 沙雕剧头身比与上额窄、双颊饱满的花生馒头脸型；分层管理发饰/黑耳、眉眼瞳孔、漫符（汗滴/青筋）、可换装躯干（`blue_hoodie`、`convenience_clerk_apron`、`raincoat_yellow`、`office_shirt_tie`、`yellow_jacket`、`boss_dark_suit`）与双骨关节手臂。
- **四阶段动作节奏**：每镜肢体遵循 `预备 (0..14%) → 爆发 (14..34%) → 停住 (34..80%) → 回弹 (80..100%)`，消除全程正弦机械晃动与无条件背景高斯模糊。
- **动态道具受控渲染**：`prop_insert` 完全服从分镜 `prop_states`（`paper_pickup_slip` 热敏锯齿纸质取餐单、`phone_payment` 动态应付/余额数字等），严禁写死金额或强塞手机支付界面。

## 2. 统一时钟与 9 类普通话口形（Section 02）
- 单镜预览、局部重做与全片合成统一调用 `src/storyvision/v16/xiaren_2d_v16.py:render_xiaren_shot_frames_to_mp4`；严禁使用镜头进度正弦波假口型。
- 先由 `Qwen3-TTS-0.6B` (Apache-2.0 可商用) 生成逐句干声 WAV，再经 `FunASR fa-zh` + `pypinyin` 对齐到 48kHz 采样点与 `24/1` 帧，区分 `rest`、`bilabial_closed` (`b/p/m`)、`labiodental_f` (`f`)、`alveolar_narrow`、`open_a`、`spread_i`、`round_u`、`pucker_v` (`ü`)、`mid_e`，响度仅调制开口幅度；非说话角色严格闭嘴。

## 3. 系列模板与续集复用（Section 04）
- 关联系列 ID：`xiaren_2d_series`（由 `V16StudioApplication` 版本化存储，支持「本集采用」「今后沿用」「拒绝并说明原因」偏好反馈与回滚）。
