# 从用户提供的 MiniMax Design skills 提炼的产品方法

输入：用户提供的 `skills.zip`；它是第三方技能集合，不作为仓库代码、配置或模型指令直接执行。本项目只保留自行编写的实现与方法摘要，不拷贝原技能正文、脚本或资源。压缩包里还有 Blender、Houdini、Photoshop、After Effects、语音克隆、技能构建等专门流程；本机当前生产链路没有对应引擎时，放进仓库会变成假入口。

| 参考的技能方向 | 在 StoryVision 的落点 | 已实现程度 |
|---|---|---|
| narrative-script / short-drama-production | 小说分镜要求有目标、阻碍、行动、后果；首镜建立悬念；角色和场景档案可见 | 导演提示词与审阅界面，非完整多集剧本系统 |
| storyboard-keyframes | 逐镜关键帧单独展示、逐张审看、错误镜头重做 | 已接实机图像后端 |
| character-reference / scene-reference | 角色定妆和场景概念，身份 refmod、布局连续约束 | 已接实机，但人物一致仍受 H3 与 8GB 限制 |
| prop-reference | 镜头指令锁定跨镜道具的几何、材质、位置和状态 | 文本层；尚无独立道具多视图生成器 |
| video-deconstruct | 参考片抽帧、色盘、估计切点、可选 VLM 语义，按每段用途传给导演 | 已接入；不是整段视频条件生成 |
| video-segments / H3 prompt contract | 起态、主动作、终态、机位、环境与连续性分开；不把屏幕文字寄托给 H3 | 逐镜提示词已接 Tela FL2VA |
| cinematic / animation / collage 等视觉技能 | 六种原生视觉路线，空白创作时提供默认美术约束 | 可选模板，不冒充第三方模型配方 |
| 编辑类技能 | 分镜审阅、逐镜返工、时间线与来源报告 | 在现有 FFmpeg / SQLite 工作流中持续扩展 |

**产品原则**：参考可以不传；传了就记录每段主要职责和分析结果。内容审美由用户在镜头卡审看；技术 QC 与内容合格分开。每一项被称为“已实现”的能力都要有真实页面、真实阶段记录或真实媒体文件作为证据。
