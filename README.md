# StoryVision —— 本地优先的小说短片制作工具

> 让只能使用国产廉价大模型（Qwen4 / DeepSeek V4.1 Flash / GLM 5.3 Flash）的用户，也能把小说章节变成可发布的 AI 短片。

## 核心卖点

**素材留在本机、坏一镜只返工一镜。**

不是"8 GB 显卡一键生成整集"，而是：

- 角色定妆 → 可编辑分镜 → 只给关键镜头生成视频 → 可返修成片
- 每个镜头独立任务：输入资产版本、模型版本、候选结果、已选结果全部落盘
- 改第 4 镜只重做第 4 镜和受影响的时间线
- 预算控制：记录每镜生成成本、重试次数、废片率

## 架构概览

```
小说文本
  │  Instructor 结构化输出（廉价 LLM 可完成）
  ▼
镜头单 JSON（剧情依据 / 角色 ID / 服装道具状态 / 景别 / 动作 / 时长 / 旁白）
  │
  ▼
定妆关键帧（Qwen-Image-2.1）──→ 完整预览（关键帧 + CosyVoice 旁白 + 轻微推拉）
  │                                    │
  │  仅高风险镜头                        │  旁白定时间线
  ▼                                    ▼
关键镜头视频生成                     FFmpeg 成片
  ├─ Tela + pi-H3 1.5（本地，FL2VA 首尾帧）
  └─ Wan2.2（云端，首尾帧）
  │
  ▼
双层 QC（FFmpeg 技术检查 + Qwen3-VL 内容检查）
  │
  ▼
MP4 + SRT + 可编辑镜头清单 → 单平台发布
```

## 目录结构

```
jianji/
├── docs/
│   └── PRD.md                 # 产品需求文档 v3.0
├── src/storyvision/
│   ├── plugins/               # ★ 插件目录：新增功能只加文件，不改核心
│   │   ├── __init__.py        #   Registry + autoload（自动发现）
│   │   ├── video_tela.py      #   @registry.register("video_backend", "tela")
│   │   └── video_wan.py       #   @registry.register("video_backend", "wan")
│   ├── core/
│   │   ├── events.py          # ★ 事件总线：模块间 emit/subscribe 解耦
│   │   ├── config.py          # ★ 配置：YAML + 环境变量覆盖，加配置项不改代码
│   │   ├── workflow/          # DAG 工作流引擎
│   │   ├── models/            # LLM / 图像 / 视频 / TTS 适配器
│   │   ├── backends/          # VideoBackend 抽象基类（具体后端在 plugins/）
│   │   ├── pipeline/          # novel2video / template2video / edit
│   │   ├── shot_manager/      # 镜头数据模型 / 预算控制 / 镜头级返工
│   │   └── acceptance/        # FFmpeg 技术检查 + Qwen3-VL 内容检查
│   ├── adapters/              # 素材库 / 发布平台 / 爬虫（后续）
│   ├── cli/                   # CLI 入口（首版）
│   ├── api/                   # API 入口
│   └── skills/                # Agent Skill 入口
├── tests/
└── examples/
```

## 扩展约定（防重构三支柱）

1. **插件注册表**（`storyvision/plugins/`）：新功能 = 新文件 + `@registry.register(kind, name)`，`registry.autoload()` 自动发现。kind 约定：`video_backend` / `pipeline` / `acceptance` / `tts` / `image` / `publisher` / `asset_source`。
2. **事件总线**（`core/events.py`）：生产者只 `bus.emit("shot.accepted", {...})`，消费者按需订阅；加 QC、通知、统计都不动渲染代码。
3. **配置外置**（`core/config.py`）：`storyvision.yaml` + `STORYVISION_*` 环境变量覆盖；新后端/新参数进配置默认值，不改调用方。

```python
# 例：三个月后新增一个"可灵"后端，只需新建 plugins/video_kling.py
from storyvision.core.backends.base import VideoBackend
from storyvision.plugins import registry

@registry.register("video_backend", "kling")
class KlingBackend(VideoBackend):
    name = "kling"
    ...
# 然后 storyvision.yaml 里 video.default_backend: kling —— 核心代码零改动
```

## 关键选型（Stars 为 2026-12-15 GitHub API 查证值）

