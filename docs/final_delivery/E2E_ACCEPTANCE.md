# E2E 验收

## 一 · 测试故事

`artifacts/final_acceptance/source_story.txt` —— 原创短篇《老宅的灯》，约 1200 字。

| 要求 | 覆盖 |
|---|---|
| 2 个主要角色 | 林岚（C1，归乡女儿）、陈默（C2，老宅守井人） |
| 2 个场景 | S1 老宅客厅、S2 后院井台 |
| 多种景别 | 远景 / 中景 / 近景 / 特写混合（见分镜表） |
| 人物对白 | 5 条对白，分配给 C1 / C2 |
| 旁白 | 4 段旁白 |
| 情绪变化 | 压抑忐忑 → 克制重逢 → 悲伤怀念 → 沉重神秘 → 温暖承诺 → 安宁希望 |
| 背景音乐 | 5 段配乐（程序合成，已标注） |
| 环境音 / 拟音 | 7 条 H3 原生环境音 + 14 条拟音 |

## 二 · 执行命令

```bash
cd /home/user/Dev/Projects/pyproject/jianji
export LD_LIBRARY_PATH="$HOME/.local/lib/tela/lib:$LD_LIBRARY_PATH"
.venv/bin/storyvision produce artifacts/final_acceptance/source_story.txt \
  --title "老宅的灯" --workdir artifacts/final_acceptance/run --task-id final \
  --profile 1080p --width 480 --height 864 --image-steps 6
```

## 三 · 阶段执行结果

| 阶段 | 内容 | 耗时 | 结果 |
|---|---|---|---|
| 1 | 剧情分析（本地 LLM relay） | 31.8s | 真实 JSON，1326 in / 4389 out token |
| 2a | 角色圣经 C1 / C2 | 127.1s | 2 张定妆图 |
| 2b | 身份锚点 refmod | <0.1s | `sv_C1` / `sv_C2` 复用已构建产物 |
| 2c | 场景圣经 S1 / S2 | 148.5s | 2 张场景图 |
| 4 | 关键帧 ×7 | 333.0s | 7 张，每镜带 `--refmod sv_C1:0.8` |
| 5 | TTS ×9 | 19.0s | 4 旁白 + 5 对白，153 字 |
| 6 | 图生视频 ×7 | 614.4s | 7 段 480×864 / 97 帧 / 24fps，含 H3 原生音轨 |
| 7b | Audio Director | 4.7s | 5 配乐段 + 14 拟音 + 7 环境音，四轨混音 |
| 7 | 自动剪辑 + 字幕 | 20.8s | 11 条字幕，ASS 烧录 |
| 8b | 超分 1080P | 80.6s | 480×864 → 1080×1920 |
| 9 | QC | 7.2s | 16 项检查全 PASS |
| 10 | 成本 + 性能 | <0.1s | 34 条台账 |
| — | **合计** | **1382.6s** | GPU 1222.2s，显存峰值 5.95 GiB |

本次为**清空 workdir 后的完整冷跑**，无缓存复用，所有数字均为真实首次执行。

## 四 · 成片

`artifacts/final_acceptance/run/final/final_1080p.mp4`

```
h264 1080x1920 24/1 fps | aac 48000Hz 2ch
duration 39.541667s | size 41,910,912 B
```

## 五 · QC 结果（16 项全 PASS）

| 检查 | 结果 |
|---|---|
| 文件体积 | 41.9 MB |
| 视频编码 | h264 1080x1920 |
| 音频编码 | aac 48000Hz |
| 分辨率符合档位 | 1080x1920 |
| 帧率 | 24.00 fps |
| 动态范围 | 185.0 |
| 无冻结帧 | PASS |
| 平均响度 | -19.4 dB |
| 峰值 | -1.4 dB（未削波） |
| 音画同步 | 视频 39.54s / 音频 39.52s，差 0.02s |
| 字幕条数 | 11 条 |
| 字幕时间轴 | 全部在时长内 |
| 画面真实性 ×4 | 201 / 203 / 190 / 195（>30 为真实画面，非纯色占位） |

## 六 · 混音结果

| 指标 | 值 | 判据 |
|---|---|---|
| 人声/伴奏比（人声活跃段） | 8.75 dB | ≥6 dB 视为人声清晰 → PASS |
| 侧链压低 | -9.0 dB | 配置值 |
| 削波采样点 | 0 | PASS |
| 配乐段 | 5 段（用户素材 0 / 程序合成 5） | 已在报告标注 |
| 拟音 | 14 条 | rain / door / water / thunder / crackle |
| 环境音 | 7 条 | 全部来自 H3 原生音轨 |

分轨 RMS：voice -28.55 / music -30.0 / sfx -29.32 / ambience -38.0 / mix -26.18 dB。

配乐段与情绪曲线：neutral（沉重疏离，0–13.7s）→ sad（隐忍悲伤，13.6–17.4s）→
neutral（沉郁执念，16.9–29.0s）→ warm（温暖安放，28.5–34.6s）→ hope（安宁希望，34.5–39.5s）。
相邻同情绪段自动合并，段间 0.5s 交叉淡化。每段配乐与每条拟音都已单独落盘
（`audio/music/seg*.wav`、`audio/sfx/<shot>_<recipe>.wav`），可逐轨试听。

## 七 · 断点续跑与重试

`tasks.db` 记录每个阶段任务的 `done` / `running` / `failed` 状态与耗时。
重跑同一 `--task-id` 时，`is_done` 检查会跳过已完成任务，不重复调 LLM、
不重复生成关键帧与片段。本次交付数字来自**清空 workdir 后的完整冷跑**，
无缓存复用；在此之前做过一次增量重跑验证缓存路径（95.6s 完成，GPU 0s），
两条路径都符合预期。

独立重试失败镜头：`storyvision retry --task-id final --stage clip --shot S03`
（CLI 已实现，走同一 `tasks.db` 状态机）。

## 八 · 未完成项与客观阻断

| 项 | 状态 | 原因 |
|---|---|---|
| 原生 1080P 生成 | 未做 | 8GB 显存不足，FL2VA 在 480×864 已占 5.95 GiB。探针命令已提供，未执行原生尝试 |
| 720P 原生档 | 未启用 | 704×1248 显存峰值未实测，开关已实现并有单测 |
| 神经网络超分 | 不可用 | `~/.tela/models` 下无任何 upscaler 权重，`tela --upscaler` 缺输入 |
| 授权音乐素材 | 未使用 | 本机无合法授权 BGM 库，5 段配乐全部程序合成，混音报告 `synth_music_segments=5`、`declared_full_score=false` 已标注 |
| 人脸像素级一致 | 部分 | refmod 已生效（服装/发型/轮廓稳定），但 2-step DWD 下人脸细节仍受 480×864 源限制 |

以上五项在 `KNOWN_ISSUES.md` 中逐条记录，不以措辞掩盖。