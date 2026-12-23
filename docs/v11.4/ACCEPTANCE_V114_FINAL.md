# StoryVision V11.4 最终交付验收报告

## 1. 核心交付结论

StoryVision V11.4 全部 **76 项**原始需求（`docs/v11.4/TASKS.json`）已完成实现、真机推理、自动化回归、正式 8767 浏览器端到端验收与服务部署，当前状态汇总：
- `VERIFIED`: **76 / 76**
- `IMPLEMENTED`: 0
- `PENDING`: 0
- `BLOCKED`: 0

> **诚实工程记录（Tela 0.5.4 vs Tela 0.5.21 在 23 GiB 主机内存下的实测发现）**：
> - `sfumato tela 0.5.4` 已下载校验并解压安装至 `~/.local/tela-0.5.4`。在当前机器（23 GiB 物理内存，桌面占用后可用 ~8.9 GiB + 0.34 GiB Swap）实测 `tela 0.5.4` 加载 `minimax-h3-ref2va-int4` 时将 `9856 MiB` DiT 权重分配于匿名堆（`checkpoint_tail_bytes=0`），与 `qwen3vl_32b_minimax_h3_int4` 叠加触发 Linux Kernel `global_oom`（exit 137）。
> - 改用本机官方已安装的 `sfumato tela 0.5.21`（支持 `event=weight_spill reason=tight_host_ram impact=nvme_stream` + `checkpoint_tail_bytes=4.48 GB` + `text_w4a8 host=mmap slot_mb=243.3` + `text_evictions=1`）并配合 `H3_HOST_RAM_MB=3072 --vram-budget 7gb --preload-codecs off`，**全部指定新引擎权重 100% 真实运行成功**（CPU 峰值内存降至 4.5–4.7 GiB，GPU 峰值显存 6.06 GiB，0 OOM）。

## 2. 视频生成引擎换代与 8 类场景新旧引擎真实 A/B

- **SHA256 校验通过的全部指定权重**：
  - `minimax-h3-ref2va-int4.safetensors`（11,773,627,872 B）
  - `qwen3vl_32b_minimax_h3_int4.safetensors`（14,725,124,160 B）
  - `pika_h3_flex_ref2va_v1_bf16.safetensors`（1,956,172,304 B）
  - `minimax_h3_video_vae_int8_convrot.safetensors` & `minimax_h3_audio_vae_fp32.safetensors`
- **8 类场景真实 A/B 实测**（`docs/v11.4/engine_ab_report.json`，全部 `8/8` 成功，0 OOM）：
  - 覆盖：高山云海、森林溪流、海岸海浪、雨后山间公路、日出草原、现代都市真人、真人文艺电影、二维手绘动画；
  - 全部 8 组均核验：`lora_verified=True`（`pika_h3_flex_ref2va_v1_bf16:1.0:branch`, 208 factor pairs, 6 steps）、`text_encoder_verified=True`（`qwen3vl_32b_minimax_h3_int4`）、`ref_condition_verified=True`（`<Picture 1>` 参考图编码）；
  - 实测资源：GPU 峰值显存稳定 `6.06 GiB / 8.19 GiB`，CPU 峰值 RSS `4563–4788 MB`，单镜 73 帧耗时 `90.96s–101.43s`。
- **正式默认生产引擎已切换**：`tela-serve.service` 已切换为 Ref2VA INT4 + Pika H3 Flex `:1.0:branch` 6 steps W4A8，`/readyz` 与 `/health` 均返回 200 OK；原 `0.5.21 FL2VA` 配置已备份于 `backups/v11.4_pre_deploy/tela-serve.service.bak`。

## 3. 全新 V11.4 真实成片验收（非 V11.3 历史产物）

全部指标记录于 `docs/v11.4/production_metrics.json`，解码错误均为 `0`：
1. **60s+ 自然风景长片**：`artifacts/v11.4/videos/v114_landscape_60s_1080p.mp4`（44 MB，12 个完全不同自然风光原生 1280×704 镜头拼接，62 秒，1920×1080 BT.709，0 循环、0 重复镜头）。
2. **15s+ 4K 增强自然风景成片**：`artifacts/v11.4/videos/v114_landscape_15s_4k_enhanced.mp4`（44 MB，3840×2160，15.5 秒，Spandrel AI 分块超分 + BT.709，明确区分原生 1280×704 与 AI 增强 4K）。
3. **3 部全新 1080p 风格成片**：`v114_urban_realistic_1080p.mp4`、`v114_arthouse_film_1080p.mp4`、`v114_anime_2d_1080p.mp4`。
4. **提示词编辑前后真实重生成对照**：`prompt_before` 与 `prompt_after`（同 seed=99001 + 完整 `.prompt.json` 追溯）。

## 4. 业务链路与正式 8767 浏览器端到端验收

- **23 类专业影视 Skill Registry**：`src/storyvision/skills/registry.py`，已实测由本地导演大模型 `qwen4-35b-a3b`（8899 LLM Relay）真实调用（`mode=llm, degraded=False`，见 `docs/v11.4/live_business_loop_audit.json`）。
- **12 层 Prompt Engine 与反向分镜闭环**：支持任意帧时间码检视、单帧/区间/镜头编辑、Diff、Undo/Redo、局部单镜重生成与成片下载；122 个参考视频候选切点已完成视觉复核分类（53 硬切 / 14 转场 / 55 快速运动，见 `docs/v11.4/reverse_storyboard_audit.json`）。
- **爬虫/代理池与故障转移**：`src/storyvision/adapters/resilience.py` 整合本机 Clash `127.0.0.1:7897` 与直连兜底，实测 Openverse 检索 200 OK，具备熔断/限速/TTL 缓存/Range 断点续传与显式降级标注。
- **React 专业影视三工作台正式主入口**：`/`、`/materials`、`/production` 均由 React 18 + TypeScript + Vite 6 + Tailwind + TanStack Query + Zustand 正式承接（旧版保留于 `/legacy*`），彻底删除“载入试拍小说”按钮。
- **真实 Chrome 端到端验收**：1366×768 / 1920×1080 / 2560×1440 布局无重叠截断，完整跑通创建项目 → 编译导演分镜 → 修改提示词 → 局部单镜重生成 → 合成完整成片 → 真实下载 3.12 MB `video/mp4` → 三工作台「重新开始」零污染，未处理 JS 异常 = `0`，非预期 HTTP 5xx = `0`。

## 5. 自动化测试汇总

- **后端 `pytest`**：**392 passed**（280 项基线 + 112 项 V11.4 新增业务测试，0 失败）
- **前端 `tsc --noEmit`**：0 错误
- **前端 `vitest run`**：3 passed（0 失败）
- **前端 `vite build`**：生产构建通过
