# 音频系统（Audio Director）

## 1. 要解决的问题

旧实现里 `Shot.audio` 字段由导演产出却无人消费，成片只有"棕噪声底噪"，
既不是配乐，也没有拟音与真实环境音。本轮把音频拆成四轨，逐条消费分镜字段。

## 2. 四轨结构

| 轨 | 内容 | 来源 | 电平策略 |
|---|---|---|---|
| Dialogue / Narration | 旁白 + 角色台词 | edge-tts（角色 voice 映射） | 基准轨，不做压缩 |
| Ambience | 环境音 | **优先 H3 原生音频**（每段 clip 的 32kHz 音轨），缺失则程序合成 | RMS −38 dB |
| SFX | 动作拟音 | `Shot.audio` 关键词 → 程序合成 | 峰值 −9 dB |
| BGM | 配乐 | 用户素材（`music_dir` 按情绪名匹配）→ 否则程序合成 | RMS −30 dB |

侧链：人声包络（20ms 窗 RMS → 1ms 网格上 attack 30ms / release 300ms）
压低其余三轨，深度 −9 dB。人声出现时伴奏最多让出 9 dB。

## 3. 情绪 → 配乐

`core/audio/synth.py` 里的 `MOODS` 表定义 11 种情绪（tense / fear / mystery /
sad / lonely / warm / nostalgia / hope / action / conflict / neutral），每种给出：

- `root`：调式根音（MIDI）
- `chords`：4 小节和弦进行（小调 / 大调 / sus）
- `tempo`：BPM
- `pad/arp/bass/pulse` 配器增益
- `brightness`：谐波占比

中文情绪词走别名表（紧张→tense、温情→warm、恐惧→fear、悲伤→sad…），
未知词落 neutral，**不会因为情绪词不认识就丢掉配乐**。

相邻同情绪镜头自动合并成一段（`< 0.35s` 间隙），情绪切换处各段首尾
1.2–1.4s 淡入淡出，实现"情绪曲线换乐"而不是整片一首。

## 4. 分镜字段怎么被消费

`Shot.audio` 是导演写的中文短语（如"雨声，脚步声，远处的雷"），
`classify_sfx()` 用关键词表命中配方：rain / thunder / wind / footsteps /
door / heartbeat / bell / crackle / water / engine / glass / breath / paper / whoosh。

- 连续型配方（rain/wind/water/room）→ 进 Ambience 轨
- 事件型配方（thunder/footsteps/door/heartbeat/bell/glass…）→ 进 SFX 轨
- 没有命中但有文本 → 兜底 whoosh，保证"有动作就有声"

## 5. 混音实现

不用 ffmpeg 滤镜图拼侧链（难调、难复现），而是：

1. 各轨在 numpy 里按采样级铺到全局时间轴（48kHz 立体声）；
2. 每轨按目标 RMS/峰值归一（`_to_rms` / `_to_peak`）；
3. 用 voice 的包络算 ducking 增益曲线；
4. 相加后整体限幅到 −1.5 dBFS；
5. 写 `final_mix.wav`（pcm_s16le），交给 `mux_final` 做 `loudnorm -16 LUFS`。

选择 numpy 的理由：30s 片长 ≈ 1.44M 采样，纯 numpy 混音 0.4s 完成，
而 ffmpeg 侧链滤镜要多次重编码且难以给出分轨电平；报告里的每个数字
都直接来自参与混音的数组。

## 6. 报告

`logs/mix_report.json` / `mix_report.md` 每次产出，包含：

- 分轨 RMS / 峰值（voice、music、sfx、ambience、mix）
- `voice_to_bed_active_db`：**只在人声活跃段**比较的人声/伴奏比（验收阈值 ≥6dB）
- `ducking`：深度、最低增益、平均增益
- `clipping_samples`：削波采样点（必须为 0）
- 每段配乐的情绪、调式、来源、是否合成
- 每条拟音的镜头、配方、触发文本
- 每条环境音的来源（`h3_native:*` 或 `synth:*`）
- `notes`：程序合成声明（逐条列出"哪一段是合成、不是授权素材"）

## 7. 本轮实测

| 指标 | 值 | 判定 |
|---|---|---|
| 人声/伴奏（活跃段） | 见 `delivery/logs/mix_report.md` | 阈值 ≥6dB |
| 削波采样点 | 0 | PASS |
| 配乐段数 | 按情绪曲线自动分段 | — |
| 环境音来源 | H3 原生优先，缺失才合成 | — |
| 声明 | `declared_full_score=false`，合成段逐条标注 | — |

> 完整数值以交付包里的 `logs/mix_report.json` 为准，本文不复述可能过期的数字。

## 8. 复现

```bash
# 程序合成（默认）
.venv/bin/storyvision produce story.txt --profile 1080p

# 用自有授权素材：按情绪名放置
#   music/tense.mp3  music/warm.mp3  music/sad.mp3 ...
.venv/bin/storyvision produce story.txt --music-dir ./music --profile 1080p
```

单测：`tests/test_audio_director.py`（情绪分段、拟音映射、ducking 电平、
用户 BGM 优先、H3 原生环境音优先、混音时长对齐）。
