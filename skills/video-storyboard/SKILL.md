---
name: video-storyboard
description: 本地参考视频切点候选、联系表、视觉复核与分镜导出。
---

上游：pher9527/video-storyboard-skill，固定提交 01dd8b4c302ffc17d411c8f406fde3752d0f4052，MIT。运行 StoryVision 的本地集成命令，不执行远程脚本。

1. 执行 `storyvision storyboard VIDEO --level high --out DIR`。不要使用外部 URL。
2. 查看 `sheets/` 和 `cut-review/`，以精确 PTS 为准，按实际画面决定保留或排除候选切点。不能判断的字段写待复核，不能将候选称为已确认。
3. 从 `draft.csv` 制作审核版 CSV；填入景别、运镜、画面和音轨观察，保留首尾连续。
4. 执行 `storyvision storyboard VIDEO --level high --out DIR --reviewed-csv REVIEWED.csv`，输出审核 CSV、Markdown、XLSX 和内部 JSON。临时评估结果并非原作者提示词。
