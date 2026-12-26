---
name: gpu-resource-management
description: 处理 StoryVision 8GB GPU 生产中的内存准入、排队、桌面卡顿、资源采样及安全取消。
---

# 资源检查

```bash
.venv/bin/storyvision resources
.venv/bin/python scripts/monitor_resources.py --output /absolute/new-samples.jsonl --seconds 60 --interval 3
```

输出包含 RAM、Swap、PSI、GPU 温度和利用率、进程 RSS/Swap 及磁盘计数。结合内核 journalctl 的 OOM 与驱动记录分析卡死。计数差分用于评估采样期间的实际换页，Swap 占满本身不足以证明当前持续抖动。

使用工作台 `/api/resources` 查看进程内队列。默认 2 个工作线程和 8 个等待槽。429 表示准入被拒绝，先读取持久化 rejected/failed 状态与资源原因，再重试。

所有重型 GPU 阶段复用 visual_quality.gpu_lock.acquire_gpu_lock。显存不足会等待或超时，取消检查在锁等待和阶段边界执行。原锁文件 inode 必须保留。

`workflow cancel PROJECT` 发出取消请求。FFmpeg 工作台命令可终止子进程，模型任务在安全阶段边界停止；通过 Tela 的实际任务状态确认资源释放。

host 内存默认保留总量 10%，最低 1536 MiB。该初始阈值仍需模型峰值实验。已核验的 V12 系统 OOM 发生于 Tela 与 FFmpeg 并行，不能据此自动降低采样步数或分辨率。避免重型任务重叠，保留画质参数进行对照。

需要性能结论时分别记录模型计算、等待、加载、转码和后期耗时。保护驱动、内核、Swap 与 live config。
