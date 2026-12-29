# StoryVision V15.0 — 电影级声音工程与质量报告

> 核心模块：`src/storyvision/v15/sound_events.py` + `POST /api/v15/sound/events`

## 1. 声音事件时间轴升级
- 建立 `SoundEvent` 结构化事件时间轴，支持 `dialogue`（8 种情绪韵律语速/音高参数）、`foley`（材质拟音 + `near/mid/far` 空间距离衰减）、`ambience`（按场景匹配雨声/海浪/溪流/林风）与 `silence_beat`（叙事静默区间自动将配乐压低 -18 dB）。
- 每部成片分配独立 `music_seed` 与情绪调式（`lonely / tense / sad / warm / hope / nostalgia`），杜绝所有视频套用同一段背景音乐。
- 严格禁止未经授权的真人声线克隆；自然风景严禁启用口型同步。

## 2. 开源情绪语音模型候选与本机边界
- 调研 CosyVoice、IndexTTS、Fish Speech、F5-TTS、GPT-SoVITS：均需额外 2–4GB 显存或独立模型权重部署；在单卡 8GB RTX 4060 与视频模型分时运行条件下，本轮以情绪韵律参数化 `EdgeTTSBackend`（直连防代理限流）+ 独立声音事件混音落地，同时保留可替换 TTS Provider 接口。
- 明确声明：`ffmpeg volumedetect` 非静音检测（实测 `-17.6 ~ -35.5 dB`）仅证明音轨技术可听，最终情绪感染力与口型自然度仍需人工听审。
