# StoryVision V11.3 阶段零：真实性基线审计报告

> 审计时间：2026-12-22 21:32 CST  
> 仓库路径：`/home/user/projects/pyproject/auto_vedio`  
> 当前分支：`develop` (`907ff42`) | `master` (`0e3666f`)（严格双分支，工作区干净）

## 1. 硬件与运行环境实测

- **GPU**：NVIDIA GeForce RTX 4060 Laptop GPU，驱动 `620.73.04`，总显存 `8188 MiB`（审计时刻占用 `4649 MiB`，空闲 `3209 MiB`）
- **CPU 内存**：总计 `23 GiB`（审计时刻可用 `2.6 GiB`，Swap 已用 `8.0 GiB`）—— **关键约束**：4K 渲染必须采用流式分块与逐镜磁盘缓存，严禁在内存中常驻整段 4K 帧序列。
- **磁盘空间**：`/` 可用 `215 GiB`
- **Python / AI 框架**：PyTorch `2.16.0+cu132`，CUDA `13.2` 可用，Spandrel `0.4.2`，OpenCV `5.1.0`
- **系统服务**：`storyvision-web.service`（8767）、`tela-serve.service`（8765）、`storyvision-llm-relay.service`（8899）全部 `active`

## 2. 现有模型权重核查

- **Tela**：`minimax_h3_fl2va_pruned_int8_convrot.safetensors` (20G)、`pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors` (2.1G)、`qwen3vl_32b_minimax_h3_int8_convrot.safetensors` (26G)
- **ComfyUI Checkpoints / VAE**：`sd_xl_base_1.0.safetensors` (6.5G)、`sdxl_vae_fp16_fix.safetensors` (320M)、`dreamshaper_8.safetensors`、`DreamShaper8_LCM.safetensors`、`anything_v5.safetensors`
- **ComfyUI ControlNet / CLIP Vision**：**缺失**（`models/controlnet/` 与 `models/clip_vision/` 当前均为空）
- **Visual Quality 超分模型**（`/home/user/.cache/storyvision/visual_quality_models/`）：已就绪 8 个开源权重（`RealESRGAN_x2plus`, `RealESRGAN_x4plus`, `realesr-general-x4v3` + `wdn`, `realesr-animevideov3`, `RealESRGAN_x4plus_anime_6B`, `RealCUGAN_up2x_conservative`, `SwinIR_M_x4_GAN`）

## 3. V11.2 现有成片基线评估（`ffprobe` + 质量指标实测）

| 成片 | 分辨率 | 帧率 / 帧数 | 时长 | 码率 | 色彩空间 | 锐度 | 光流闪烁 | 审计结论 |
|---|---|---|---|---|---|---|---|---|
| `urban_live_1080p.mp4` | 1920×1080 | 24fps / 354f | 14.75s | 9300 kbps | bt709 | 513.73 | 0.466 | 清晰度良好，但时长 14.75s 略低于 V11.3 的 15s / 360 帧标准 |
| `anime_2d_1080p.mp4` | 1920×1080 | 24fps / 354f | 14.75s | 13527 kbps | bt709 | 2837.37 | 0.931 | 二维线条清晰，但光流闪烁偏高（0.931），需进一步稳像 |
| `landscape_1080p.mp4` | 1920×1080 | 24fps / 354f | 14.75s | 9002 kbps | bt709 | 968.04 | 0.654 | 自然风景质感良好，但仅覆盖 3 类场景且未达 15s / 360 帧 |
| `shot01_2k_1440p.mp4` | 2618×1440 | 24fps / 124f | 5.17s | 16415 kbps | bt709 | 624.31 | 0.628 | 仅单镜 5s 2K，尚无 15s 4K (3840×2160) 完整成片 |

## 4. 功能状态严格分类

- **已实现且真实验证**：
  - 双分支制度（`develop` / `master`）、跨进程 GPU 锁 `/home/user/.cache/storyvision/gpu-inference.lock` + `POST /free` 显存调度
  - ComfyUI SDXL 1280×704 高清首帧 + Tela pi-H3 1.5 原生 1280×704 动态生成 + 分风格 Spandrel AI 超分 + 真实 BT.601→BT.709 色彩转换
  - 三个一级平级工作台（`/`、`/materials`、`/production`）与正式 `8767` 服务
- **已实现但尚未充分验证**：
  - `2160p` (4K) 增强档：配置项与分辨率规划已接入，但尚未完成 15 秒 / >=360 帧完整 4K 成片与断点恢复实测
  - 全链路 `logs/resolution_trace.json`：已在 `production.py` 写入，尚缺工作台可视化查看与 4K 链路端到端核验
- **仅存在代码接口或配置项**：
  - ControlNet 结构控制：`comfy_runner.py` 已有 `ControlNetLoader` / `ControlNetApplyAdvanced` 构图代码，但本地尚未安装任何 SDXL ControlNet 权重
  - 跨镜头全局 Visual Asset Registry：尚未建立统一的 9 类视觉资产注册与跨镜头引用体系
  - 自动化影视质量评估引擎：现有 `metrics.py` 缺少黑帧/损坏帧检测、重复帧检测、曝光/色彩异常检测、CLIP/特征相似度与 A/B 报告
- **存在缺陷或待补足**：
  - 现有自然风景成片仅 14.75s (354 帧) 且仅覆盖 3 类场景，需扩充至 5 类自然风景专项并产出 >=15s (>=360 帧) 的 1080p 与 2160p 完整成片
  - 正式工作台 `/production` 尚缺质量报告查看、分辨率追踪查看与项目级视觉资产注册管理入口
