# 恢复入口

证据根目录为当前 Codex 工作区 outputs/v11.4-resume。环境、项目和基线见 REQUIREMENTS.md。
- 下载：从当前 Codex 工作区运行 FETCH_SECONDS=300 bash outputs/v11.4/fetch-verified.sh；保留 .part，验证脚本 outputs/v11.4/check-candidate.sh。不同时启动同一目标；保存日志、PID 和退出码。
- 分镜：storyvision storyboard VIDEO --level high --out DIR；视觉复核后加 --reviewed-csv CSV。XLSX 用 storyboard 可选依赖，本轮使用隔离 openpyxl target。
- 待办：导演和可编辑时间轴接入、三工作台浏览器端到端、60 秒和 4K、Ref2VA 实测、新旧 A/B、正式部署。按 TASKS.json 恢复未验收任务，不因下载超时跳过独立工作。

可同时续传 Tela 安装包及三组权重：运行 outputs/v11.4-resume/resume-downloads.sh。当前脚本默认三个有界尝试（每次 180 秒，5/10 秒指数退避），使用 series.lock 避免重复任务。先读 download-current.log 的父子 PID 与终止行；结束后从现有 .part 继续。retry.log 保留前一轮实际失败。勿同时另跑单独的 fetch-verified.sh。
