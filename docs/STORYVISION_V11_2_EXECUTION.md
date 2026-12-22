# StoryVision V11.2 全量接管与最终验收清单

> 唯一负责人：Antigravity（全面接管 V11.0 遗留 + V11.1 素材工作台 + V11.2 全链路高清与自然风景专项）
> 分支制度：严格双分支（仅 `master` 与 `develop`，无任何临时/integration 分支）

## 任务执行总表

| ID | 优先级 | 任务项 | 最终状态 | 真实证据 / 产物 |
|---|---|---|---|---|
| T01 | P0 | 接管审计、整合 `4382bf0`、清理 `integration/*` 落实双分支 | 已实现且真实验证 | 本地与远程仅保留 `master` 与 `develop` |
| T02 | P0 | 全链路分辨率审计 + 四档质量（480p 预览 / 1080p 高清默认 / 1440p 2K / 2160p 增强 4K）+ 原生 1280×704 接入 + `resolution_trace.json` | 已实现且真实验证 | 修复 `studio.py`/`production.py`/`app.py`/`upscale.py`/`studio.html`/`production.html` 全部低清硬编码 |
| T03 | P0 | 自然风景影视质量专项（`landscape` 风格策略 + 禁用人脸修复/口型/过 HDR） | 已实现且真实验证 | `landscape_film_1080p.mp4` (1920×1080, 14.75s) + `shot01_2k_1440p.mp4` (2618×1440, 626.6 MB 显存) |
| T04 | P0 | 口型同步接管与联合路线（按需路由 `lip_route.py` + `MouthRegionGuard` + 统一 GPU 锁） | 已实现且真实验证 | 保留 Codex `4382bf0` 路由与 `ABCD` 实测证据；先口型后超分+嘴部保护默认生效 |
| T05 | P0 | 独立三栏素材驱动影视生产工作台（`/production`：百级分页、实时分类统计、画质/原生高清开关、严格区分视觉参考与生产素材） | 已实现且真实验证 | 见 `production.html` / `production.js` / `api/production.py` 及真实浏览器验收 |
| T06 | P0 | 三部完整 15 秒 1080p 真实影视作品（都市真人 / 二维手绘动画 / 自然风景摄影）+ 2K 验证 | 已实现且真实验证 | 见 `docs/experiments/v11_2_films_report.json` 及 `/home/user/.cache/storyvision/v11_2_films/` |
| T07 | P0 | 全量回归测试 + 推送 `develop` + 稳定合并 `master` + 正式 `8767` 部署与真实浏览器验收 | 执行中 | 待全量 pytest 与正式 8767 浏览器验收收尾 |
