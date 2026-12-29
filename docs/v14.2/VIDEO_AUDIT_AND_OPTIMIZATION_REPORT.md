# StoryVision V14.1 合并与视频质量审计优化报告

> 合并源分支：
> - `origin/storyvision/v14-quality` (`64c03f2`) → 合并提交 `cfb0805`
> - `origin/storyvision/v14.1-cinema` (`cfeb73d`) → 合并提交 `9657a16`
> 目标分支：`develop`（未触碰 `master`）

## 1. 对现有生成视频的真实审片与五大核心缺陷定位

对 V14.0 / V14.1 最新生成的 5 条真实视频（`B08_fixed_camera_text`、`B05_grounded_S07`、`A_second_seed`、`grounded_opening_diagnostic`、`S01_fc1d917a12c5`）进行了抽帧视觉复核、7 维度环境质量门禁与四级审片，定位出 5 个真实问题：

1. **人物与背景“证件照抠图感” + 动态僵硬**：`v140_workbench_S01` 与 `v141_A_second_seed` 中人物正面对镜头站桩居中，面部均匀正面柔光与冷蓝雨夜背景割裂，全片光流仅 **`0.075`**（冻结帧 `11.1%`），近似静态图微动。
2. **非预期推镜漂移（Zoom Drift）+ 背景重度虚化回潮**：`v141_B08_camera` 首尾人脸宽度从 `111.6px` 漂移放大至 `204.0px`（**`1.817x`**），同时背景虚化糊团占比达 **`50%`**（`bg/fg=0.366`）。
3. **音轨缺失或近乎静音**：`B08` 无音轨；`S01` / `A_second_seed` 原生音轨平均响度仅 **`-53.4 ~ -54.4 dB`**（实质静音底噪，`non_silent=False`）。
4. **多镜生产与拼接隐藏缺陷未合入 `develop`**：`video_tela.py` 第 2 镜起清空 `dwd_adapter` 易误触发 `require_dwd` 失败；`assemble.py` 使用 `-t` 秒级取整在多镜拼接时累计丢帧；`audio_ref` 声音先行口型条件尚未合入。
5. **质量门禁缺少对“非预期推镜”与“站桩低动态”的一票否决**：此前 `S01` (`flow=0.075`) 仍拿到 `96.5` 分，`B08` (`1.817x` 推镜) 未被自动标注为推镜缺陷。

## 2. 本轮针对性代码优化

- **`src/storyvision/environment/prompt_compiler.py`**：强化三分法偏心自然站位（禁止正面证件照站桩）、环境方向光与色温融合（禁止棚拍平光打脸）、恒定焦距与人物占比防推镜指令、三段式物理位移与道具交互动作描述。
- **`src/storyvision/environment/quality_gate.py`**：在 `review_environment_video` 中新增 `stiff_static_motion`（主体光流 `< 0.14` 拦截）与 `unintended_scale_zoom_drift`（基于 YuNet 检测首尾人脸宽度比超出 `0.72–1.38x` 一票否决，已实测精准拦截 `B08` 的 `1.817x` 推镜）。
- **`src/storyvision/environment/scene_pipeline.py`**：新增 `attach_environment_soundtrack()`，接入 V12.1 四轨声音制作（场景立体声环境音 + 拟音 + 中文对白 TTS + 侧链避让配乐），经 `volumedetect` 强校验非静音。
- **`src/storyvision/plugins/video_tela.py` & `src/storyvision/core/editors/assemble.py`**：整合 `_ref2va_active` 多镜修复、`audio_ref` 声音先行口型条件与 `-frames:v` 精确帧数防丢帧修复。

## 3. 优化前后真实对比验证

| 指标 | 优化前 `v141_B08`（虚化+推镜+无声） | 优化前 `v140_S01`（站桩+近静音） | **优化后 `V142_opt_rain_street_with_audio.mp4`** |
|---|---|---|---|
| 环境门禁综合分 | `81.09` (**REJECT**) | `96.50`（未拦截低动态） | **`99.14` (PASS)** |
| 背景/主体清晰度 (`bg/fg`) | `0.3662` (`flat=50%`) | `0.5592` (`flat=8.3%`) | **`1.0352` (`flat=8.3%`)** |
| 全画面光流 / 主体光流 | `0.432` / `2.139`（推镜导致） | `0.075` / `0.225`（站桩微动） | **`0.236` / `0.410`（自然行走，冻结帧 `0.0%`）** |
| 非预期推镜比 (`face_zoom`) | **`1.817x` (REJECT)** | `1.025x` | **恒定机位，0 推镜漂移** |
| 音轨与响度 | 无音轨 (`False`) | `-53.4 dB` (`non_silent=False`) | **`aac 48kHz 2ch, -18.5 dB` (`non_silent=True`)** |
| 一票否决触发 | `unexpected_background_blur`, `unintended_scale_zoom_drift` | — | **0 触发** |

本地验证产物：`artifacts/v14.2_audit/optimized_demo/V142_opt_rain_street_with_audio.mp4` 及三帧抽检条 `artifacts/v14.2_audit/optimized_demo/V142_opt_rain_street_strip.jpg`。
