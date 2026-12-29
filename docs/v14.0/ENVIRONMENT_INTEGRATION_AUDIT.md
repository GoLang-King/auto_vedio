# V14.0-E 接管代码审计

接管远端 feature/v14-environment-realism = 64075701bdebbdd3665aeffd610cc21a37fd81fb，基线 e893ea3066a9bac38527a36372ebd3596cc56022。21 个新增文件包括环境模块、Skill、实验、测试和报告。原专项 worktree 未改；保留主工作树的用户改动。

| 部分 | 复核结论 |
|---|---|
| models、art_direction、Skill | 六类主要是模板。未知类型原实现会退商业街；主线接线用枚举。旧 LLM refine 失败退模板，不能冒称模型执行。 |
| dof_policy、prompt_compiler | 光圈、焦段、刚性和去背景是文字意图；基于空格的 share 不是模型注意力。实际 wire 没有光学光圈控件，也没有身份隔离开关。 |
| scene_pipeline、adapters | 多视角图片不是同一三维空间相机解算；旧缓存按名称和大小命中、不适合生产追溯。本集成未以此缓存采用生成结果。单图适配器原会把仅有定妆照误设首帧，已纠正。 |
| quality_gate | 未发现针对 E 文件名硬写 99.8；固定中心格/外圈、评分饱和、缺少人体分割。地面带对比不能证明脚下阴影，Hough/ORB 不能证明建筑合理性或空间连续性。原规则偏好静态。 |
| test_environment_realism、run_v14e_environment_ab | 原 5 个测试通过，但没有原生人物、运动、遮挡或物理连贯测试。用伪 PNG 测的只是槽位；原 A/E 变更景别、提示词、参考及首帧，不是单因子。I/H 实际仅一张融合参考。 |

现已接线导演、Scene Bible、主 Prompt Engine、严格采用、真实 HTTP 请求和联合审片；未通过整片质量验证。不发布正式环境。

原实验脚本硬编码 Antigravity worktree，且会复用既有 8189。候选改为当前代码 worktree 的输出根；检测到 8189 被占用即不继续，未启动或卸载该 ComfyUI，未写入原专项目录。
