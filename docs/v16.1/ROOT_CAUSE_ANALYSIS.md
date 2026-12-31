# StoryVision V16.1 根因审计报告（ROOT_CAUSE_ANALYSIS）

> 审计时间：2026-12-31 · 基准提交：`develop@2bccc82` · 实机目标：`http://127.0.0.1:8767`
> 复现证据：`docs/v16.1/evidence/before_repro.json`、`before_01_home.png`、`before_02_studio_media.png`、`before_03_classic_music_bug.png`

---

## 一、P0 问题一：分页工作室入口 A（说个故事）与入口 C（续做上集）点击无响应

### 1.1 真实 Chrome 复现结果
使用本机 `/usr/bin/google-chrome` 实测 `http://127.0.0.1:8767/`：
- 点击入口 A「说个故事」：DOM 元素为静态 `<div>`（`onclick: false`, `role: null`），URL 保持 `http://127.0.0.1:8767/`，焦点保持 `BODY`，页面无任何跳转、切换或焦点聚焦。
- 点击入口 C「续做上集」：DOM 元素同样为静态 `<div>`（`onclick: false`, `role: null`），卡片本身点击无任何反应；即使历史列表非空并操作内置 `<select>`，也仅修改 `parentEpisodeId` 状态，既不进入续作工作区视图，也不高亮展示继承的角色/声线摘要或聚焦续集输入区。
- 点击入口 B「只找素材或下载 →」：该卡片为 `<button data-testid="home-media-only-card" onClick={() => navigate("/studio/media")}>`，可正常跳转至 `/studio/media`。

### 1.2 十二项逐项排查清单

| # | 排查项 | 实测结论 | 定位代码 |
|---|---|---|---|
| 1 | 点击事件是否绑定 | **根因确认**：入口 A 与入口 C 为无 `onClick` 的静态 `<div>` | `frontend/src/components/EpisodeStudio.tsx:325-365` |
| 2 | 路由是否注册 | **缺失**：`parseRoute()` 仅识别 `home/media/review/storyboard/timeline/workflow`，未区分 `/studio/create`（入口 A）与 `/studio/sequel`（入口 C） | `EpisodeStudio.tsx:25-37` |
| 3 | 路由跳转参数是否正确 | 未传递 `mode` / `parent` 查询参数，导致无法区隔新剧与续作流程 | `EpisodeStudio.tsx:47-54` |
| 4 | 页面组件是否成功挂载 | 仅在 `home` 页面堆积表单，未拆分独立可进入的创作/续作步骤页或清晰交互态 | `EpisodeStudio.tsx:322-450` |
| 5 | React 状态是否正确更新 | 入口 A/C 未触发任何状态更新或 `storyInput` 聚焦 | `EpisodeStudio.tsx:325-365` |
| 6 | 是否存在 JavaScript 异常 | 控制台无未捕获 JS 异常，但存在 1 个静态资源 404（`favicon.ico` 或未就绪资源） | `before_repro.json` |
| 7 | 是否存在透明遮罩拦截点击 | 无透明遮罩拦截，事件直接落到无监听器的 `<div>` | Chrome DOM 审计 |
| 8 | 是否存在后端 API 404/422/500 | `/api/v16/episodes`、`/api/v16/series`、`/api/v16/enhancers` 均返回 200 | live `8767` |
| 9 | 是否存在新旧工作台状态不兼容 | `main.tsx` 将 `/` 与 `/materials` 割裂为两棵独立组件树，使用 `<a href>` 硬刷新而非应用内统一布局切换 | `frontend/src/main.tsx:14-23` |
| 10 | 是否存在旧组件被移除但入口保留 | `EpisodeStudio` 与 `AssetSidebar` 在 V16 演进中分别演化，未共享统一素材中心状态 | `EpisodeStudio.tsx`, `AssetSidebar.tsx` |
| 11 | 页面刷新后路由及项目状态是否恢复 | 入口 A/C 因无 URL 路由和持久化草稿状态，刷新即丢失操作模式和选中上集 | `EpisodeStudio.tsx:40-66` |
| 12 | 前端生产构建是否与运行版本一致 | `frontend/dist` 与 `2bccc82` 一致，问题确由源码缺陷引起 | `git status` + live build |

