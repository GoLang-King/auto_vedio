# Ref2VA 原生 6/8 steps 受控实验

实验日期为 2026-12-27，时区 Asia/Shanghai。源码基线为 746911ec69210b079fe6f50272eb6bd7019792ef。

## 条件与实际执行

Tela 0.5.21，MiniMax H3 Ref2VA INT4，Pika H3 Flex branch LoRA，dit/text w4a8，video VAE decoder int8，7GB VRAM budget，spark on。两组均为 864×480、73 frames、seed 20261317、cfg 1，使用同一提示词、首帧及三张相同 SHA 参考图，生成原生音频。

先停止闲置原服务，隔离 8766 依次以 --steps 6 和 --steps 8 启动。服务采样器日志分别报告 schedule source=--steps + --shift steps=6 和 steps=8。此前仅改变 HTTP 参数的无效实验未纳入本次比较。

| 实测项目 | 6 steps | 8 steps |
|---|---:|---:|
| 加载至 ready | 5.260s | 3.623s |
| 服务 job elapsed | 87.124s | 110.897s |
| DiT | 76.885s | 100.622s |
| 编码 | 2.851s | 3.040s |
| VAE 解码 | 5.750s | 5.579s |
| 原生日志 peak_vram | 6.15GiB | 6.15GiB |
| 原生日志 vram_plan peak_mib | 6638 | 6638 |
| SFace 中位相似度，同一原定妆照 | .4528 | .4989 |
| SFace 最低相似度 | .3084 | .3239 |
| 19 个检测样本中的漂移数 | 5 | 4 |
| 既有 .363 阈值自动身份门禁 | 未通过 | 通过 |
| 采样平均光流 | .813 | .894 |

peak_vram 是原生引擎报告的峰值，vram_plan 是规划字段。实验没有独立高频显存采样。每组只运行一次，加载时间差不构成稳定性能结论。

## 画面复核与配置判断

接触表可见两组均保持男人、风车和长椅，包含手部动作及机位推进。两组均未完成指定蹲姿，均偏离 locked tripod。8 steps 的一次自动身份结果较好，仍未完成电影表演、动作和提示词遵循验收。当前证据不足以确定最终生产配置。

同内容的原片与抽帧图、请求、服务 argv、日志和 SHA 位于 artifacts/v13.0/controlled-steps。quality-comparison.json 保存自动审片，steps-comparison.jpg 保存人工抽帧复核依据。没有用跨内容 PSNR/SSIM 评分。

## 恢复

finally 已实际运行 outputs/recovery/v13/restore-tela.py，退出码为 0。恢复核验确认原 8765 服务的完整 argv 与保存值一致，checkpoint、LoRA、steps=6 和二进制 SHA 一致，/health 返回 ready=true。证据为 outputs/recovery/v13/tela-restoration-verification.json。8767 工作台原进程继续运行。
