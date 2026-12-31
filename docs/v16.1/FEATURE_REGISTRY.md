# StoryVision V16.1 全量功能保护清单（FEATURE_REGISTRY）

> 用途：每次升级必须核对以下 19 项核心能力与 V16.1 新增能力是否全部存在、可操作并通过回归测试，严禁功能静默退化。

| 编号 | 核心功能 | 前端入口 / 路由 | 后端接口 | 核心实现模块 | 回归测试与验收项 |
|---|---|---|---|---|---|
| F01 | 分页工作室（默认布局） | `/`、`/studio`、`/studio/create`（入口 A）、`/studio/media`（入口 B）、`/studio/sequel`（入口 C）、`/studio/episodes/:id/*` | `/api/v16/episodes*`、`/api/v16/series*` | `EpisodeStudio.tsx`、`v16/application.py`、`api/v16.py` | `V16Studio.test.tsx`、`V161Studio.test.tsx`、T01/T02/T03 |
| F02 | 传统三工作台（同应用布局切换） | `/novel`、`/materials`、`/production`（顶部按钮应用内零重载切换） | `/api/workbench/*`、`/api/sessions/*` | `main.tsx`、`TopBar.tsx`、`App.tsx`、`Workbenches.tsx` | `App.test.tsx`、T04 |
| F03 | 7 类统一素材中心（按类型隔离来源） | `/studio/media`、`AssetCenterV161`（视频/图片/配乐/小说原文/电影原片/音效/人物定妆） | `/api/v16/assets/catalog`、`/api/v16/assets/search`、`/api/v16/assets/import-local`、`/api/v16/assets/download-remote` | `AssetCenterV161.tsx`、`v16/asset_domain.py` | `test_v161_asset_domain.py`、`V161Studio.test.tsx`、T05/T06/T07/T08/T09 |
| F04 | AI 自动剪辑 | `/materials` | `/api/workbench/{pid}/edit-sources`、`/api/workbench/{pid}/source-analysis` | `Workbenches.tsx`、`api/workbench_runtime.py`、`core/pipeline/material_edit.py` | `App.test.tsx`、`tests/test_workbench*`、T19 |
| F05 | 素材驱动影视生产 | `/production`、`/studio/media` | `/api/workbench/{pid}/visual-assets`、`/api/v16/extract`、`/api/v16/episodes/{id}/bind-asset` | `Workbenches.tsx`、`MediaFinder.tsx`、`v16/sourcing_extraction.py` | `tests/test_v16*`、T19/T20 |
| F06 | 小说生成视频与小说拆章分析 | `/novel`、`/studio/create`、`/studio/media`（小说原文） | `/api/v16/assets/novel/paste`、`/api/v16/assets/novel/{id}/analyze`、`/api/v12/director/plan` | `v16/asset_domain.py`、`Workbenches.tsx`、`EpisodeStudio.tsx` | `test_v161_asset_domain.py`、T08/T12 |
| F07 | 参考视频反向分镜 | `/materials`、`AssetSidebar`「视觉分析 / 视频反向分镜」、`/studio/references` | `/api/references/from-url`、`/api/references/{rid}`、`/api/v12/reference-templates` | `AssetSidebar.tsx`、`api/studio.py`、`core/director/vision_stage.py` | `tests/test_v12*`、T11/T19 |
| F08 | 指定人物镜头检索 | `/studio/media`（电影原片 tab）、`/materials`（按人物找镜头） | `/api/v16/assets/movie/{id}/index`、`/api/v16/assets/movie/{id}/find-character`、`/api/workbench/{pid}/source-analysis` | `v16/asset_domain.py`、`visual_quality/identity_sface.py` | `test_v161_asset_domain.py`、T09/T10 |
| F09 | 视频预览与零副作用纯下载 | `/studio/media`（视频素材 tab） | `/api/v16/search`、`/api/v16/preview-stream`、`/api/v16/downloads*` | `MediaFinder.tsx`、`v16/media_service.py`、`v16/sourcing_extraction.py` | `V16Studio.test.tsx`、T02/T06 |
| F10 | 人物定妆照管理与审批 | `/studio/episodes/:id/review`、`/studio/media`（人物定妆 tab） | `/api/v16/episodes/{id}/approvals`、`/api/v16/episodes/{id}/cards/swap`、`/api/v16/assets/image/{id}/process` | `EpisodeStudio.tsx`、`v16/application.py`、`v16/asset_domain.py` | `test_v161_asset_domain.py`、T19/T20 |
| F11 | 跨镜头角色一致性 | 四卡审批锁版本 + 续集继承 + SFace 0.363 核验 | `/api/v16/episodes`（`parent_episode_id`）、`/api/v16/series/{id}` | `v16/application.py`、`visual_quality/identity_sface.py` | T03/T10/T20 |
| F12 | 分镜提示词编辑 | `/studio/episodes/:id/storyboard`、`PromptInspector` | `/api/v16/episodes/{id}/edit`、`/api/prompts/{pid}` | `EpisodeStudio.tsx`、`PromptInspector.tsx`、`prompts/engine.py` | `tests/test_prompts*`、T19 |
| F13 | 每帧提示词追溯 | `PromptInspector`、`TimelineDock` | `/api/prompts/{pid}`、`/api/prompts/{pid}/frame/{idx}` | `prompts/engine.py`、`PromptInspector.tsx` | `tests/test_v114*`、T19 |
| F14 | 普通话情绪配音（默认关 BGM/怪音/方言） | `/studio/episodes/:id/review`（声音卡）、`/studio/media`（配乐/音效） | `/api/v16/episodes/{id}/run`、`/api/v16/assets/audio/{id}/edit` | `v16/clock_lipsync.py`、`v16/application.py`（`STORYVISION_AUTO_EFFECTS=0`） | `test_v161_asset_domain.py`、T07/T20 |
| F15 | 口型同步与独立 MP4 核验 | `/studio/episodes/:id/storyboard` | `/api/v16/episodes/{id}/lipsync-eval` | `v16/clock_lipsync.py` | `tests/test_v16*`、T20 |
| F16 | 时间线编辑 | `/studio/episodes/:id/timeline`、`TimelineDock` | `/api/v16/episodes/{id}/insert-pause`、`/api/workbench/{pid}/timeline` | `TimelineDock.tsx`、`EpisodeStudio.tsx` | T19 |
| F17 | 局部镜头重新生成 | `/studio/episodes/:id/storyboard` & `workflow`、`PromptInspector` | `/api/v16/episodes/{id}/run`（`target_node_id`）、`/api/workbench/{pid}/render` | `v16/dag_engine.py`、`v16/application.py` | `tests/test_v16*`、T19 |
| F18 | 历史批量删除与恢复 | `HistoryBin`（分页工作室左栏 + 传统工作台历史页） | `/api/v16/history-bin/{scope}` | `HistoryBin.tsx`、`v16/media_service.py` | `tests/test_v16*`、T18 |
| F19 | 项目保存、续作与成片导出 | `/studio/sequel`、`/studio/episodes/:id/timeline` | `/api/v16/episodes/{id}/media/{name}`、`/api/v15/drafts` | `EpisodeStudio.tsx`、`v16/application.py` | T03/T20 |
| F20 | 永久模型路由与 GPU 空闲卸载守护 | 工作室右侧详情栏「系统健康与 GPU 显存守护」 | `/api/v16/system/health`、`/api/v16/gpu/status`、`/api/v16/gpu/unload` | `core/gpu_watchdog.py`、`core/director/opencode_director.py` | `test_v161_asset_domain.py`、T11–T16 |