### 1.3 修复方案
1. 将入口 A、B、C 全部改为语义化可交互按钮/卡片，并注册真实 URL 路由：
   - 入口 A「说个故事」→ `/studio/create`（进入独立新剧创作工作区，自动聚焦故事输入区、持久化草稿，支持刷新/后退/前进状态恢复）。
   - 入口 B「只找素材或下载」→ `/studio/media`（进入按 7 大素材类型分治的统一素材中心）。
   - 入口 C「续做上集」→ `/studio/sequel`（进入独立续集工作区，列出所有可续作剧集卡片、一键继承锁定角色与声线、展示继承摘要并自动聚焦续集故事输入，支持 URL `?parent=<episode_id>` 刷新恢复）。
2. 为 `RootRouter` 建立应用内统一布局切换（分页工作室 ↔ 传统三工作台），共享同一 React 上下文与统一素材中心、项目状态和历史回收站，不再依赖硬刷新割裂。

---

## 二、P0 问题二：素材中心业务分类严重错乱（配乐/小说/电影全显示三视频平台）

### 2.1 真实代码与 Chrome 复现证据
1. **传统工作台 `AssetSidebar.tsx:17`**：
   ```ts
   const options: Record<string,string[][]> = {video:platforms, reference:platforms, music:platforms};
   ```
   `platforms` 硬编码为 `[["douyin","抖音"],["bilibili","B站"],["youtube","YouTube"]]`，导致点击「配乐」标签时界面直接渲染抖音、B站、YouTube 复选框（详见 `before_03_classic_music_bug.png`）。
2. **分页工作室 `MediaFinder.tsx:92,129` 与 `api/v16.py:505-536`**：
   - `api/v16.py` 将 `/api/v16/sources` 和 `/api/v16/search` 硬编码限制在 `SITES = {"douyin", "bilibili", "youtube"}`。
   - `MediaFinder.tsx` 仅提供「生产素材 / 视觉参考」两个入口，完全缺少「视频素材 / 图片素材 / 配乐 / 小说原文 / 电影原片 / 音效 / 人物定妆」七大 `AssetType` 领域建模与能力发现。
   - 仓库内实际已存在 `adapters/crawlers/music.py`、`adapters/crawlers/novels.py`、`adapters/crawlers/movies.py`，但被新的 V16 前端与 `/api/v16/sources` 彻底旁路。

### 2.2 修复方案
建立独立素材领域层 `src/storyvision/v16/asset_domain.py`：
- 统一实体与注册架构：`AssetType`（7 类）、`Asset`、`AssetProvider`、`ProviderRegistry`、`SearchService`、`DownloadService`、`PreviewService`、`ExtractionService`、`AssetRepository`。
- 每个 Provider 显式声明 `asset_types`、`can_search`、`can_preview`、`can_download`、`requires_auth`、`license_note`、`post_actions`。
- 视频素材仅保留抖音、B站、YouTube 与本地视频导入（绝不重新塞回已移除的 6 个通用图库）。
- 前端统一素材中心组件完全按后端 `/api/v16/assets/catalog` 返回的能力动态渲染七类专属业务界面，彻底消除跨业务错用组件。

---

## 三、P0 问题三：开机自启、模型路由与 GPU 空闲卸载缺口

1. **systemd 自启现状**：用户级 `linger=yes` 已开启，`storyvision-web.service`、`tela-serve.service`、`storyvision-llm-relay.service`、`opencode-proxy.service` 均已 `enabled + active`；但 `storyvision-web.service` 尚未包含防重复进程锁与启动健康检查校验，且缺少 Tela 显存空闲自动卸载看门狗。
2. **模型路由**：`opencode_director.py` 已禁用静默回退，但 `v16/vault.py:115-116` 仍错误标示 `fallback: local_qwen` / `degraded_to_local_qwen`，需修正为显式不可用报错语义并对外暴露 `/api/v16/system/health` 健康检查接口。
3. **音频默认项**：`application.py:1159` 已将 `STORYVISION_AUTO_EFFECTS` 默认关闭，需在全链路确认自动 BGM、怪声音效与方言配音默认关闭，仅在用户主动启用时生效。
