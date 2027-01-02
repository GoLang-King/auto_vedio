# StoryVision Vue 前端交接

基线为 develop 的 232f39c。此目录是可独立验证的 Vue 迁移分支。正式入口仍为 8767。本次不更换 React 构建产物，不改后端、模型、服务配置或生产数据。请勿用此目录的 dist 覆盖生产目录。

## 本地启动

使用项目已有 Python 环境，在仓库根目录按主 README 启动后端。已有 8767 服务时直接复用。确认 FFmpeg、ffprobe 可执行。使用 Node 22 和 npm。

```bash
cd frontend-vue
npm ci
npm run dev
```

访问 http://127.0.0.1:5173/ 。本地 Vite 将 /api 转给 http://127.0.0.1:8767 。若使用隔离端口，可执行 `VITE_LEGACY_ORIGIN=http://127.0.0.1:8877 npm run dev`。只连接受信任的本地服务。刷新前保存时间线。开发服务不会隔离后端写操作，测试请用新项目和授权素材。

## 接手时先走一遍智能剪辑

1. 进入 /materials，通过顶栏创建新会话或使用空白浏览器。不要在历史作品中试写。
2. 左栏选直接剪辑素材，核实授权，上传三个可区分的短视频。纯色占位视频可能被质量检查拦截。
3. 点击将已采用素材编排至时间轴。将第三个片段前移两次。三个片段入点均为 0，出点分别为 1、2、3 秒。保存时间线。
4. 选择 1080p 标准，点击导出已保存版。完成后下载成片。标准模式使用 Lanczos，AI 增强需要独立的推理依赖和权重。
5. 从历史列表重新打开项目复查顺序和裁剪。关闭 Vite 即可回到原界面，已写入后端的项目仍然存在。

## 代码导航

| 入口 | 实现与边界 |
|---|---|
| 首页、剧集、项目、素材库 | src/views 与 src/api/v16.ts。首页剧集引用已提取资产，创建后按用途绑定。同用途只保留一个。新剧集已创建但绑定失败时，在当前页重试，刷新后请先查项目列表 |
| /novel、/production、/materials | src/views/workbench。共用 src/features/editor。高级功能从更多菜单回原版 |
| 素材、参考、场景 | src/features/materials 和 references。上传、绑定是两个请求，失败时先检查项目已有素材 |
| 状态 | src/features/workbench 与 sessions。标题同步不表示小说正文已上传。正文草稿保存在该浏览器来源的 localStorage，不提供跨设备同步。共享设备请注意本地隐私 |
| 时间线与导出 | EditorTimelineDock、EditorLayout 及 src/api/workbench.ts。后端见 src/storyvision/api/workbench_runtime.py。保存读取 edit，导出轮询 jobs，结果取 download_url 或 preview_url |

## 回归与已知边界

执行 npm run typecheck、npm test、npm run build。tests/isolation.spec.ts 覆盖空项目继承旧正文与迟到保存覆盖另一工作台。构建通过不表示模型链路通过。

后续优先验证多标签并发、重复保存、异常中断后恢复、音轨混合、逐帧提示词和审片发布。切换前先保存编辑，后台任务请返回原项目确认。长篇导演、生成模型、网络素材平台和剧集绑定未在本次隔离环境完成全链路验证。上游 V16.1 的七类素材能力仍以正式版为准。生产切换前需独立验收旧链接、媒体 Range 请求、授权、真实模型和回滚。

## 本次交付实测

在独立 FastAPI 服务和无头 Chromium 中，从空白智能剪辑项目上传三段各 4 秒的动态测试视频。通过界面编排、调整顺序、裁剪、保存、标准导出并下载。ffprobe 读取 H.264 1920×1080 视频轨 6.000 秒，AAC 轨约 6.029 秒。0.5、1.5、3.5 秒抽帧依次为 C、A、B。自动化单元测试 15 项通过。此次未把真实模型推理或跨设备恢复计入通过项。
