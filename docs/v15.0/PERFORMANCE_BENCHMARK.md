# StoryVision V15.0 — GPU 性能与系统稳定性基准报告

> 硬件环境：Ubuntu 24, NVIDIA GeForce RTX 4060 Laptop GPU (8188 MiB VRAM), 23 GiB Host RAM
> 约束原则：不通过偷偷降分辨率、减帧数或降质伪造速度提升；全程保证主机在生成期间仍可正常使用。

## 1. 资源协调与稳定性机制核验

- **GPU 全局互斥**：跨进程文件锁 `/home/user/.cache/storyvision/gpu-inference.lock`（`fcntl.flock`），与 ComfyUI、Tela、Spandrel 全链路串行互斥，0 显存抢占崩溃。
- **按需加载与卸载**：ComfyUI 生图后调用 `POST /free` 卸载模型并关闭隔离实例，释放全部显存给常驻 `tela-serve` (`--vram-budget 7gb --preload-codecs off`, `H3_HOST_RAM_MB=3072`)。
- **断点续跑与缓存复用**：镜头级文件存在性 + 体积校验（`> 100 KB`）自动跳过已完成镜头，中断可零浪费续跑。

## 2. 实测性能与资源消耗对照

| 阶段 / 任务 | 实际分辨率与帧数 | 实测耗时 | GPU 峰值显存 | 主机 RSS | CUDA OOM | 系统可用性 |
|---|---|---:|---:|---:|---:|---|
| ComfyUI SDXL 1.0 空场景/定妆照 | `1280×704` (24 steps) | `~18–22s`/张 | `~5.8 GiB` | `~3.2 GiB` | `0` | 流畅可用 |
| Tela Ref2VA INT4 + Pika Flex (常规) | `864×480` (73 帧, 6 steps) | `87–92s`/镜 | `6.06–6.47 GiB` | `~4.5 GiB` | `0` | 流畅可用 |
| Tela Ref2VA INT4 + Pika Flex (高分) | `1024×576` (73 帧, 6 steps) | `118.9s`/镜 | `~6.8 GiB` | `~4.6 GiB` | `0` | 流畅可用 |
| 6 层视频理解 (`qwen4-35b-a3b`) | `89.65s` 参考片 (18 镜) | `18.0s` | `0 MiB` (CPU+Relay) | `<0.4 GiB` | `0` | 流畅可用 |
| 独立 100 分审片 (YuNet+SFace+RANSAC) | 单镜 / 成片 | `1.2–3.5s` | `0 MiB` (纯 CPU) | `<0.3 GiB` | `0` | 流畅可用 |
| 四轨声音事件时间轴 + AAC 封装 | `15–64s` 立体声 48kHz | `3–6s` | `0 MiB` (纯 CPU) | `<0.2 GiB` | `0` | 流畅可用 |
