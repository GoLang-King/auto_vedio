---
name: photorealistic-cgi-comedy-production
description: StoryVision V16 灭霸小浣熊写实 CGI 反差短剧唯一生产规范（动态当集场景与便装、2.15m:0.75m 空间首帧锚定、Tela Ref2VA 原生干声驱动与长吻保毛发口形校准）。
---

# Photorealistic CGI Comedy Production Skill (`photorealistic-cgi-comedy-production` · V16.0)

> 说明：本文件已统一合并原 `photorealistic-cgi-comedy-director` 配置，消除双目录配置分叉（禁止金色盔甲、禁止固定单一公寓/红围裙、禁止 Edge-TTS 调速冒充情绪语音）。

## 1. 角色材质、比例与当集动态场景（Section 03）
- **紫霸 (`C_THANOS`)**：`2.15m` 哑光真实人类皮肤毛孔与下巴竖纹，服装由当集决定（`navy_convenience_vest` 便利店马甲、`grey_hoodie_casual` 连帽衫、`rain_poncho_street` 雨衣、`grey_tshirt_red_apron` 等），严禁反光塑料黄金甲。
- **小浣熊 (`C_RACCOON`)**：`0.75m` 电影级分层灰褐毛发、湿鼻头与手爪接触阴影，站立于收银台/洗衣机台面/木椅支点与紫霸构成合理视线。
- **动态场景**：由当集剧情或提取环境板 (`environment_plate`) 决定（`convenience_store_rain` 雨夜便利店、`laundromat_midnight` 深夜自助洗衣房、`rooftop_night_stall` 天台夜宵、`apartment_dining` 等），保持统一主光方向与 180 度正反打轴线。

## 2. 统一时钟、原生音频条件与长吻保毛发校准（Section 02）
- 先生成并锁定 `Qwen3-TTS-0.6B` (Apache-2.0) 逐句干声 WAV（`Uncle_Fu` / `Ryan` 候选音色 + `Eric` / `Dylan` 候选音色），再切出镜头精确采样区间 WAV 作为 `Tela 0.5.21 Ref2VA` 的 `audio_ref` (`payload["audio"] = "forced"` / `encode_audio_ref_aligned`)。
- 对浣熊长吻禁用未经校准的人脸关键点换脸器（防止误检与毛发涂抹）；使用由 `DialogueTake.visemes` 门控的高频保毛流下颌关节调制，并执行拉普拉斯锐度比（`<0.88` 自动回滚原生帧）防退化保护；非说话人、旁白与空镜严格不驱动。
