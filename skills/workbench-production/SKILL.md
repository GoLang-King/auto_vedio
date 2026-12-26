---
name: workbench-production
description: 通过 StoryVision 共用工作台 API 编排小说生成、参考素材生成、授权素材自动剪辑以及镜头修订，使用逐步骤检查点恢复。
---

# 执行工作流

在项目根目录运行 `.venv/bin/storyvision workflow --help`。输入为 JSON/YAML，Schema 在 `workflows/workflow.schema.json`。

1. 小说选 `workflows/novel-pilot.yaml`。素材生成选 `materials-to-video.yaml`。自动剪辑选 `auto-edit.yaml`。复制模板到自己的任务目录，设置唯一 project_id。
2. 素材先经 `/api/workbench/{project}/upload` 上传，确认授权后把返回的项目资产 ID 填入模板。模板里的 REPLACE 字段需要实际资产。
3. 执行 `workflow validate CONFIG`，再执行 `workflow run CONFIG --url http://127.0.0.1:8768`。
4. 用 `workflow status PROJECT` 读取实际步骤、错误和结果。API 返回的根 job_id 可经 `/api/workbench/{project}/jobs/{job_id}` 读取。
5. `workflow cancel PROJECT` 请求在安全边界停止，`workflow resume PROJECT` 按原配置检查依赖及产物后续跑。

plan 调用导演模型，render_all 按当前分镜生产资产、关键帧与视频，export 使用同一时间轴的明确采用版本。参考图哈希与镜头请求保存在项目产物中。输出包含媒体 URL、质量记录和独立的 pending 人工质量状态。

修改单镜头使用 `/api/prompts/{project}/shot` 对应的现有编辑接口和 `/api/workbench/{project}/render`，先从 `/openapi.json` 核对参数。导出使用该项目的 clips 与采用版本。

修改工作流参数后重新运行配置，旧配置与检查点归档到 workflow-history，未受影响步骤按依赖继续复用。

失败时保留 jobs、请求清单和完整产物。先检查 Tela 是否仍有在途任务，避免重复提交。素材无授权、模型失败、身份门禁失败时保留真实失败结论。需要视频语义时继续读 video-understanding Skill，需要声音时读 sound-director Skill。

当前完整工作流与高质量成片验收尚在进行。执行完成后仍须实际播放、逐角色身份检查、对白与音效时序复核。
