# V13 工作流入口与当前验证范围

三个工作台通过共用业务函数执行工作流。CLI 调用 API，API 在有界工作池中逐步编排 workbench_runtime，子任务复用同一个工作槽。GPU 阶段继续使用原跨进程锁。

| 工作流 | 工作台内部名称 | 示例 |
|---|---|---|
| novel | novel | workflows/novel-pilot.yaml |
| materials_to_video | production | workflows/materials-to-video.yaml |
| auto_edit | materials | workflows/auto-edit.yaml |

```bash
.venv/bin/storyvision workflow validate workflows/novel-pilot.yaml
.venv/bin/storyvision workflow run workflows/novel-pilot.yaml --url http://127.0.0.1:8768
.venv/bin/storyvision workflow status v13_novel_pilot
.venv/bin/storyvision workflow cancel v13_novel_pilot
.venv/bin/storyvision workflow resume v13_novel_pilot
```

模板中的 REPLACE 字段需要真实项目资产。上传前用 PUT /api/workbench/{project}/project 创建相应项目，然后以原始请求体上传文件。asset_id 由该项目的上传结果取得，不能从其他项目复制。

`render_all` 依据真实分镜枚举角色、场景、道具和镜头。它逐项保存检查点，模型出错就保留失败。局部 render 可指定具体 shot_id 与 keyframe/video。导出仍校验明确采用版本的哈希与解码结果。

配置、步骤输入摘要、子任务结果与错误保存在项目的 workflow.json、workflow-checkpoint.json、jobs 中。配置哈希改变时将旧配置与检查点归档到 workflow-history，新步骤按当前依赖执行。镜头提示词编辑沿用 PromptEngine 版本与工作台 render，恢复时依据当前输入重新判断缓存。

执行完成后的 quality_acceptance 默认 pending。完整影视质量、声音画面协调与人工身份复核需要分别验收。

## 已验证与待验证

Schema、输入校验、同项目互斥、逐步骤恢复、子任务继承取消和队列拒绝已运行专项回归。三个工作台真实长片生产、声音完整联动和浏览器端到端正在实施，当前入口文档不构成最终交付证明。

8768 使用独立 artifacts/v13.0/workbench 数据目录。为避免在隔离验收中触发既有爬虫自动升级，启动进程设置 STORYVISION_DISABLE_CRAWLER_MONITOR=1，保留正常应用生命周期。8767 的原进程继续运行。
