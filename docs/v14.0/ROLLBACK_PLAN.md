# V14.0 回滚边界

本阶段没有修改 8767 服务、正式项目数据或主工作树，不需要对正式服务执行回滚。8768 已为 Antigravity 独占保留。停止本阶段 8769 时只终止 `artifacts/v14.0/isolation-service.json` 记录且经 cwd、监听端口和进程参数核对为主线的 PID，不终止 8768 或 Tela；保留本地实验和不合格样片。

本地 `artifacts/v14.0/rollback-scoped.py` 使用基线 Git 对象在隔离副本中还原本轮源文件并校验原始 SHA-256，删除本轮新增文件；`rollback-verification.json` 是其实际运行回读。此验证不是生产环境迁移与回滚演习。远端专项分支如需撤销，使用新的 revert 提交，不重写历史、不触碰 master。

## 12 月 29 日环境集成

隔离候选为 8770 / 8771，正式 8767 保持不变。此次只在临时副本以主线第一父提交 4a28f6b 为基线逐文件还原，证据见 artifacts/v14.0/env-integration/rollback-verification.json。回滚脚本 verify-rollback.py 不接受生产目标路径。远端专项候选需要撤销时使用正常 revert，不覆盖任何用户工作树。
