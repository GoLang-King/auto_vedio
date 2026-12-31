# StoryVision V16.0 持久化执行台账（PROGRESS.md）

> 候选开发分支：`storyvision/v16-agent-studio`（隔离目录 `/home/user/projects/pyproject/auto_vedio_v16`，隔离测试端口 `http://127.0.0.1:8768`）  
> 正式基线保护：`/home/user/projects/pyproject/auto_vedio`（`127.0.0.1:8767`）、`develop`、`master` 全程未改动。  
> 最后更新：`2026-12-31 14:30 +08:00`

## 一、断点恢复现场核查（2026-12-31）

| 检查项 | 实际核查结果 |
|---|---|
| 隔离服务 `8768` | 运行中（PID `478818`，`task-2449`），`/api/v16/version` 正常响应 `V16.0` |
| 正式服务 `8767` | 运行中（PID `250294`），完全未触碰 |
| `task-2458` (写实 CGI 双集) | **已完成 (`exit 0`, 55m35s)**，无僵死进程，GPU 现已空闲（Tela 缓存待命） |
| 远端分支 `origin/storyvision/v16-agent-studio` | 上次推送 `98e4500`，本地领先 2 个已提交 commit (`3a99bcc`, `0789117`) + 5 个实测修复文件待提交推送 |
| 失败子代理 `2f93e0b6` | 上轮因 `flash` 模型个人额度耗尽 (HTTP 429) 中止，改由本机 `/usr/bin/google-chrome` + Playwright 空白资料目录直连验收（含 Trace + 录屏 + 截图，不消耗额外浏览器代理额度） |

## 二、01–11 逐项真实证据状态表

| 编号 | 模块 | 当前状态 | 真实产出与实测数据 | 待补齐项 |
|---|---|---|---|---|
| 01 | 导演意图落画面与反例 | 实产已完成，待 Chrome 截图归档 | `artifacts/v16/production_2d/ce_1a_phone_8760_closeup.mp4/png`、`ce_1b_paper_pickup_slip_closeup.mp4/png`（0 手机元素）、`ce_1c_speaker_swap_A_to_B.mp4/png`、`ce_1d_subtitle_color_only.mp4`（17 节点命中缓存，0 TTS/渲染增量） | 补 Chrome 因果分镜截图并汇入 `evidence.json` |
| 02 | 统一时钟与口型同步门禁 | 双系列实测完成，待归档 | 2D `+500ms` 停顿门禁通过（`med=1.0f, p95=3.2f, lag=0, wrong_spk=0`），2D `±6f` 负例精确检出 `-6f / +6f`；CGI EP01 `lag=0, wrong_spk=0`，CGI `±6f` 负例均正确拒绝，CGI `+500ms` 停顿片 `25.917s` 已导出 | 补 Chrome 嘴部/分镜核验截图并汇入 `evidence.json`（注：CGI 单事件中位误差受自然动作影响为 `4.0f`，将在报告如实标注） |
| 03 | 双系列形象与受控声线 | 实产与受控音色完成，待归档 | `section03_benchmarks_audit.json`（2D 24 样本/3 创作者，CGI 36 样本/5 创作者，旧 24 条核出 12 条短链失效）；`qwen3tts_0.6b_same_speaker_4emotions_norm18dbfs.mp3`（Apache-2.0 可商用）+ `multi_turn_exchange_interrupt_silence_pickup.mp3`（14.64s 接话/抢话/沉默） | 补 Chrome 四卡与形象对照截图并汇入 `evidence.json` |
| 04 | 双系列模板与续集复用 | 双系列 EP01+EP02 完成，待归档 | `xiaren_ep01_master.mp4` (24.25s) + `xiaren_ep02_master.mp4` (25.38s)；`cgi_ep01_master.mp4` (23.88s) + `cgi_ep02_master.mp4` (23.67s)；三类偏好 `adopt_episode/adopt_series/reject_with_reason` + v1..v6 diff 已实测 | 补 Chrome 模板治理与版本回滚截图并汇入 `evidence.json` |
| 05 | 本机补强模型同机对照 | 5 方向同机实测完成，待归档 | `artifacts/v16/benchmarks_05/benchmark_05_report.json`（FunASR 0.059s / Qwen3-TTS 0.6B Apache-2.0 / ChatTTS CC-BY-NC / SAM2.1 Tiny IoU 0.76 / OpenCLIP / PySceneDetect / 本地 Qwen 拦住 4/4 逻辑缺陷） | 补 Chrome 本地补强开关面板截图并汇入 `evidence.json` |
| 06 | 模块化单体与零入侵扩展 | 独立提交完成，待归档 | 扩展提交 `0789117`（仅新增 `ext_peertube_and_office_roast.py`，0 核心文件修改；PeerTube 实搜 5 条视频、Office Roast 模板自动加载）；增量重算 17 节点命中缓存 | 补 Chrome 实时节点图运行截图并汇入 `evidence.json` |
| 07 | 预览直接下载与六格矩阵 | 后端三平台实测完成，待 Chrome 六格截图 | 抖音 (`576×1024 13.2s`)、B站 (`852×480 194.9s`)、PeerTube (`1280×720 96s`) 直下成功且 0 新建项目；YouTube 检索正常但代理 IP 触发 `Sign in to confirm you're not a bot`（合规不绕过，如实记录） | 运行 `run_v16_chrome_e2e.py` 采齐 6 格独有截图、Trace 与录屏 |
| 08 | 检索重构与三平台视频提取 | 5 固定查询回归完成，待提取与绑定 | `双城之战`(15)、`双城之战 金克丝`(18)、`雨夜便利店`(24)、`夜市摊位`(18)、`浣熊毛发`(6) 均 0 无关大运河/铁佛头 | 执行三平台视频素材提取（定妆抠图/主体移除补绘重建背景/画风板）与节点绑定替换 A/B |
| 09 | Agent 跨入口协同与四卡审定 | 后端/CLI 已实现，待 E2E 跑通 | `storyvision_agent.py` + `EpisodeStudio.tsx` 共用应用层，`409 version_conflict` 单测通过 | 运行 `run_v16_chrome_e2e.py` 完成 Agent→网页换画风/拒卡→Agent续做→409冲突→纯下载 |
| 10 | 六页目录工作台与布局 | 构建通过，待 Chrome 多分辨率截图 | `npm run build` & `vitest 6/6` 通过，路由/刷新/前后端版本号统一 `V16.0` | 运行 `run_v16_chrome_e2e.py` 采 `1920×1080` / `1366×768` / 播放 / 回退刷新截图 |
| 11 | 旧三工作台兼容与两部新片 | 两部 9:16 新片已导出，待旧台 Chrome 复测 | 2D `EP01` (24.25s) 与 CGI `EP01` (23.88s) 均已出片审帧通过；旧项目副本已备于 `artifacts/web/prompt_renders/` | 运行 `run_v16_chrome_e2e.py` 完成 `/`、`/materials`、`/production` 与旧项目重开验收 |

## 三、下一步执行顺序

1. 提交并推送当前已验证代码与本进度台账至 `origin/storyvision/v16-agent-studio`。
2. 执行 Section 08 三平台视频素材提取（SAM2 主体遮罩、`[主体移除补绘重建图]` 背景、画风板）及节点绑定替换对照。
3. 运行空白资料目录 Google Chrome 全链路 E2E 脚本 `scripts/run_v16_chrome_e2e.py`。
4. 跑全量前后端回归测试，生成 `docs/v16/evidence.json`、`docs/v16/验收报告.md` 与离线图片内嵌 `docs/v16/验收报告.html`，通过 `scripts/check_evidence.py` 校验并推送候选分支。
