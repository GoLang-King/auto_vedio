# StoryVision V11.4 部署备份与回滚预案

## 1. 部署前备份位置

部署 V11.4 前已将现有配置与持久化数据库备份至 `backups/v11.4_pre_deploy/`：
- `sessions_v114.db` / `prompts_v114.db`
- `tela-serve.service.bak`（切换 Tela 0.5.4 前自动备份原 `0.5.21` 配置与二进制 `~/.local/bin/tela.v0.5.21.bak`）

## 2. 一键回滚步骤

1. 回滚代码至 V11.3 稳定基线（不破坏历史提交）：
   ```bash
   cd /home/user/projects/pyproject/auto_vedio
   git checkout master
   ```
2. 若需回滚 Tela 二进制与服务配置：
   ```bash
   cp -a ~/.local/bin/tela.v0.5.21.bak ~/.local/bin/tela
   cp -a backups/v11.4_pre_deploy/tela-serve.service.bak ~/.config/systemd/user/tela-serve.service
   systemctl --user daemon-reload && systemctl --user restart tela-serve.service
   ```
3. 重启正式工作台并健康检查：
   ```bash
   systemctl --user restart storyvision-web.service
   curl -sf http://127.0.0.1:8767/api/tasks | head -c 200
   ```