| 模块 | 项目 | Stars | 协议 |
|------|------|-------|------|
| 结构化输出 | [Instructor](https://github.com/567-labs/instructor) | 14.2k | MIT |
| 提示词评测 | [Promptfoo](https://github.com/promptfoo/promptfoo) | 26.1k | MIT |
| 关键帧 | [Qwen-Image-2.1](https://github.com/QwenLM/Qwen-Image-2.1) | 2.3k | Apache-2.0 |
| **本地关键镜头** | [Tela](https://github.com/sfumato-ai/tela) + pi-H3 1.5 | 2049 | BUSL-1.1 |
| 云端关键镜头 | [Wan2.2](https://github.com/Wan-Video/Wan2.2) | 18.8k | Apache-2.0 |
| TTS | [CosyVoice](https://github.com/QwenAudio/CosyVoice) | 24.7k | Apache-2.0 |
| 内容 QC | [Qwen3-VL](https://github.com/QwenLM/Qwen3-VL) | 20.3k | - |
| 剪辑 | [FFmpeg](https://github.com/FFmpeg/FFmpeg) | 62.2k | LGPL/GPL |
| 体验基线 | [Toonflow](https://github.com/HBAI-Ltd/Toonflow-app) | 24475 | MIT |

## Tela 集成边界（重要）

- Tela 是**外部渲染器**：本项目不打包其运行时与权重
- BUSL-1.1：个人/学术/年收入 < $1M 免费；托管推理 API 或 ≥ $1M 需商业许可
- pi-H3 遵循 MiniMax H3 Community License（美/欧/英/韩为排除地区）
- GPU：仅 RTX 30/40/50（sm_86/89/120/121）；A100（sm_80）不支持
- H3 原生音频只作环境音候选，对白走 CosyVoice
- 时间线由 StoryVision 持有，最终剪辑走 FFmpeg

## 快速开始（规划中）

```bash
# 首版 CLI（Sprint 1 交付）
storyvision novel2video chapter.txt --out ./out/
# 输出：MP4 + SRT + 可编辑镜头清单
```

## 许可

本项目自身采用 MIT。Tela / pi-H3 / 各模型权重遵循其上游许可，见 [docs/PRD.md](docs/PRD.md) 第十二节。
## 本地环境状态（2026-12-15 实测）

| 组件 | 状态 | 位置 |
|------|------|------|
| tela v0.5.21 (cu128) | ✅ 已安装，`tela doctor` 通过 | `~/.local/lib/tela/`，软链 `~/.local/bin/tela` |
| GPU | ✅ RTX 4060 Laptop 8GB (sm_89) supported | driver 13.5 / runtime 12.8 |
| FL2VA pruned INT8 主检查点 | ⏳ 下载中（20.97GB） | `~/.tela/models/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors` |
| Qwen3-VL 32B INT8 text encoder | ⏳ 下载中（27.14GB） | `~/.tela/models/text_encoders/` |
| pi-H3 1.5 2step DWD adapter | ✅ 已完成（2,192,176,240 字节） | `~/.tela/models/dwd_adapters/` |
| BigVGAN Audio VAE / Video VAE | ⏳ 排队（text encoder 之后） | `~/.tela/models/vae/` |
| Toonflow v2.0.12 | ✅ 已部署并可启动 | `/home/user/Dev/Projects/Toonflow/`，见 [docs/toonflow_baseline.md](docs/toonflow_baseline.md) |

运行前需 `export LD_LIBRARY_PATH=$HOME/.local/lib/tela/lib:$LD_LIBRARY_PATH`

## 配置

默认配置在 [storyvision.yaml](storyvision.yaml)：本地 LLM 走 `http://127.0.0.1:8899/v1`（relay 改写到 `qwen4-35b-a3b`），视频后端 `tela` + pi-H3 1.5 2-step DWD adapter。

优先级：`STORYVISION_*` 环境变量 > `storyvision.yaml` > 代码内置默认。

```bash
# 只出预览（不调视频后端）
storyvision novel2video chapter.txt --out ./out

# 关键镜头实渲染
storyvision novel2video chapter.txt --out ./out --render-key-shots
```

包已 `pip install -e .` 装入 `.venv`，无需 `PYTHONPATH=src`。

### Tela FL2VA + pi-H3 1.5 实测（2026-12-15 02:48）

| 指标 | 值 |
|------|-----|
| 命令 | `tela render --checkpoint minimax_h3_fl2va_pruned_int8_convrot --first-frame --last-frame --dwd-adapter pi_h3_1_5_2step_dwd_adapter_int8_convrot --size 384x672 --frames 25 --steps 2 --vram-budget 6gb` |
| 冷启动 | 31.9s（含权重流式加载 18.1 GiB streamed 11/50 blocks） |
| 渲染耗时 | 18.1s（DiT 8.4s · encode 7.9s · decode 0.1s · other 1.6s） |
| 峰值 VRAM | 4.37 GiB（RTX 4060 Laptop 8GB 内） |
| 输出 | 384x672 h264 + aac，1.625s，39 帧，223KB |
| 首尾帧 | ✅ `--first-frame` / `--last-frame` 均被接受 |
| pi-H3 1.5 DWD | ✅ adapter overlay 73 weight overrides，SolH3DWDHead decode |

**结论**：Tela + pi-H3 1.5 在 8GB RTX 4060 Laptop 上可跑 FL2VA 首尾帧渲染，峰值 VRAM 4.37GiB，冷启动 32s，2 步渲染 18s。符合 PRD 9.3 PoC 预期。

## 本地环境最终状态（2026-12-15 02:50）

| 组件 | 状态 | 位置/版本 |
|------|------|-----------|
| **tela** | ✅ 已安装 | v0.5.21 (cu128)，`~/.local/lib/tela/`，软链 `~/.local/bin/tela` |
| **GPU** | ✅ 支持 | RTX 4060 Laptop 8GB (sm_89)，driver 13.5 / runtime 12.8 |
| **FL2VA checkpoint** | ✅ 已下载 | `~/.tela/models/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors` (20.97GB) |
| **text encoder** | ✅ 已下载 | `~/.tela/models/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors` (27.14GB) |
| **pi-H3 1.5 DWD adapter** | ✅ 已下载 | `~/.tela/models/dwd_adapters/pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors` (2.19GB) |
| **Toonflow** | 📋 未安装 | 体验基线，非核心依赖；release v2.0.12 linux-x64 可装 |

### 运行前环境

```bash
export LD_LIBRARY_PATH=$HOME/.local/lib/tela/lib:$LD_LIBRARY_PATH
export TELA_MODELS=$HOME/.tela/models
```

### 快速验证命令

```bash
tela render \
  --checkpoint $TELA_MODELS/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors \
  --first-frame /path/to/first.png \
  --last-frame /path/to/last.png \
  --prompt "your scene description" \
  --size 384x672 --frames 25 --steps 2 \
  --dwd-adapter $TELA_MODELS/dwd_adapters/pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors \
  --vram-budget 6gb \
  -o output.mp4
```
