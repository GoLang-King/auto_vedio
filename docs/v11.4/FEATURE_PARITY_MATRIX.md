# V11.4 功能对照与本轮验收矩阵

- 验收时间：2026-12-24T16:34:10+08:00
- develop HEAD：`d215ca608c94af70bb61239cba770971f772ace3`
- 正式服务：`http://127.0.0.1:8767` 未修改
- 浏览器复测服务：`http://127.0.0.1:8768`，加载工作区构建产物

| 旧版核心能力 | 旧版入口/API | V11.4 当前状态 | 本轮证据 |
|---|---|---|---|
| 小说全文导演分镜 | `/api/studio`, `studio.js` | 已迁移至 `/api/workbench/{pid}/director`，动态分镜由 `make_plan` 生成 | Chrome 小说工作台显示“调用真实导演模型生成分镜”，后端回归通过 |
| 生产素材搜索 | `/api/material-sources/platform-search`, `/api/resilience/search` | Openverse/Wikimedia 图片真实返回，来源、授权、预览入口保留 | Chrome `纸灯笼` 返回 8 个图片结果 |
| 视觉参考搜索 | `/api/crawler/references/search`, `/api/references/from-url` | B站/抖音独立来源选择，搜索结果不直接进入时间线，B站无直链时用官方播放器嵌入 | Chrome `雨夜电影镜头` 返回 B站结果，官方播放器 iframe 可见 |
| 配乐搜索 | `/api/crawler/music/search`, `/api/crawler/music/download` | 开放音乐可返回试听地址，QQ 等平台保留详情页且无试听时禁用试听/采用 | Chrome 中文 `雨天钢琴` 返回开放音乐并可播放，QQ API 返回歌曲但 `preview_url` 为空 |
| 资产采用与绑定 | `/api/materials`, `/api/media-bins` | 新资产库支持用途、对象、取消采用、历史版本 | UI 提供用途/绑定对象/下载/取消采用入口，尚未把平台受限素材伪装成可下载 |
| 视觉参考反向分镜 | `/api/references/*` | 已保留重分析、报告、继承维度与导演链路 | UI 显示继承维度与“参考视频不会自动加入剪辑” |
| 多轨时间轴与提示词 | V11.3 studio/production 页面 | 新时间轴支持镜头、关键帧、视频、提示词、音乐轨及版本选择 | Chrome 三工作台均显示独立时间轴与提示词检查器 |
| 真实生成 | Tela/Ref2VA 生产后端 | 正式接口不再用 `testsrc2` 或占位帧成功返回，Provider 失败即失败 | `novel2video.py` 已移除占位渲染，45 项管线测试通过 |
| 成片导出 | `/api/prompts/{project_id}/export` | 依据正式选择、入出点和音轨导出，缺有效镜头拒绝导出 | `workbench_runtime.py` 质量门禁与全量测试通过 |

## 本轮判定

- 搜索链路：通过（图片、中文音乐、B站视觉参考均有真实返回）。
- 主 Provider 空结果：通过明确空结果记录，未伪造结果。
- 旧版完整功能等价迁移：未完成全量判定。
- 三工作台完整生成到最终成片：未完成。当前环境未执行真实 GPU 视频推理，因此不能声称已生成三部真实成片。
