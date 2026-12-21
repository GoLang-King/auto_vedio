# 本轮执行报告

## 结论先说

管线已经能真实产出成片。《老宅的灯》——1637 字原创短篇 → 31 秒完整视频，7 个真实生成关键帧、7 段真实图生视频、7 条中文配音、8 条烧录字幕、封面、QC 16 项全 PASS。全程 922 秒，零占位图。

成片：`artifacts/overnight_demo/final/final.mp4`

## 逐模块交付状态

| 模块 | 代码实现 | 实际运行 | 验收结果 |
|---|---|---|---|
| 图像生成 | ✅ `plugins/vision_tela.py` | ✅ 18 张真实出图 | **通过**。tela 文生图，单张 24–27 s，峰值 5.93–6.08 GiB |
| 人物一致性 | ✅ `Character` 档案 + `--ref:prompt` | ⚠️ 部分 | **部分通过**。服装/发型/轮廓跨镜头一致，脸不是同一张；8GB 下的显存折中 |
| AI 导演 | ✅ `core/director/analyze.py` | ✅ 1 次真实调用 | **通过**。识别 3 角色 / 1 场景 / 7 镜 / 情绪线，含 6 项结构校验 |
| 自动分镜 | ✅ `Shot` 18 字段 | ✅ 7 镜落盘 | **通过**。5 种景别、3 种转场（cut/dissolve/fade） |
| 视频生成 | ✅ `plugins/video_tela.py` | ✅ 7 段真实 i2v | **通过（受限）**。2 step DWD，运动幅度偏小，见 KNOWN_ISSUES #2 |
| TTS 配音 | ✅ `plugins/tts_edge.py` | ✅ 7 条中文音频 | **通过**。按性别+声线固定音色，同一角色跨镜不变 |
| 音乐音效 | ⚠️ 仅底噪 | ✅ 棕噪声底噪层 | **未达标**。没有配乐，没有拟音；`--bgm` 可挂外部音乐 |
| 自动剪辑 | ✅ `core/editors/assemble.py` | ✅ xfade 串联 + 混音 | **通过**。时长由音频反推，转场按镜头卡执行 |
| 字幕 | ✅ `core/editors/subtitle.py` | ✅ 8 条 ASS + SRT | **通过**。旁白/对白分样式，位置避开人脸 |
| QC | ✅ `core/acceptance/quality.py` | ✅ 16 项全 PASS | **通过**。含占位图硬门禁（动态范围 ≥30） |
| 预算系统 | ⚠️ 只记 GPU 时间 | ✅ 885.3 s 已记录 | **未达标**。`cost_estimate` 仍为 0，无价格表 |
| 任务恢复 | ✅ `core/taskstore.py` | ✅ 26 条任务全 done | **通过**。stage×shot 粒度，产物缺失自动重跑 |
| Toonflow | ✅ 已部署 v2.0.12 | ✅ 可启动 | **部分**。独立运行，未接本地 relay |
| 前端 | ❌ 无 | ❌ | **未实现**。只有 CLI |

**图例**：✅ 完成并实测 · ⚠️ 部分完成 · ❌ 未实现

## 哪些是本地模型，哪些是外部 API

| 环节 | 载体 | 本地/外部 |
|---|---|---|
| 分镜与角色分析 | qwen4-35b-a3b（自建上游 202.204.64.234:11434，经本地 relay） | 局域网自建，算本地 |
| 关键帧 / 定妆 / 场景图 | tela + MiniMax-H3 FL2VA INT8 | 本地 GPU |
| 图生视频 | tela + pi-H3 1.5 2step DWD | 本地 GPU |
| 配音 | edge-tts（微软免费接口） | **外部 API**，额度无上限，本轮 0 成本 |
| 剪辑 / 字幕 / 混音 / QC | ffmpeg | 本地 CPU |

## 哪些仍用降级策略

1. **图生视频失败时降级关键帧 zoompan**。`production.py` 里 `vid.render()` 失败会走 `normalize_clip(is_image=True)`，并在 `report.errors` 里写明。本轮 7 镜全部 i2v 成功，**未触发降级**。
2. **BGM 留空时降级环境底噪**。本轮走的是底噪路径，报告中已注明。
3. **`--no-i2v` 参数**可整体关闭图生视频。本轮未使用。

## 哪些功能受 8GB 显存限制

| 限制 | 具体表现 |
|---|---|
| 分辨率 | 只能 480×864。1080P 按面积推算需 11–13 GiB，会 OOM |
| 角色一致性 | `--ref` 只能用 `:prompt` 模式（省 1.2 GiB），一致性弱于 `:latent` |
| 采样步数 | i2v 只能用 2 step，运动幅度受限 |
| 批量生成 | 不能并行，18 次推理全部串行 |

