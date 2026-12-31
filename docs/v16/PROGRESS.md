# StoryVision V16.0 持久化执行台账（PROGRESS.md）

> 候选开发分支：`storyvision/v16-agent-studio`（隔离目录 `/home/user/projects/pyproject/auto_vedio_v16`，隔离端口 `http://127.0.0.1:8768`）  
> 正式环境保护：`/home/user/projects/pyproject/auto_vedio`、`http://127.0.0.1:8767`、`develop`、`master` 全程未修改。  
> 最终验收构建：`4e342445e3a553e10737ea3ed0d09ad07573340b` · 最后更新：`2026-12-31 14:37 +08:00`

## 一、最终交付与校验汇总

| 项目 | 结果 |
|---|---|
| 后端全量回归 | `pytest -q tests/` — **537 passed, 0 failed** (90.7s) |
| 前端全量回归与构建 | `vitest` — **6 passed, 0 failed**；`tsc --noEmit && vite build` — **1.44s 通过** |
| 扩展性独立提交（Section 06） | `0789117`（仅新增 `ext_peertube_and_office_roast.py`，0 核心文件改动） |
| 空白资料 Chrome E2E | `scripts/run_v16_chrome_e2e.py` 退出码 `0`，采集 **21 张独有真实截图** + CDP 录屏 + Playwright Trace |
| 证据包结构校验 | `python3 scripts/check_evidence.py docs/v16/evidence.json`：**已索引 11/11 项，45 个路径，21 张不同截图，0 结构错误**（因 02、07 如实标为「部分通过」，按规则返回退出码 `2`） |
| 交付报告 | `docs/v16/验收报告.md` · 离线图片内嵌 `docs/v16/验收报告.html` (4.08 MB) · `docs/v16/evidence.json` |

## 二、01–11 最终核验结论

| 编号 | 结论 | 核心产物路径 | 备注 / 遗留限制 |
|---|---|---|---|
| 01 | **通过** | `docs/v16/assets/screenshots/s01_director_storyboard_causal_1920x1080.png`, `ce_1a_phone_8760_closeup.png`, `ce_1b_paper_pickup_slip_closeup.png`, `ce_1c_speaker_swap_frame.png` | 纸质取餐单 0 手机界面，字幕色重算 17 节点缓存命中 |
| 02 | **部分通过** | `docs/v16/assets/videos/xiaren_ep01_plus500ms_pause.mp4`, `cgi_ep01_plus500ms_pause.mp4`, `xiaren_2d_lipsync_waveform.png`, `cgi_ep01_lipsync_waveform.png` | 2D `+500ms` 停顿与 `±6f` 全过（`med=1.0f, p95=3.2f, lag=0`）；CGI `lag=0, wrong_spk=0, ±6f` 拒绝，但单事件中位 `4.0f`（P95 `6.0f`）受 Ref2VA 自然摇头/毛发阴影影响未达 `≤2/≤4f`，且无真人盲评 |
| 03 | **通过** | `docs/v16/assets/audio/qwen3tts_0.6b_same_speaker_4emotions_norm18dbfs.mp3`, `multi_turn_exchange_interrupt_silence_pickup.mp3`, `section03_benchmarks_audit.json` | Apache-2.0 可商用音色，标注机器复核 |
| 04 | **通过** | `docs/v16/assets/videos/xiaren_ep02_master.mp4`, `cgi_ep02_master.mp4`, `s04_series_template_diff_1920x1080.png` | 双系列 EP01+EP02 完成，三类偏好与 v1..v6 回滚实测通过 |
| 05 | **通过** | `docs/v16/assets/data/benchmark_05_report.json`, `s05_local_enhancers_switches_1920x1080.png` | 5 方向 RTX 4060 8GB 同机实测 + 开关/健康/回退/卸载 |
| 06 | **通过** | `docs/v16/assets/data/extensibility_live_proof.json`, `extensibility_commit_stat.txt`, `s06_live_dag_nodes_1920x1080.png` | 独立提交 `0789117` 零核心改动接入 PeerTube 与第三系列模板 |
| 07 | **部分通过** | `docs/v16/assets/screenshots/s07_cell1..cell6_*.png`, `chrome_07_direct_download_recording.mp4`, `trace_07_direct_download.json` | 抖音/B站/PeerTube 实播与浏览器直下通过、Δ0 项目与推理；YouTube 关键词检索正常但代理 IP 触发匿名登录校验，合规不绕过 |
| 08 | **通过** | `docs/v16/assets/screenshots/s08_arcane_jinx_multisource_1920x1080.png`, `fixed_queries_regression.json`, `section08_extraction_and_binding.json` | 5 固定查询 0 无关建筑；三平台视频提取与 6 次节点绑定替换回读 |
| 09 | **通过** | `docs/v16/assets/screenshots/s09_agent_web_cross_entry_1920x1080.png`, `trace_09_cross_entry.json` | Agent→网页换画风拒卡→Agent 读 v3→旧版本 409→纯下载 Δ0 项目 |
| 10 | **通过** | `docs/v16/assets/screenshots/s10_home_1920x1080.png`, `s10_review_1366x768.png`, `s10_timeline_playback_1920x1080.png` | 六页目录、双分辨率、实播、后退前进刷新深链接全部通过 |
| 11 | **通过** | `docs/v16/assets/videos/xiaren_ep01_master.mp4`, `cgi_ep01_master.mp4`, `s11_legacy_*.png`, `s11_cgi_ep01_playback_1920x1080.png` | 旧三工作台、旧项目副本重开、改名 `source.video` 识别与两部旗舰新片全部通过 |
