# Toonflow 本地体验基线

> StoryVision 的对照基线：同一批小说短片需求，Toonflow 走「角色资产 + 分镜 + 预演 + 按镜头生成」的一体化工作台，StoryVision 走「本地优先 + 镜头级返工 + 预算控制」。本节记录本机部署事实，便于随时横向对比。

## 部署事实（2026-12-15 实测）

| 项 | 值 |
|---|---|
| 来源 | `HBAI-Ltd/Toonflow-app` release `v2.0.12`，资产 `stable-linux-x64-toonflow.tar.zst`（93,669,904 字节） |
| 许可 | MIT |
| Stars | 24,476（2026-12-15 GitHub API 查证） |
| 技术栈 | TypeScript + Electrobun 2.0.7 + bun 1.4.5（自带运行时，无需系统 Node） |
| 安装路径 | `/home/user/Dev/Projects/Toonflow/app/toonflow/` |
| 隔离方式 | 解压到独立目录，**不依赖任何项目 venv / node_modules**，与 `jianji/.venv` 完全隔离 |
| 启动脚本 | `/home/user/Dev/Projects/Toonflow/start-toonflow.sh` |
| 日志 | `/tmp/toonflow.log` |

## 启动与验证

```bash
/home/user/Dev/Projects/Toonflow/start-toonflow.sh
```

实测输出：

```
Toonflow 已启动，日志：/tmp/toonflow.log
PID=2478879
桌面服务端口：http://127.0.0.1:32785
```

验证证据：

- X11 窗口已创建：`xdotool search --name "Toonflow"` 返回窗口 ID `6295426`、`132120579`
- 三个本地端口在听（均为 bun 进程持有）：
  - `127.0.0.1:32785` — 桌面服务（HTTP，端口每次启动随机）
  - `127.0.0.1:50000` — WebSocket（无 `Sec-WebSocket-Key` 时返回 `400 Bad Request`，服务存活）
  - `127.0.0.1:10588` — 内部通道

关闭：

```bash
pkill -f "toonflow/bin"
```

## 内置能力清单（从包内 skills/ 与 tools/ 实测提取）

`Resources/app/skills/` 下四套工作流：

| Skill | 用途 |
|---|---|
| `v118workflow` | 主工作流：剧本 → 分镜表 → 分镜图 → 资产 → 导演计划 → 视频生产（含 `narrativeGenres` / `visualStyles` / `assetDesign` / `shotCraft` / `videoPromptCraft` / `scriptCraft` 等知识库） |
| `workflow` | 通用工作流编排（含 `actingAndMovement` 等表演与调度方法） |
| `canvas` | 画布操作与视频生产参考 |

`Resources/app/tools/` 下十四个工具：`canvas` / `browser` / `webSearch` / `webFetch` / `workspace` / `assetOperator` / `sandbox` / `ffmpeg` / `askUser` / `skillOperator` / `pluginDeveloper` / `trumanMap`。

`Resources/app/nodes/` 下节点类型：`textNode` / `imageNode` / `videoNode` / `audioNode` / `imageGenerationNode` / `videoGenerationNode` / `audioGenerationNode` / `trumanMap`。

## 与 StoryVision 的能力对照

| 维度 | Toonflow | StoryVision |
|---|---|---|
| 定位 | 一体化 AI 短剧工作台 | 本地优先的小说短片管线 |
| 分镜 | 工作台内可视化编辑 | LLM 出 ShotCard JSON，落 SQLite |
| 视频生成 | 节点式（imageGeneration / videoGeneration 节点） | 插件化后端（tela / wan），镜头级独立任务 |
| 返工粒度 | 按节点重跑 | 按镜头卡重跑，只重做受影响时间线 |
| 成本控制 | 未见预算模块 | `BudgetGuard`：每镜重试上限 + 每章成本上限，超限发事件 |
| 成片验收 | 未见技术 QC | `technical_check`：黑帧 / 静音 / 音视频流规格 |
| 运行时 | 自带 bun，GUI 桌面应用 | Python CLI，无 GUI |
| 模型接入 | 内置节点，需自行配置 | `storyvision.yaml` 统一配 LLM / 视频后端 |

## 结论

Toonflow 作为体验基线可用：GUI 完整、内置分镜与资产工作流、开箱即跑。但它不解决 StoryVision 的两个核心命题——**镜头级返工**与**预算控制**，因此保留为对照参考，不作为主链路依赖。