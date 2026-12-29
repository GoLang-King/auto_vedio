# V14.1 隔离回滚

正式 8767、V14.0 候选和 Antigravity 工作目录未被修改。此次代码在 storyvision/v14.1-cinema 专项分支。脚本 artifacts/v14.1/rollback.py 使用 Git 基线树在临时副本叠加本轮更改，再还原并逐文件验证 SHA-256；不写入正式目录。远端需要撤销时使用新增 revert 提交。
