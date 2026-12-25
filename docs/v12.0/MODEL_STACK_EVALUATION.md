# StoryVision V12.0 视频生成技术栈与本地 8GB 显存选型评估报告

## 1. 硬件约束与核心结论

- **本地硬件**：NVIDIA RTX 4060 Laptop GPU（8188 MiB VRAM，sm_89）、23 GiB 系统内存、Ubuntu Linux。
- **核心工程发现（Ref2VA Exit 137 根因与解决）**：
  - `sfumato tela 0.5.4` 加载 `minimax-h3-ref2va-int4` 时将 9856 MiB DiT 权重分配于匿名主机堆（`checkpoint_tail_bytes=0`），在 23 GiB RAM（桌面占用后剩余 ~9 GiB）环境下与 `qwen3vl_32b_minimax_h3_int4` 叠加触发 Linux `global_oom`（exit 137）。
  - 升级至本机官方 `sfumato tela 0.5.21` 并配合 `H3_HOST_RAM_MB=3072 --vram-budget 7gb --preload-codecs off`，触发 `event=weight_spill reason=tight_host_ram impact=nvme_stream` 与 `text_w4a8 host=mmap slot_mb=243.3` + `text_evictions=1`，CPU 峰值 RSS 稳定在 **4.56–4.79 GiB**，GPU 峰值显存稳定 **6.06 GiB**，8/8 类场景 0 OOM 全部跑通。

## 2. 候选开源视频生成模型评估矩阵（基于 8GB VRAM + 23 GiB RAM）

| 模型 / 引擎 | 权重体积 | 显存需求 | 主机内存需求 | 原生能力与参考控制 | 速度（单镜 ~3-5s） | 许可证 | 本机适配结论 |
|---|---:|---:|---:|---|---|---|---|
| **MiniMax H3 Ref2VA INT4 + Pika H3 Flex (`:1.0:branch`, 6 steps, W4A8)** | 11.8 GB DiT + 1.96 GB LoRA + 14.7 GB Qwen3-VL INT4 | **实测 6.06 GiB** | **实测 4.6 GiB** (Tela 0.5.21 `nvme_stream`) | 原生多模态参考 `<Picture 1..N>` / `<Video 1>` / `<Audio 1>`，身份与构图保持强 | **实测 91–101s** (864×480, 73帧) | Tela BUSL-1.1 (<\$1M 免费) / 权重公开 | **V12.0 首选主力引擎**（已真机 8/8 场景验证） |
| **MiniMax H3 FL2VA INT8 + Pi-H3 1.5 DWD (2-step)** | 20 GB DiT + 2.1 GB DWD | **实测 6.3–6.5 GiB** | ~1.8 GiB (disk spill) | 首尾帧 I2V，原生可达 1280×704 124帧 | **实测 ~45–55s** | 同上 | **保留为高分辨率快速 I2V 备选与 A/B 基线** |
| **ComfyUI SDXL 1.0 + sdxl_vae_fp16_fix + ControlNet Canny Small** | 6.5 GB + 611 MB | **实测 5.8–6.4 GiB** | ~3.5 GiB | 高清 1280×704 首帧/角色定妆照/结构控制 | **实测 ~18–25s/张** | CreativeML Open RAIL++-M / Apache 2.0 | **V12.0 首帧与角色定妆主力引擎** |
| **Wan 2.1 / 2.2 (1.3B / 14B)** | 1.3B ~3 GB / 14B ~28 GB (GGUF Q4 ~9 GB) | 1.3B ~6 GB；14B 需深度 CPU offload | 14B 需 16–24 GB RAM | 1.3B 细节与真实感弱于 H3；14B 在 8GB+23GB 笔记本上单镜耗时 >8–15 分钟且易触发 swap 抖动 | 14B 过慢；1.3B 画质不及 H3 | Apache 2.0 | **暂不替换主力引擎**，保留为后续 Provider 扩展候选 |
| **LTX-Video (2B / 13B)** | 2B ~5 GB | 6–8 GB | 8–12 GB | 速度快但人物皮肤纹理与中文语义理解弱于 Qwen3-VL + H3 | 快 (~20s) | LTX-Video Open License | 仅适合极速草稿预览，不作为电影成片主力 |
| **HunyuanVideo (13B)** | ~26 GB (FP8/GGUF ~12 GB) | 最低 12–16 GB（8GB 极度受限） | >24 GB RAM | 8GB + 23GB RAM 笔记本上易 OOM 且缺少原生多参考图 Ref2VA 能力 | 极慢 (>10min) | Tencent Hunyuan Community License | **硬件不适配，不盲目安装** |

## 3. V12.0 三类独立影视生产策略（`src/storyvision/domains/video_strategies.py`）

1. **真人写实电影策略（`realistic_cinema`）**：SDXL 1.0 + ControlNet 生成 1280×704 高清首帧与角色定妆照 → Ref2VA INT4 + Pika H3 Flex (`:1.0:branch`, 6 steps, W4A8) 多参考图推理 → RealESRGAN_x2plus（都市写实）或 realesr-general-x4v3（文艺片暗部保护）分块超分 → 真 BT.709 色彩统一编码。
2. **二维手绘动画策略（`handdrawn_anime`）**：SDXL 二维手绘线条与纸面质感首帧 → Ref2VA INT4 + Pika H3 Flex → `realesr-animevideov3` 线条保护超分（**严禁套用真人人脸修复**）。
3. **高真实感自然风景策略（`natural_landscape`）**：自然风光光学/物理运动提示词编译 → Ref2VA INT4 / FL2VA 1280×704 原生动态推理 → `realesr-general-x4v3` 保护空气感与微纹理（**严禁人脸修复、口型同步、过度锐化与人工 HDR**）。

## 4. 本地能力上限与可扩展云端 Provider 接口

- 在 8GB 显存单卡下，原生 4K 端到端扩散推理不可行；本系统明确区分 **原生高清推理（864×480 / 1280×704）** 与 **Spandrel AI 分块增强 1080p / 4K**。
- 已在 `src/storyvision/domains/video_strategies.py` 定义 `RemoteVideoProvider` 与 `decide_execution_route()`：默认 `mode="local"`，仅在用户显式配置自有云端 Provider 并确认上传与费用后才允许切换远端，**系统绝不擅自调用任何付费 API**。
