# StoryVision V11.4 开源专业影视 Skills 调研与内置 23 类 Skill Registry 审计报告

## 1. 上游开源仓库真实 GitHub API 核验（2026-12-23）

以下数据全部通过本机授权代理访问 GitHub REST API 实时获取，未伪造任何数据：

| 仓库 | 状态 | Stars | License | 最近推送 | 说明与选用结论 |
|---|---:|---:|---|---|---|
| `anthropics/skills` | 可达 | 211,073 | 未标明 SPDX | 2026-12-22 | 参考 Agent Skill 结构化规范与目录组织原则 |
| `nextlevelbuilder/ui-ux-pro-max-skill` | 可达 | 167,791 | MIT | 2026-12-23 | 指导 V11.4 React+TS 深色专业影视工作站高信息密度布局 |
| `Leonxlnx/taste-skill` | 可达 | 132,635 | MIT | 2026-12-23 | 指导视觉品味、参考图对齐与浏览器真实验收，避免通用 AI 后台风格 |
| `pher9527/video-storyboard-skill` | 可达 | 6 | MIT | 2026-12-18 | 学长推荐真实上游，已集成并硬化为 `local_storyboard.py`（0.1s 切点复核 + VFR/4K 动态超时） |
| `apimodels/muse-video-prompts` | 可达 | 935 | CC-BY-4.0 | 2026-12-12 | 204 条专业视频提示词实践，指导 `video_prompting` 与自然风景物理运动编译 |
| `Breakthrough/PySceneDetect` | 可达 | 5,872 | BSD-3-Clause | 2026-12-23 | 镜头切点与转场检测成熟算法参考 |
| `fabric-ai/fabric` | 404 | - | - | - | 真实上游位于 `danielmiessler/fabric`（45,010 stars, MIT, 2026-12-23 活跃） |
| `sfumato-ai/tela` | 可达 | 2,833 | NOASSERTION | 2026-12-21 | V11.4 指定推理框架 Tela 0.5.4（W4A8 MiniMax H3 Ref2VA INT4 + Pika H3 Flex `:branch`） |

## 2. StoryVision 运行时 23 类专业影视 Skill Registry

已落地于 `src/storyvision/skills/registry.py`，由 StoryVision 导演系统运行时动态选择、调用、Schema 校验、安全审查（阻断密钥泄漏）并持久化记录于 `skill_invocations.jsonl`：

1. `novel_analysis`（小说文本分析）
2. `novel_adaptation`（小说影视化改编）
3. `screenwriting`（剧本编写）
4. `directing`（导演系统）
5. `storyboard_design`（专业分镜）
6. `reverse_storyboard`（视频反向分镜）
7. `image_prompting`（图片生成提示词）
8. `video_prompting`（视频生成提示词）
9. `temporal_prompting`（时序画面提示词）
10. `cinematography`（摄影与运镜）
11. `art_direction`（美术指导）
12. `visual_style`（画风设计）
13. `character_design`（人物设定）
14. `character_modeling`（人物建模）
15. `scene_modeling`（场景建模）
16. `prop_design`（道具设计）
17. `character_costume_sheet`（人物定妆照）
18. `landscape_photography`（自然风景摄影）
19. `lighting_color`（灯光与色彩）
20. `music_sfx`（配乐与音效）
21. `film_editing`（影视剪辑）
22. `cross_shot_continuity`（跨镜头连续性）
23. `visual_quality_audit`（视觉质量审查）
