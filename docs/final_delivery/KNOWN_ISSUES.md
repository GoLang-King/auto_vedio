# 已知问题与客观阻断

> 原则：能修的在本轮修掉；修不掉的是硬件/权重/外部服务约束，写清证据与替代方案，
> 不把未完成标成完成。

## 1. 1080P 不是模型原生生成

- **事实**：`tela render --upscaler` 需要真实超分权重（ESRGAN/SwinIR 类）。
  `find ~/.tela/models ~/ComfyUI/models` 无任何 `*upscal*` / `esrgan` / `swinir` 文件，
  `--latent-upscaler` 同样缺权重。8GB 显存也不足以直接跑 1080×1920 的 H3 latent。
- **本轮做法**：480×864 生成 → ffmpeg `lanczos` 等比放大 + 中心裁切 + `unsharp` + 细颗粒 → 1080×1920。
- **标注**：`resolution_report.json` 里 `is_native_generation=false`，
  `declared="低分辨率生成后超分"`；QC 报告与本文同步说明。
- **解锁条件**：放入一个 tela 兼容的 upscaler 权重，把
  `ProductionOptions.profile` 走的 `upscale_video()` 换成 `tela --upscaler` 即可，
  管线其余部分不用改。

## 2. 720P 原生也未启用

- 720 不是 32 的倍数，tela 只接受 32 倍尺寸；原生档需落 `704×1248`。
- 该档位代码已实现（`plan(profile="720p", native_720p=True)`），但**默认关闭**：
  8GB 显存下 704×1248 的 H3 推理尚未做过稳定性压测，不放进默认链路。

## 3. 配乐是程序合成的，不是授权曲库

- 本机无授权音乐素材，`audio.music_dir` 为空时按情绪合成（正弦和声 + 琶音 + 低音 + 脉冲）。
- 混音报告逐段标注 `source=synth:<mood>`，`declared_full_score=false`，
  并在 `production_report.errors` 里显式写一条"配乐全部为程序合成"。
- **解锁条件**：把授权音频按 `<mood>.mp3` 放进 `audio.music_dir`，会自动切到用户素材，
  合成段数变为 0。

## 4. 人脸级一致性只能到 refmod 这一层

- 本机没有 InsightFace / ArcFace 类身份编码模型，无法给出"人脸相似度"数值指标。
- 现有手段：`--refmod`（tela 原生角色修饰器，复用同一 156KB 身份向量）+ `--ref:prompt`。
- 报告给的是并排对照图 + 真实参数（显存/耗时/是否复用同一 refmod），
  不做没有模型支撑的伪评分。

## 5. 视频短于规划时长时用定格补足

- 归一化阶段用 `tpad=stop_mode=clone` 把短视频补到目标时长，避免音画错位。
- 副作用：补足段可能被 `freezedetect` 判为冻结画面（QC 会给 WARN 而非 FAIL）。
- 更彻底的解法是让 H3 一次生成到位（`--frames` 上取整），但会增加单镜耗时。

## 6. TTS 依赖外部服务

- `edge-tts` 需要外网；断网时配音失败，段落会缺旁白。
- 兜底：TTS 失败会写入 `tasks.fail` 与 `errors`，不会静默，但**没有本地离线 TTS**。
- 已有断点复用：成功过的 mp3 不会重复合成。

## 7. Toonflow 的文件式供应商插件未生成

- Toonflow 的完整供应商需要 `providers/*.ts` 形式的插件文件（`P1` 文件名校验）。
- 本轮只写官方设置层的 `settings.customProviders`，保证不破坏 Toonflow 启动；
  该 provider 在重启后仍存在，relay 真实调用已验证（见 `TOONFLOW_INTEGRATION.md`）。
- 若要在 Toonflow GUI 里直接选中该供应商，需要在它自己的供应商编辑器里保存一次，
  由它生成 `.ts` 插件。这一层不在本项目可控范围内。

## 8. 前端是单进程内存任务表

- 任务句柄在进程内存，多 worker 会分叉；服务重启后运行中任务显示上次状态。
- 定位单机单操作者，未引入队列。历史任务与详情从磁盘读取，不受影响。

## 9. 未做的能力（明确不做，不是"未完成"）

| 能力 | 状态 | 说明 |
|---|---|---|
| 口型同步 | 未实现 | H3 原生音频不对齐台词，需要额外 lip-sync 模型 |
| 音乐节拍对齐剪辑 | 未实现 | 目前按镜头时长切，不按 BPM 卡点 |
| 多语言字幕 | 未实现 | 仅中文 ASS/SRT |
| 自动去重镜头 | 未实现 | 分镜 QC 目前只校验结构与时长 |
| 参考视频驱动动作 | 未实现 | 需要 ref2va 权重，本机没有 |
