# StoryVision V12.0 回滚预案

1. **代码回滚至 V11.4 基线（保留提交历史）**：
   ```bash
   cd /home/user/projects/pyproject/auto_vedio
   git checkout 70957b3e918842500781311989dfef95c5f11f93
   ```
2. **Tela 服务回滚至旧 FL2VA + Pi-H3 1.5 配置**：
   ```bash
   cp -a backups/v11.4_pre_deploy/tela-serve.service.bak ~/.config/systemd/user/tela-serve.service
   systemctl --user daemon-reload && systemctl --user restart tela-serve.service
   ```
3. **重启正式 8767 服务并健康检查**：
   ```bash
   systemctl --user restart storyvision-web.service
   curl -sf http://127.0.0.1:8767/api/inference/status | head -c 200
   ```
