# StoryVision：把小说拍成短剧，把素材剪成视频

**[快速上手教程（在线）](https://javaking84.github.io/auto_vedio/)**

StoryVision 是本地优先的双模式 Web 工作台。它把「小说是不是改对了、画面是不是做对了、动作是不是拍对了」分开，让你在每一步都能检查、修改和确认。小说运动镜头保留 **Tela + MiniMax H3 FL2VA INT8 + pi‑H3 1.5 DWD**。

## 本机启动（已在本机实测）

本机路径：`/home/user/projects/pyproject/auto_vedio`（仓库已由 `00_skiill_ku` 更名为 `auto_vedio`）。

本机环境（2026-12-16 实测均满足）：

| 项目 | 状态 |
| --- | --- |
| Python | 3.12.3（要求 ≥3.10） |
| FFmpeg / ffprobe | 已安装（`/usr/bin/ffmpeg`、`/usr/bin/ffprobe`） |
| 虚拟环境 | `.venv` 已创建，`pip install -e '.[web]'` 已装好 |
| 文本模型 | `storyvision.yaml` 指向本机 relay `http://127.0.0.1:8899/v1`（qwen4-35b-a3b），用 LLM 功能前需先启动该 relay |
| 视频渲染 | Tela + MiniMax H3 INT8 + pi‑H3 DWD，权重放 `~/.tela/models`（8GB 显存配置） |

一键启动 Web 工作台：

```bash
cd /home/user/projects/pyproject/auto_vedio
./run_demo.sh web
# 打开 http://127.0.0.1:8767/ （已实测返回 HTTP 200，页面为「StoryVision · 创作工作台」）
```

`run_demo.sh` 会在缺环境时自动建 `.venv` 并装依赖、检查 ffmpeg、设置 `LD_LIBRARY_PATH=$HOME/.local/lib/tela/lib`。换端口用 `STORYVISION_WEB_PORT`，换 Python 用 `STORYVISION_PYTHON`。

手动等价命令（不依赖脚本）：

```bash
cd /home/user/projects/pyproject/auto_vedio
python3 -m venv .venv
.venv/bin/pip install -e '.[web]'
.venv/bin/python -m uvicorn storyvision.api.app:app --host 127.0.0.1 --port 8767
```

CLI 模式（不经过浏览器）：

```bash
./run_demo.sh novel examples/lighthouse.txt artifacts/demo-novel "灯塔的第一束光" 480p
./run_demo.sh material "瀑布" artifacts/demo-material
```

配置优先级：`STORYVISION_*` 环境变量 > `storyvision.yaml` > 代码内置默认。API key 走 `STORYVISION_LLM_API_KEY` 环境变量，不写进仓库。

## 小说生成 AI 视频

| 你看到的环节 | 系统实际做什么 |
| --- | --- |
| 1. 小说 → 分镜 | 导演模型提炼冲突、铺垫和反转，安排景别、时长、角色和场景。每张镜头卡都带可在小说中逐字找到的原文。 |
| 2. 分镜 → 提示词 | 摄影模型分批精修人物造型、神态表演、场景陈设、光影、取景、材质渲染和调色；连续性复核再检查道具和空间关系。分开输出静态首帧提示词与动态视频提示词。 |
| 3. 提示词 → 关键帧 | 你可以先编辑提示词再确认。Tela 生成定妆图、场景概念和关键帧；refmod 尽量稳定角色。关键帧画错，优先重做图。 |
| 4. 关键帧 → 逐镜视频 | 审完图才启动 H3 + pi‑H3。用首帧和已确认的视频提示词渲染；可逐镜重做。导演工作台不把动态静帧当成成功的图生视频。 |
| 5. 逐镜视频 → 成片 | 你确认后，系统配声、混音、排字幕、拼接和导出。配音时长在视频阶段已用于确定镜头时长。技术 QC 检查黑屏、冻结等问题，内容审片仍由人决定。 |

工作台会展示导演服务声明的实际模型和回报的 Token；不是靠缩短提示词省费用。精修的目标是生成**可执行且不冲突的细节**：例如「眼睛先看左侧门缝；右侧冷窗光擦亮眉骨，左脸留在阴影」，而不是反复堆砌“高级电影感”。

### 导出后继续剪辑

在工作台的「成片」区点击「下载剪辑工程包 (OTIO)」。解压整个 ZIP，在支持
OpenTimelineIO 的编辑器中打开 `timeline.otio`；若编辑器要求重定位，选择同目录下的
`media/`。包里包含未烧字幕的逐镜画面、对齐的总混音和 SRT/ASS 字幕，可独立移动，
不需要重新生成镜头。命令行完整导出后也可从 `final/edit-handoff.zip` 取用。

这是后期交接包，不是剪映原生草稿，也不表示通过内容审查。总混音不是分轨；
更改画面节奏后需重新对齐声音和字幕。经黑转场可能需要在目标编辑器里重建。
旧任务没有工程包；如仍可重新导出成片，下一次完整导出时才会生成。

### 资产影响图与候选版本对比（零 GPU 恢复）

- 在分镜工作台可查看每个角色/场景资产影响的镜头清单，支持单独重绘定妆或场景图；资产变更后，系统会自动比对各镜首帧使用的参考哈希，标出已过期的镜头并提供「仅重绘受影响镜头（其余复用缓存）」。
- 每次重做关键帧、单镜视频或角色/场景资产前，旧版本会自动归档至 `takes/`；在对应卡片展开「候选版本对照」即可并排预览并一键零 GPU 恢复（恢复前也会自动归档当前版本）。

### 素材剪辑：字幕 / 停顿选段、手调入出点与画幅预设

- `/materials` 支持选择 `9:16` / `16:9` / `1:1` 画幅预设，上传本地视频后点击「分析候选片段」，自动读取随传/粘贴的 SRT/VTT 字幕、视频内嵌字幕，或用 FFmpeg `silencedetect` 按音频停顿边界切片。
- 支持从同一长视频勾选多段并微调入出点与字幕文案，直接按精确时间线导出成片。

## 三条创作入口与视觉路线

小说入口使用结构化导演、摄影与连续性复核；直接提示词入口是一镜，不调用小说导演 LLM。两者都能先审提示词，再生成关键帧与 Tela 视频。素材剪辑是另一条独立工作流。

无参考片可选「写实短剧 / 悬疑电影 / 二维动画 / 风格化三维 / 自然纪实 / 拼贴片头」路线；自动模式由导演结合原文自行设计，不强制统一电影滤镜。风格路线是美术与镜头约束，不是额外下载的模型权重。用户提供的 MiniMax Design skills 经逐项阅读后，已把叙事、分镜、角色/场景、关键道具、视频拆解、H3 提示词等方法重写为本项目流程；详见 [技能吸纳说明](docs/SKILLS-ADAPTATION.md)。

## 上传参考片后会发生什么

- **总是执行：** 在本机抽取约 12 个画面、估计阴影／中间调／高光、明暗与饱和程度，并在前 45 秒估计切点。结果和抽样小图可在界面审阅。色调统计会参与生成提示词，并对两条链路的剪辑输出施加轻量调色。
- **可选视觉分析：** 你主动开启后，将抽样帧发给服务器指定的视觉模型。视觉模型分析造型比例、服装材质、表情、置景、光影和镜头语言，并把它们作为导演与摄影流程的输入。人物不可见或模型分析失败时，界面会显示相应结果，仍可手填风格要求。
- **多片职责：** 一次至多四段，各自指定整体画风、人物造型、光影、运镜节奏或调色质感；导演逐段收到分析，后期取稳健的综合色盘。需要参考细节时，缺少视觉模型分析会明确报错，不把纯测色冒充看懂了人物。
- **它不是直接用参照片段训练或做整段视频条件生成。** 不会把原演员、参考画面或原声直接拼入作品，也不宣称从成片恢复原片的滤镜参数、镜头型号或制作引擎。参考越切题，效果越容易判断；不同题材的参考优先借用可迁移的风格，不照搬内容。

## AI 自动剪辑

输入主题 → LLM 规划每段要找的画面（或用固定分段）→ 从上传素材及可选 Wikimedia 素材中检索、过滤许可、排候选、去重 → 从素材内选择连续画面 → 裁成竖屏、调色、混音 → 下载 MP4 和片段来源。参考片的节奏可供 AI 策划使用；它不会把实拍素材转成另一种人物建模。导出不会自动发布到平台。

## 素材与配乐搜索（小说 / 音乐 / 电影片段）

两个工作区各增加一组搜索面板：

| 工作区 | 素材搜索 | 配乐搜索 |
| --- | --- | --- |
| 小说生视频 | 搜索小说，查看目录，勾选章节后下载（或下载全部）；生成 TXT 并自动填入正文框（最多 24000 字，完整内容提供 TXT 下载） | 搜索网易云 / QQ / 汽水 / 哔哩哔哩的音乐，下载并选用为 BGM；可选“自动配乐 / 使用所选配乐 / 不配乐 · 保留原声” |
| AI 自动剪辑 | 搜索完整版电影（哔哩哔哩 + Internet Archive），可下载完整片；输入角色/动作提示词后优先用完整片字幕定位并切片，没有字幕则检索哔哩哔哩片段并下载；勾选至少 2 段即可作为自动剪辑素材 | 同上；默认“不配乐 · 保留视频原声”，按画面时间线保留片段原声，选用配乐后替换 |

选型不重复造轮子，全部通过成熟开源项目的能力拼接：

- **[go-music-dl](https://github.com/guohuiyuan/go-music-dl)**（7.5k+ stars）：网易云、QQ、汽水、B站、酷狗、酷我、咪咕等聚合搜索/下载，本地 Web 服务（`/music`）。QQ 搜索在上游接口报错时由内置的 QQ 公开搜索/vkey 适配器兜底（会员曲目自动匹配 B 站同曲）；汽水音乐整曲需在服务端配置 `QISHUI_SIGNER_URL`（及可选 `QISHUI_SIGNER_TOKEN`）签名服务。
- **[go-novel-dl](https://github.com/guohuiyuan/go-novel-dl)**（v1.0.24）：聚合起点、QQ阅读、番茄小说、笔趣阁等书源，支持搜索、目录、正文抓取；本项目的并行下载器只负责章节选择、并发抓取与导出 TXT。
- **[yt-dlp](https://github.com/yt-dlp/yt-dlp)**（216k stars）：B 站 / Internet Archive / 抖音 / YouTube 等媒体下载（B 站 480p 匿名可下；抖音、YouTube 需要登录 Cookie）。
- **B 站公开搜索 + view API**（协议参考 [bilibili-API-collect](https://github.com/SocialSisterYi/bilibili-API-collect)，20k stars）：完整片单 P / 时长 / 简介过滤与片段检索；**Internet Archive** advancedsearch + metadata 提供公版/经典全片和 `.asr.srt` 字幕。
- **FFmpeg**：字幕关键词匹配（无 LLM/VLM 时的离线启发式）、场景切点对齐与片段切割。

### 安装第三方爬虫工具

```bash
# 下载固定版本的 go-music-dl / go-novel-dl 二进制到 var/tools（校验 SHA-256）
.venv/bin/python scripts/install_crawler_tools.py
# Python 依赖（yt-dlp / requests）
.venv/bin/pip install -e '.[web,crawl]'
```

两个 Go 工具由服务在首次使用时自动在回环地址启动（默认 `127.0.0.1:18765/music`、`127.0.0.1:18766/novel`，数据放在 `artifacts/web/_crawler/tools/`），无需手动常驻。可用环境变量调整：

- `STORYVISION_MUSIC_DL_PORT`、`STORYVISION_NOVEL_DL_PORT`
- `STORYVISION_MUSIC_DL_BIN`、`STORYVISION_NOVEL_DL_BIN`（自定义二进制路径）
- `STORYVISION_YTDLP_COOKIES`（cookies.txt 路径，供抖音/YouTube 下载）
- `STORYVISION_MOVIE_MAX_HEIGHT`（完整片下载高度上限，默认 480）
- `QISHUI_SIGNER_URL` / `QISHUI_SIGNER_TOKEN`（汽水音乐签名器，可选）

### 边界与说明

- 素材/配乐下载到 `artifacts/web/_crawler/`，供用户自行核对与使用；使用第三方内容前请自行确认授权与平台条款。本项目不提供绕过付费/登录校验的能力：抖音、YouTube 需要 Cookie，汽水音乐完整搜索/整曲需要签名器，QQ 会员曲目匿名取流不可用时会提示换源。
- 角色片段定位在无 LLM/VLM 环境下是启发式：完整片优先匹配 SRT/VTT 字幕关键词并吸附场景切点；无字幕时按“片名 + 提示词关键词”检索 B 站短视频片段。结果始终展示命中字幕/标题与来源，不能保证画面语义完全正确。
- 自动剪辑使用已选电影片段时，至少选择 2 段；片段与上传文件二选一。音频模式为“不配乐”时保留片段原始音节拍对齐，不叠加 BGM。若 AI 规划所需的 LLM relay 不可用，任务会自动回退为固定分段规划（并在任务目录写入 `planner_fallback.txt`），不会让剪辑直接失败。
- 电影搜索结果会附带精简的 `clip_title`（去掉“完整版/年份”等词），角色片段检索使用该标题而不是 B 站点击诱饵式长标题，避免关键词被带偏。

## 为什么这样选技术

| 组件 | 用途 |
| --- | --- |
| FastAPI + 浏览器原生页面 | 两个工作区，逐阶段确认，不用额外装前端运行时。 |
| OpenAI 兼容文本 API + Pydantic | Qwen 等文本模型专注改编和写提示词；按结构和原文逐镜核验。DeepSeek 官方可用 `deepseek-flash`；GLM 等填入实际接入服务提供的模型 ID。 |
| 可独立配置的视觉模型 | 负责参考片语义分析，不要求导演文本模型必须能看图。 |
| [Tela](https://github.com/sfumato-ai/tela) + [H3](https://huggingface.co/MiniMaxAI/MiniMax-H3) + [pi‑H3](https://huggingface.co/Lakonik/pi-H3) | 画面在本机 GPU 渲染；加速适配器不替代底模。 |
| FFmpeg、Edge TTS、SQLite | 分轨、旁白、竖屏、字幕、导出和阶段缓存。Edge TTS 走联网服务。 |

产品对标方向是**红果短剧的叙事节奏**、**即梦的参考与节点可控性**；这两项是创作和产品体验目标，不代表已经达到这些平台的画质或拥有相同的多模态视频后端。是否达到目标，以同一场戏的人物、画面、动作和剪辑对照为准。720p/1080p 是重采样交付规格，不是原生高清。

仓库不含模型权重、参考片、素材或成片。上游 relay、文本／视觉 API、素材搜索、配音可能走网络；项目默认不自行切换到云端模型。CLI 保留 Toonflow JSON 导入、Wan 可选后端、单镜修订和不重跑模型的重剪。
