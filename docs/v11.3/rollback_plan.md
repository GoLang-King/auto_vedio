# StoryVision V11.3 部署与安全回滚预案

## 1. 稳定回滚基准

- **V11.2 稳定提交（master）**：`0e3666fccc6264b89be35f52af21a8660181d9e0`
- **V11.2 开发提交（develop 基线）**：`907ff425db07096033ab923e0fea5f0b3108240a`
- **正式服务**：`storyvision-web.service`（`http://127.0.0.1:8767`）

## 2. 安全回滚步骤（零数据破坏）

如部署后发现严重异常，执行以下非破坏性步骤恢复至 V11.2 稳定版本：

```bash
cd /home/user/projects/pyproject/auto_vedio
# 1. 创建保护性标签保留现场
git tag -f backup-v11.3-rollback-$(date +%Y%m%d%H%M) HEAD
# 2. 安全切回稳定基线（不删除用户 artifacts/ 与数据库）
git checkout 0e3666fccc6264b89be35f52af21a8660181d9e0
# 3. 重启正式工作台服务并核验健康
systemctl --user restart storyvision-web.service
sleep 2
curl -fsS http://127.0.0.1:8767/api/visual-quality/status
```

## 3. 模型与用户数据保护

- 新增 SDXL ControlNet 权重位于 `/home/user/projects/pyproject/comfy/ComfyUI/models/controlnet/controlnet-canny-sdxl-1.0-small.safetensors`，回滚代码不影响既有 Tela/ComfyUI 推理。
- 历史项目目录 `artifacts/web/` 与 `visual_assets_registry.json` 均采用向后兼容 JSON 格式，回滚后历史项目仍可正常打开与导出。
