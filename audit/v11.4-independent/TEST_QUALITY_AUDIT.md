# 测试真实性审计


本轮 `.venv/bin/pytest -q` 得到 392 passed，5 warnings，exit 0。`frontend` TypeScript 检查 exit 0，Vitest 3 passed，Vite 6.4.6 build exit 0。原始日志见 `evidence/logs/pytest.txt`、`evidence/logs/frontend.txt`。

本轮未逐条抽查新增 111 项的断言质量或审查所有 mock/异常吞没，也未启动浏览器业务 E2E。测试结果只表明当前自动测试命令通过，不能替代业务验收。
