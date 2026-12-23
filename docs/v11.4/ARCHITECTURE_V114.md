# StoryVision V11.4 系统架构与前后端分离说明

## 1. 模块化单体与 15 领域边界

V11.4 在保持 V11.3 全部生产能力（4K 增强、断点续渲染、ControlNet、视觉资产管理、统一 GPU 锁调度、质量评估）的前提下，建立清晰的 15 领域边界与可替换 Provider 抽象（`src/storyvision/domains/contracts.py`）：

- `projects`, `sessions`, `director`, `narrative`, `storyboard`, `prompts`, `skills`, `assets`, `search`, `music`, `generation`, `editing`, `quality`, `rendering`, `workers`。
- 未来更换视频模型、生图模型、导演大模型、素材爬虫或配乐源时，只需注册新的 Provider，无需大范围重构业务代码。

## 2. 会话隔离与「重新开始」机制

- `src/storyvision/domains/sessions.py` 使用 SQLite WAL 持久化三工作台（`novel` / `materials` / `production`）各自独立的活跃 `session_id` 与递增 `epoch`。
- 点击「重新开始」调用 `POST /api/sessions/{workbench}/reset`：原子作废旧会话、关闭旧 SSE 订阅、生成新 `session_id`、清空前端草稿/分镜/时间轴/URL 查询参数、拒绝迟到旧回调（HTTP 409 / `accepted: false`），同时绝不删除历史项目。

## 3. 分层 Prompt Engine 与 23 类专业影视 Skill Registry

- `src/storyvision/skills/registry.py` 实现 23 类专业影视 Skills 动态选择、Schema 校验、安全审查（阻断密钥泄漏）与显式降级。
- `src/storyvision/prompts/engine.py` 实现 12 层导演与提示词控制体系，支持任意帧时间码检视、单帧/时间区间/镜头提示词编辑、版本 Diff、撤销/重做，并诚实标注 `control_mode`（不将前端帧规划伪造为模型原生逐帧注入）。

## 4. 前后端分离（React + TypeScript + Vite）

- 前端位于 `frontend/`（React 18 + TypeScript 5.7 + Vite 6 + Tailwind CSS + TanStack Query + Zustand + Vitest）。
- 生产构建产物输出至 `src/storyvision/api/static/dist/`，由 FastAPI 在 `/app` 统一提供服务，彻底删除“载入试拍小说”按钮（示例数据迁入 `tests/fixtures/sample_novel.json`）。

## 5. 爬虫、代理池与自动降级

- `src/storyvision/adapters/resilience.py` 实现 `ProviderRegistry`、`ProviderRouter`、`ProxyManager`（整合本机 Clash `127.0.0.1:7897` 与直连兜底）、`ProviderHealthMonitor`、`CircuitBreaker`、`RateLimiter`、`CacheManager`、`DownloadManager`（Range 断点续传）及全子系统显式降级策略。
