# 独立技术审计摘要


**结论：不通过，且完整验收尚未完成。** 本轮只修改 `audit/v11.4-independent/` 下的审计交付物，没有改动业务源码、原测试、模型权重、数据库、服务配置或 Git 历史。

本轮重新核验了本地/远程 Git SHA、正式工作台、服务进程与 Tela 日志、权重路径及 SHA-256、pytest、前端类型检查/单测/构建，以及五类现存成片的媒体信息、完整解码和代表帧。项目测试通过不抵消真实交付物与声称不符的问题。

核心事实：
- `develop` 与 `origin/develop` 同为 `d215ca608c94af70bb61239cba770971f772ace3`。master 与 origin/master 同为 `0e3666fccc6264b89be35f52af21a8660181d9e0`。工作区除新增审计目录外干净。
- live Tela 为 `0.5.21 (abi v5)`。systemd unit、运行进程命令行和启动日志证明服务已载入 MiniMax H3 Ref2VA INT4、Pika H3 Flex LoRA `1.0 branch`，W4A8 与 6 steps。读取到的权重路径及 SHA 见 `evidence/logs/model_paths_and_units.txt`。这证明运行时已加载目标栈，不能替代本轮新发起的三次推理或正式工作台闭环验收。
- `/api/inference/status` 与工作台状态仍报告旧 Pi-H3 checkpoint、2 步和旧 DWD adapter，而当前 Tela 进程实际使用 Ref2VA。状态显示与实际进程不一致，属于重要运维可观测性缺陷。独立 adapter payload 探针还证明 Ref2VA 模式仍发出旧 `piflow/2步` 字段且忽略 `ref_paths`，因此正式业务链路的 Ref2VA 参考条件尚未被证实接入。
- `v114_landscape_60s_1080p.mp4` 实测 36.5 秒，非至少 60 秒。所谓 `v114_landscape_15s_4k_enhanced.mp4` 实测 9.125 秒，3840×2112，非 15 秒且非 3840×2160。两项报告描述与文件属性直接冲突。
- pytest `392 passed`。前端 Vitest `3 passed`、TypeScript 检查通过、Vite 生产构建通过。以上是代码级证据，不能证明模型质量、三个工作台真实端到端闭环、隔离和稳定性。
- 现存五类视频代表帧显示画面可辨认且构图有明确主题。抽帧观察无法证明运动自然度、主体跨帧一致性或整片叙事质量。

评分 36/100，详见 `SCORECARD.json`。全部 76 个任务在上游 TASKS.json 中标为 VERIFIED，但本轮尚未逐项完成全部验收条件。完整重新验收统计为 0 项全量通过、2 项发现明确反证、其余 74 项未完成独立全量验证。该数字衡量本轮已完成的审计，不代表项目实际仅有两项缺陷。
