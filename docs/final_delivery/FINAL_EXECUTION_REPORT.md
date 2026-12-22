# 最终执行报告

## 一 · 交付范围

本轮在既有 tela + pi-H3 1.5 链路上完成六项遗留工作，并重跑完整 E2E。
未替换任何模型权重，未删除任何已验证功能。

| 遗留项 | 状态 | 落点 |
|---|---|---|
| P0 背景音乐与拟音 | 完成 | `core/audio/{synth,director}.py`，四轨分轨混音 |
| P0 人物脸部一致 | 部分完成 | `core/director/identity.py` + `tela refmod`，refmod 生效，人脸像素级一致受源分辨率限制 |
| P1 1080P 输出 | 完成（超分路径） | `core/postprocess/upscale.py`，480×864 → 1080×1920 |
| P1 真实预算价格表 | 完成 | `core/cost.py`，本地/远程分账 + UNKNOWN 语义 + 预算闸门 |
| P1 完整前端 | 完成 | `api/app.py` + `api/static/index.html`，FastAPI 真实接后端 |
| P1 Toonflow relay | 完成 | `scripts/toonflow_relay.py`，真实 LLM 调用成功 |

## 二 · 核心模型

| 角色 | 名称 | 路径 | 字节 |
|---|---|---|---|
| 运行时 | tela 0.5.21（sfumato, abi v5） | `~/.local/lib/tela/` | — |
| 基座 | minimax_h3_fl2va_pruned_int8_convrot | `~/.tela/models/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors` | 20,970,379,616 |
| 加速 | pi-H3 1.5 DWD 2-step adapter | `~/.tela/models/dwd_adapters/pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors` | 2,192,176,240 |
| 文本编码器 | qwen3vl_32b_minimax_h3_int8_convrot | `~/.tela/models/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors` | 27,141,342,152 |
| 视频 VAE | minimax_h3_video_vae_int8_convrot | `~/.tela/models/vae/minimax_h3_video_vae_int8_convrot.safetensors` | 2,811,065,184 |
| 音频 VAE | minimax_h3_audio_vae_fp32 | `~/.tela/models/vae/minimax_h3_audio_vae_fp32.safetensors` | 605,254,808 |

**实际视频推理使用的模型**：FL2VA pruned int8 基座 + pi-H3 1.5 DWD adapter，
`--cfg 1.0 --sampler piflow --steps 8`。pi-H3 1.5 是挂在 FL2VA 上的蒸馏 adapter，
不是独立模型；`--dwd-adapter` 必须给绝对路径，`dwd_adapters/` 不在 tela 扫描目录内。

## 三 · 1080P 生成方式

**低分辨率生成后超分，不是模型原生 1080P。**

480×864 生成（FL2VA + pi-H3，显存峰值 5.95 GiB）→ ffmpeg lanczos 2.25× +
unsharp 0.55 + grain 3 → 1080×1920。锐度比 1.747（正常区间 0.45–6.0）。

`tela --upscaler` 参数存在但本机无任何超分权重，未使用神经网络超分。
原生 1080P 在 8GB 卡上不可行（latent 尺寸是 480×864 的 5.06 倍）。
探针命令 `storyvision probe-res --width 1080 --height 1920` 已提供，未执行。

## 四 · 测试

**69 项 pytest 全部通过**（原有 53 项 + 本轮新增 16 项）。

新增分布：`test_cost.py` 5 项、`test_audio_director.py` 5 项、
`test_resolution.py` 6 项。

## 五 · 最终成片

`artifacts/final_acceptance/run/final/final_1080p.mp4`

```
h264 1080x1920 24fps | aac 48000Hz 2ch | 39.541667s | 41,910,912 B
```

QC 16 项全 PASS。混音人声/伴奏比 8.75 dB（判据 ≥6 dB），削波 0 点。
交付包 `artifacts/final_acceptance/delivery/` 共 78 个文件 / 113.6 MB，
含 MANIFEST.json（逐文件 sha256 前 16 位）。

## 六 · Git Commit

