# 架构审计


当前是混合迁移状态。存在 React/Vite 根工作台以及 FastAPI API，同时旧 `src/storyvision/api/static/studio.js` 仍有 1643 行。`core/pipeline/production.py` 1678 行，`adapters/crawlers/movies.py` 2051 行。模块目录和 contracts.py 不能单独证明领域边界已落实。

本轮只确认 `npm build` 和 Python 全套测试通过，未绘制运行时依赖图，也未实施 provider/skill/质量评估适配器替换实验。长期维护性尚无法通过。建议把超大流程拆为受测试的应用服务和策略组件，后续以变更影响文件数实测可扩展性。
