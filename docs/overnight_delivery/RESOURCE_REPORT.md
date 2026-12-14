# 资源报告

## 硬件

| 项 | 值 |
|---|---|
| GPU | NVIDIA GeForce RTX 4060 Laptop GPU，8188 MiB（约 8GB） |
| 计算能力 | sm_89 |
| 驱动 / CUDA | 620.73.04 / runtime 12.8 |
| 内存 | 23 GiB（本轮峰值占用 16 GiB，其中 tela 文本编码器 mmap 约 23.83 GiB 权重按需换页） |
| 系统盘 | 468 GB，已用 259 GB，可用 186 GB |

## 模型文件（`~/.tela/models`，合计 51 GB）

| 文件 | 大小 | 用途 |
|---|---|---|
| `diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors` | 20.97 GB | 主 DiT，INT8 ConvRot |
| `text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors` | 27.14 GB | 文本/视觉编码器，INT8 |
| `vae/minimax_h3_video_vae_int8_convrot.safetensors` | 2.81 GB | 视频 VAE |
| `vae/minimax_h3_audio_vae_fp32.safetensors` | 0.61 GB | 音频 VAE（BigVGAN） |
| `dwd_adapters/pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors` | 2.19 GB | pi-H3 1.5 2-step DWD 加速器 |

全部已核对：`tela doctor` 报 `1 checkpoints`、无 `missing=`。

## 显存实测

| 操作 | 分辨率 | 峰值显存 | 备注 |
|---|---|---|---|
| 文生图（6 step） | 480×864 | 5.93–6.08 GiB | 字符/场景/关键帧同规格 |
| 图生视频（2 step + DWD） | 480×864 | 4.51 GiB | DWD 跳过 Video VAE 解码 |
| 空载 | — | 0.07 GiB | — |

8 GB 卡上留出约 2 GiB 余量。**没有触发 OOM**。1080P（1080×1920）未测试，按面积 5 倍推算峰值约需 11–13 GiB，预计会 OOM 或大量换页。

## 时间成本（《老宅的灯》7 镜 31 秒成片）

| 阶段 | 耗时 | 占比 |
|---|---|---|
| 导演分析（LLM） | 13.8 s | 1.5% |
| 角色定妆 ×3 | 111.5 s | 12.1% |
| 场景概念图 ×1 | 29.9 s | 3.2% |
| 关键帧 ×7 | 257.5 s | 27.9% |
| TTS 配音（7 条） | 9.6 s | 1.0% |
| 图生视频 ×7 | 486.9 s | 52.8% |
| 剪辑合成 | 11.3 s | 1.2% |
| 封面 | 0.1 s | 0.01% |
| QC | 1.8 s | 0.2% |
| **合计** | **922.4 s** | 其中 GPU 885.3 s |

单位成本：**约 30 秒成片 / 15 分钟**。瓶颈是图生视频（每镜约 70 s 的 tela i2v，含冷启动）。

按此推算：1 分钟成片约 30 分钟；5 分钟成片约 2.5 小时。可通过 `--no-i2v`（改用关键帧 zoompan）把图生视频阶段从 487 s 压到约 15 s，代价是动作幅度归零。

## 外部 API 成本

| 服务 | 用量 | 费用 |
|---|---|---|
| 本地 LLM relay（qwen4-35b-a3b） | 1 次分析调用，约 6 K tokens 输出 | 0（自建上游） |
| edge-tts | 7 条中文合成 | 0（微软免费接口） |
| tela | 18 次 GPU 推理 | 0（本地） |

**本轮外部 API 花费：0 元。**

## 产物体积

| 目录 | 大小 |
|---|---|
| `artifacts/overnight_demo` 合计 | 54 MB |
| `final/final.mp4` | 6.1 MB（31 s，480×864，CRF 18） |
| 关键帧 7 张 | 3.5 MB |
| 定妆图 3 张 | 1.5 MB |
| 生成片段 7 个 | 7.2 MB |
| 音频中间件 | 30 MB（wav 未压缩，可清理） |

## 清理建议

`audio/*.wav` 中间文件占 30 MB，成片完成后可删。`tmp/` 下的归一化片段与无声视频同理。
