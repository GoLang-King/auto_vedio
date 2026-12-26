# V12.1 Antigravity 接管审计

审计时间：2026-12-26T16:53:14+08:00（Asia/Shanghai）
基线提交：`50f5a228ac8c286c4bda782932bf12d5250b2f8b`
当前分支：`develop`。`master` 未修改。

## 接管结果

- 工作区的 Antigravity 未提交改动已保留，没有执行 `git reset --hard`、`git clean -fd` 或覆盖式重构。
- Tela 健康接口返回版本 `0.5.21`，GPU 为 `RTX 4060 Laptop GPU`，实际加载 Ref2VA INT4 与 Pika Flex Ref2VA LoRA。
- YuNet 与 SFace ONNX 文件存在并通过大小、SHA-256 读取核验。
- `artifacts/v12.1/experiments/` 保存 A1、A2、A3、B1 的视频、prompt manifest 和自动审片报告。
- `artifacts/v12.1/smoke_audio/` 保存中文 TTS、对白、环境音、拟音、配乐、字幕、多轨 stem 与非静音 AAC 验收。

## 关键技术判断

A1/A2/A3/B1 的视频请求都明确记录 `control_granularity=shot`。`<Picture 1>` 和 `<Picture 2>` 文字被送入 prompt，但并不证明底层支持逐帧控制。

A3 文件名和报告写着 `steps8`，但其实际请求 manifest 的 `request.steps` 是 6，服务 profile 也固定为 6。A3 不能作为 6 steps 对 8 steps 的有效对照，已列为阻塞项，不能在验收中宣称高步数胜出。

A1、A2、A3、B1 的 `audio` 请求参数为 `none`，它们是视觉控制变量实验，不是最终交付片。声音 smoke 已验证 TTS、字幕、环境音、拟音、程序配乐和混音，但尚未自动合入五部 V12.1 长片。

## 回归状态

初次全量回归为 441 passed、1 failed。失败原因是新增 `creek` 分类将“瀑布水声”额外列入 SFX，改变了既有连续环境音计划。已加入兼容守卫，让 creek/ocean/train 等连续环境配方留在 ambience bus。针对测试已通过，完整回归、前端测试、TypeScript/Vite 构建和 compileall 已执行并通过。

## 未完成门禁

- 五部 15–90 秒 V12.1 先导/最终成片及逐镜人工审片。
- 人物身份修复前后 A/B 真实视频的有效身份提升。当前 A1/A2/A3 SFace 参考相似度分别为 0.0774、0.1074、0.1074，均低于 0.363。
- 当前会话的 Chrome 控制面不可用，无法重复执行 8768 浏览器交互。8768 HTTP 隔离冒烟已验证三个工作台项目列表和 V12.1 策略接口均返回 200。
- 8767 部署、回滚验证和 GitHub 原子推送。

完整任务账本见 [`TASK_LEDGER.json`](TASK_LEDGER.json)。