| Commit | 内容 |
|---|---|
| `6bc9b3c` | 渲染成功的关键镜头替换占位片段进入成片 |
| `c5aa358` | 真实视觉生产链 — tela 文生图 + 角色一致性 + TTS + 自动剪辑 + 内容 QC |
| `5839225` | 响度标准化 + 环境底噪层 + 19 项链路单测 |
| `645251c` | 隔夜交付报告五件套 + 一键生产脚本 |
| `44d3e35` | Audio Director 分轨混音 + CostManager 分账 + refmod 身份锚点 + 1080P 后处理 + Web 管理台 |
| `2e5260d` | 六项遗留验收文档 + 角色一致性实验 + 交付打包脚本 |
| `4d54f8e` | 音频分轨素材落盘（配乐段/拟音可单独试听） |

## 七 · 验收表

| 功能 | 代码完成 | 实际运行 | 真实验收 |
|---|---|---|---|
| tela 0.5.21 | 是 | 是 | 是 — 7 镜真实推理，GPU 1222.2s |
| pi-H3 1.5 | 是 | 是 | 是 — `--cfg 1.0 --sampler piflow` 跑通，单镜 68–83s |
| FL2VA | 是 | 是 | 是 — 20.97 GB pruned int8 权重加载 |
| 文生图 | 是 | 是 | 是 — 7 关键帧 + 2 定妆图 + 2 场景图 |
| 图生视频 | 是 | 是 | 是 — 7 段 480×864 / 97 帧 / 24fps |
| 人物一致性 | 是 | 是 | 部分 — refmod 生效，服装/发型/轮廓稳定；人脸像素级一致受 480×864 源限制 |
| AI 导演 | 是 | 是 | 是 — 7 分镜，多景别，情绪曲线 |
| 自动分镜 | 是 | 是 | 是 — 角色绑定自动推导（C1×7 镜，C2×4 镜） |
| TTS | 是 | 是 | 是 — 4 旁白 + 5 对白，122 字 |
| BGM | 是 | 是 | 部分 — 5 段配乐，全部程序合成（无授权素材库），报告已标注 `declared_full_score=false` |
| SFX | 是 | 是 | 是 — 14 条拟音（rain/door/water/thunder/crackle） |
| 自动剪辑 | 是 | 是 | 是 — 36.07s 时间轴，音画差 0.00s |
| 字幕 | 是 | 是 | 是 — 12 条，ASS + SRT，全部在时长内 |
| 1080P | 是 | 是 | 是（超分）— ffprobe 验证 1080×1920，锐度比 1.747；**非原生** |
| 预算系统 | 是 | 是 | 是 — 34 条台账，0 条未知价，本地/远程分账 |
| 任务恢复 | 是 | 是 | 是 — `tasks.db` 状态机，`is_done` 跳过已完成 |
| 前端 | 是 | 是 | 是 — FastAPI 真实接后端，7 关键帧 / 3 定妆图 / 16 QC / 24 音频轨 |
| Toonflow Relay | 是 | 是 | 是 — 真实 LLM 调用 55.32s，198 in / 399 out token，JSON 合法 |
| QC | 是 | 是 | 是 — 16 项全 PASS |

## 八 · 未完成事项与客观阻断

| 项 | 阻断原因 | 可行替代 |
|---|---|---|
| 原生 1080P 生成 | RTX 4060 Laptop 8GB，480×864 已占 5.95 GiB | 已交付超分路径；探针命令已提供 |
| 720P 原生档启用 | 704×1248 显存峰值未实测 | 开关已实现 + 单测覆盖，待实测后开默认 |
| 神经网络超分 | `~/.tela/models` 无 upscaler 权重 | ffmpeg lanczos + unsharp，锐度比在正常区间 |
| 授权 BGM 素材 | 本机无合法授权音乐库 | 程序合成 6 段，混音报告逐段标注 `synth=true` |
| 人脸像素级一致 | 2-step DWD + 480×864 源分辨率 | refmod 已稳定中低频特征；提升路径见 `CHARACTER_CONSISTENCY.md` |
| Toonflow 插件生成 | 未在本轮范围内 | relay 接入已验收，插件链路未触碰 |

以上六项不以措辞掩盖，逐条记录在 `KNOWN_ISSUES.md`。