## Git 提交

基线 `892579a` → 当前，新增 14 个原子提交：

| Commit | 内容 |
|---|---|
| `3893f5a` | TelaBackend 对齐 tela 0.5.21 真实参数表 + 生产路径接线 |
| `497cb0a` | 插件自动加载改惰性，消除循环导入 |
| `f543c3c` | 技术检查补音视频流规格校验 |
| `a597466` | Toonflow 本地基线部署记录 |
| `486d5d4` | 关键镜头渲染接通首帧传递 |
| `93d0650` | 流水线上线单测 |
| `e550377` | FL2VA + pi-H3 本地实测通过 |
| `67d9846` | 本地环境最终状态文档 |
| `cc63cbf` | 输出尺寸对齐 32 倍数 |
| `5453c16` | 改用 H3 原生音频 |
| `6bc9b3c` | 渲染镜头替换占位片段进入成片 |
| `c5aa358` | **真实视觉生产链**：导演层 + 图像后端 + TTS + 剪辑 + 内容 QC + 任务恢复 |
| `5839225` | 响度标准化 + 环境底噪层 + 19 项链路单测 |
| （本次） | 交付文档 |

测试：`53 passed`（82.5% 增幅，从 34 项到 53 项）。

## 关键突破：不需要新装图像模型

原计划装 diffusers + SDXL 解决「真实关键帧」。实测发现 `tela render -o out.png` 本身就能出静帧，且 `--ref` 支持参考图。于是省掉约 15 GB 下载和一整套 CUDA 环境，直接复用已有的 51 GB tela 权重。

验证记录：

```
tela render --checkpoint minimax_h3_fl2va_pruned_int8_convrot.safetensors \
  --quant dit=int8 --quant text=int8 --vram-budget 7gb \
  --sampler piflow --steps 4 --width 480 --height 864 \
  --prompt "a young Chinese woman standing in a dim hallway, holding an old brass key" \
  -o /tmp/t2i_test.png

→ still at 0.40 MP · 23.7 s (DiT 16.5 · encode 5.7 · decode 1.1) · peak_vram=5.93GiB
→ /tmp/t2i_test.png  499663 bytes
```

## 本轮踩到并修掉的坑

| 问题 | 根因 | 修法 |
|---|---|---|
| `final.mp4` 只有 5.6 s | `amix duration=first` 把混音截到首轨长度 | 改 `duration=longest` + `-t` |
| QC 阶段 `UnicodeDecodeError: 0xff` | ffmpeg 二进制 stderr 被当 UTF-8 解码 | 全部 `subprocess` 加 `errors="replace"` |
| 女角色配成男声 | 「中低音」里的「低」被关键词命中成男声 | 性别判断提到声音特质之前，并给 `Character` 加 `gender` 字段 |
| 特写镜头渲染成空走廊 | 提示词把风格串和场景长描述放最前，压过主体 | 改序：主体 → 景别 → 角色 → 场景 → 风格；特写追加 `wide shot` 负面词 |
| 台词被切断 | 镜头时长上限 12 s，但旁白 8.7 s + 台词 8.4 s | 上限提到 14 s + atempo 轻度压缩（≤1.3×） |
| 成片音量偏轻 | TTS 原始电平约 -31 dB | `loudnorm=I=-16:TP=-1.5:LRA=11` |
| `tela` 在 PATH 之外 | 装在 `~/.local/bin` | 后端 `_find_tela()` 显式兜底 + `_resolved_bin()` |

## 明天怎么用

**一键重跑**：

```bash
cd /home/user/Dev/Projects/pyproject/jianji
./run_demo.sh
```

**换故事**：

```bash
./run_demo.sh path/to/your_story.txt artifacts/my_project
```

**看进度**：

```bash
.venv/bin/storyvision tasks --workdir artifacts/overnight_demo --task-id overnight
```

**只看 QC**：

```bash
.venv/bin/storyvision qc artifacts/overnight_demo/final/final.mp4 \
  --ass artifacts/overnight_demo/subtitles/subtitle.ass --out /tmp/qcout
```

**全量重来**（清缓存）：

```bash
.venv/bin/storyvision produce artifacts/overnight_demo/input/story.txt \
  --workdir artifacts/overnight_demo --task-id overnight --fresh
```

## 未完成事项

1. 背景音乐与拟音（`Shot.audio` 字段已产出但无人消费）
2. 角色脸部严格一致性（需 `--refmod` 或 `:latent` 模式）
3. 1080P 输出（8GB 显存不足）
4. 预算价格表（`cost_estimate` 恒 0）
5. 前端界面
6. Toonflow 接本地 relay
7. 多章连续生产

详见 `KNOWN_ISSUES.md`。
