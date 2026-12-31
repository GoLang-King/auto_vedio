# StoryVision V16.1 最终实机验收报告（FINAL_ACCEPTANCE）

> 验收时间：2026-12-31 · 唯一正式工作台：`http://127.0.0.1:8767` · 验收方式：本机真实 Google Chrome + 真实模型服务 + 真实媒体产物 + 全量回归测试
> 原始证据目录：`docs/v16.1/evidence/`

---

## 一、T01–T20 强制实机验收总表（20/20 全部实机通过）

| 编号 | 验收内容 | 结果 | 真实证据与实测数据 |
|---|---|---|---|
| **T01** | 分页工作室入口 A 正常进入 | **PASS** | 点击「说个故事」进入 `/studio/create`，自动聚焦故事框，刷新后路由与草稿完整恢复（`t01_entry_a.png`） |
| **T02** | 分页工作室入口 B 正常进入 | **PASS** | 点击「只找素材或下载」进入 `/studio/media`，完整加载 7 类素材中心标签页（`t02_entry_b.png`） |
| **T03** | 分页工作室入口 C 正常进入 | **PASS** | 点击「续做上集」进入 `/studio/sequel`，展示续集选择区，刷新后路由保留（`t03_entry_c.png`） |
| **T04** | 分页与传统三工作台正常切换 | **PASS** | 顶部按钮应用内无刷新切换 `/studio` ↔ `/materials`，且传统工作台「配乐(开放音频)」页已移除视频三平台（`t04_layout_switch.png`） |
| **T05** | 不同素材类型显示正确搜索来源 | **PASS** | 7 类 `AssetType` 严格由 `/api/v16/assets/catalog` 驱动，配乐/小说/电影/音效/图片/定妆均零泄漏抖音/B站/YouTube（`t05_music_sources.png`、`t05_novel_sources.png`、`t05_movie_sources.png`） |
| **T06** | 抖音、B站、YouTube 分别验证实际可用能力 | **PASS** | 零 Mock 真实检索：B站返回 3 条（`ok`）、抖音返回 3 条（`ok`）、YouTube 返回 3 条（`ok`）（`t06_platforms_real.json`） |
| **T07** | 配乐真实试听 | **PASS** | Openverse CC 钢琴配乐真实检索、HTML5 `<audio>` 试听、下载入库并生成 64 段真实 RMS 波形（`t07_music_audition.png`） |
| **T08** | 小说正文导入及章节解析 | **PASS** | 导入两章中文小说并自动拆章，切换第 2 章「地下通道真相」并识别主要人物「林岚」（`t08_novel_reader.png`） |
| **T09** | 本地电影原片导入和预览 | **PASS** | 导入实拍 MP4 原片，HTML5 播放器实测加载可播（`t09_movie_preview.png`） |
| **T10** | 指定人物镜头提取 | **PASS** | PySceneDetect 全片索引 6 镜 + 本机 YuNet+SFace 人脸比对命中 3/6 镜（相似度 0.4459 / 0.5983 / 0.3969，阈值 0.363）并切出 MP4 片段（`t10_character_shots.png`） |
| **T11** | Qwen 真实视觉理解调用 | **PASS** | 本机 `127.0.0.1:8899`（`qwen4-35b-a3b`）0.46s 真实解析实拍人脸帧并输出神态/景别/光线描述（`t11_qwen_vision.json`） |
| **T12** | DeepSeek 真实导演调用 | **PASS** | 永久路由 `opencode_hybrid`（`deepseek-v4.1-flash`，`fallback_used=false`）1.72s 真实输出分镜导演思路（`t12_deepseek_director.json`） |
| **T13** | 工作台服务自动启动配置 | **PASS** | `Linger=yes`，4 个 systemd 用户服务全部 `enabled+active`，防重复进程 `flock` 实测拦截（`autostart_gpu_evidence.json`） |
| **T14** | 模型服务自动启动及健康检查 | **PASS** | `/api/v16/system/health` 实测 Tela 8765 (0.8ms)、Qwen 8899 (0.9ms)、DeepSeek 网关均就绪（`autostart_gpu_evidence.json`） |
| **T15** | 服务异常退出后自动恢复 | **PASS** | `kill -9` 杀掉实进程 PID `644454`，5 秒内由 systemd 自动拉起新进程 PID `644538` 并恢复 HTTP 200（`autostart_gpu_evidence.json`） |
| **T16** | GPU 调度与空闲卸载 | **PASS** | 看门狗运行（空闲阈值 180s），`/api/v16/gpu/unload` 调用 `POST /free` 成功，空闲显存仅 `184 / 8188 MiB`（`autostart_gpu_evidence.json`） |
| **T17** | Chrome 书签实际添加并访问 | **PASS** | 通过真实 Chrome 界面在当前用户配置（`Default/AccountBookmarks`）书签栏添加「StoryVision AI 影视工作室 → `http://127.0.0.1:8767/`」，清理旧重复项，保留 26 个无关书签，新标签页实点进入 V16.1（`t17_chrome_bookmark.png`） |
| **T18** | 制作历史删除与恢复 | **PASS** | 对真实剧集 `ep16_xiaren_2d_5af8c02471` 实测移入回收站隐藏并恢复显示（`t18_history_bin.png`） |
| **T19** | 原有功能全量回归 | **PASS** | 后端 `pytest tests` **550 passed (0 failed)**，前端 `vitest` **8 passed (0 failed)**，`tsc --noEmit && vite build` 零错误 |
| **T20** | 使用真实素材完成一次短视频生产闭环 | **PASS** | 从 Chrome 入口 A 创建 `ep16_xiaren_2d_5af8c02471` → DeepSeek 6 镜分镜 → 四卡审批 → 生成可播 9:16 成片 `ep16_xiaren_2d_5af8c02471_master.mp4`（`1.97 MB`, `23.54s`, 含视频+纯净中文对白音轨，Chrome 控制台 0 报错）（`t20_production_loop.png`） |

---

## 二、单一正式入口与分支交付核查

- **唯一正式工作台**：`http://127.0.0.1:8767`（`storyvision-web.service`）；8768/废弃工作台均已停止。
- **Chrome 控制台报错**：实机全流程 `console_errors: []`（0 报错）。
- **远端 GitHub 分支**：仅保留 `develop` 与 `master` 两条长期分支，本次按模块提交并推送至 `origin/develop`，未触碰 `master`。
- **历史数据保留**：既有项目、剧集与素材资产完整保留。
