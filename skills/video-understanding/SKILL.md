---
name: video-understanding
description: 检查 StoryVision 本地视频切点、运动变化候选、带时间戳抽帧、分段视觉请求和参考片实际媒体去向。
---

# 视频分析

输入为本机 MP4、MOV 或 WebM，1 秒至 30 分钟，最高 4096 像素。输出为 analysis.json、真实时间戳 JPEG、运动测量和可核查的视觉请求记录。

```bash
.venv/bin/storyvision analyze-video /absolute/input.mp4 /absolute/analysis-dir
```

默认只在本机做切点与帧变化测量。扫描为 6 Hz，抽帧结合全片覆盖、镜头阶段、高变化窗口及边界。检查 temporal_sampling.omitted_times_s 了解截断位置。

启用 `--vision` 前核验配置模型和实际 endpoint。8899 `/health` 若返回远端 upstream，就会向该上游发送图像。本轮私有参考片使用本机分析。明确授权远端媒体后才可由操作者设置 STORYVISION_ALLOW_REMOTE_MEDIA=1。

视觉输入目前是按时间戳排序的多图，每批最多 8 张，逐批结果保留在 temporal_segments。请求记录 vision-*.json 保留图像文件、SHA、提示词和模型响应。它们描述抽样证据，动作语义、主体运动与运镜仍需真实标注实验。audio_understanding 标记 ASR 是否实际执行。

反向分镜的逐帧切点复核使用 video-storyboard Skill。检查正序、倒序及相似动作不同事件时，分别保存原视频哈希、帧顺序、实际请求、响应及人工标注，逐项统计事件顺序与动作误差。

模型失败时保留 vision_warning 和纯测量结果。不得将光流、帧差或色彩相似度转写成未经观测的人物动作结论。
