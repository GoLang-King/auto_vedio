# StoryVision 工程规则

- 续跑 V11.4 前读 docs/v11.4/REQUIREMENTS.md、TASKS.json、ACCEPTANCE.md、BLOCKERS.md 和 RESUME.md。原始要求保持不变，不能用摘要替代。
- 状态仅允许 PENDING、RUNNING、IMPLEMENTED、VERIFIED、BLOCKED；VERIFIED 须提供真实运行及可回读证据。实现、单测与 Git 提交不等于最终验收。
- 独立推进模型、分镜、时间轴、工作台和质量工作流；只暂停有真实前置阻塞的任务，记录失败和恢复命令。
- 不覆盖用户修改、历史项目或 master，不强推，不上传素材到未授权服务，不提交权重、视频、缓存或凭据。
- 串行 GPU 推理用 ~/.cache/storyvision/gpu-inference.lock。不得加载残缺权重。正式部署需真实验收、备份和回滚验证。
