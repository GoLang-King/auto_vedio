# 前端管理台报告

## 1. 定位

不是展示型静态页，而是**生产控制台**：任务创建、进度、素材、成片、QC、成本全部
来自后端真实接口，页面上出现的每个文件都在磁盘上存在。

技术栈选择：复用已有 Python 管线 → FastAPI + 单文件 HTML（原生 JS，无构建步骤）。
没有引入 React/Vite：本项目没有前端工程化需求，多一层构建会拖慢迭代，
也更容易出现"演示页连不上后端"的断裂。

## 2. 后端接口

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/` | 管理台单页 |
| GET | `/api/health` | tela / image / tts / ffmpeg / LLM relay / 预算 实时自检 |
| POST | `/api/tasks` | 创建任务（故事文本 + 档位 + 画幅 + 参考模式 + 预算） |
| GET | `/api/tasks` | 任务列表（读各 workdir 的 production_report.json） |
| GET | `/api/tasks/{id}` | 详情：bible / stages / assets / qc / mix / cost / identity / resolution / performance |
| POST | `/api/tasks/{id}/retry` | **断点续跑**：同一 task_id 重跑，已完成步骤跳过 |
| GET | `/api/tasks/{id}/file/{path}` | 产物文件（带路径越界校验） |

进度来源：`tasks.db` 的 `(task_id, stage, shot_id, status)` 行，
按 stage 聚合出 `done/total/失败数`，前端画真实比例条。
不存在"假装 80%"这类假进度。

任务执行：`threading.Thread` 后台跑 `produce()`，状态写回内存字典 + 磁盘报告。
服务重启后列表与详情仍可读（读磁盘），运行中的任务会显示为上次状态。

## 3. 界面

视觉规格按要求执行：

| 项 | 值 |
|---|---|
| 风格 | Minimalism + Swiss + Documentation Landing |
| Slate | `#475569`（正文/次级文字） |
| Link Blue | `#2563EB`（主按钮/链接/进度条） |
| Background | `#F8FAFC` |
| 字体 | Noto Sans SC → 思源黑体 → 苹方 → 系统字体回退 |

版式：左侧 380px 表单/任务列表，右侧详情流；1200px 容器，1px 边框卡片，
无阴影堆叠，无圆角滥用（4–6px），字号层级 28/16/13/12。

覆盖的功能（对应需求 1–18）：

1. 项目管理 → 任务列表 + 详情
2. 创建视频任务 → 左侧表单
3. 小说/故事输入 → 大文本域
4. 视频比例与分辨率 → 画幅 + 480p/720p/1080p
5. 模型与后端选择 → 参考模式（refmod/prompt/latent）+ 采样步数
6. 角色档案管理 → 角色表（ID/姓名/服装/声音）
7. 定妆图查看 → 缩略图画廊
8. 分镜管理 → 镜头表（景别/角色/情绪/时长/音效）
9. 关键帧预览 → 画廊
10. 视频生成进度 → stage 比例条
11. 音频轨道管理 → 混音报告 + 逐条 `<audio>` 播放
12. 字幕预览 → 字幕文件下载（ASS/SRT）
13. 失败任务重试 → 「断点续跑」按钮
14. 成片预览 → `<video>` 播放器（优先取 1080p）
15. QC 报告 → 逐项 PASS/WARN/FAIL 表
16. 预算统计 → 远程/本地/GPU 秒/未知价条目
17. 任务历史 → 列表按 mtime 倒序
18. 断点续跑 → 复用 tasks.db

## 4. 启动

```bash
cd /home/user/Dev/Projects/pyproject/jianji
.venv/bin/uvicorn storyvision.api.app:app --host 127.0.0.1 --port 8090
# 或安装后：.venv/bin/storyvision-web
```

> 8080 在本机被其他服务占用，因此文档与脚本统一用 8090。

## 5. 已验证

| 检查 | 结果 |
|---|---|
| `GET /api/health` 返回 tela=true / image=tela / tts=edge / ffmpeg=true | PASS |
| `GET /` 返回 200，单页渲染 | PASS |
| `GET /api/tasks` 读磁盘任务列表 | PASS |
| 前端调用真实生产接口（见 `E2E_ACCEPTANCE.md` 的 Web 触发记录） | PASS |

## 6. 已知限制

- 单进程内存持有运行中任务句柄，多 worker 部署会让 `_jobs` 分叉；
  生产上应换成外部队列。本项目定位单机单操作者，未引入。
- 任务列表扫描 `artifacts/web` 目录，历史任务迁移需同步移动目录。
