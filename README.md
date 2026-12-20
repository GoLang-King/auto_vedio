# StoryVision：把小说拍成短剧，把素材剪成视频

**[快速上手教程（在线）](https://javaking84.github.io/auto_vedio/)**

StoryVision 是本地优先的三入口 Web 工作台。它把「小说是不是改对了、画面是不是做对了、动作是不是拍对了」分开，让你在每一步都能检查、修改和确认。小说运动镜头保留 **Tela + MiniMax H3 FL2VA INT8 + pi‑H3 1.5 DWD**。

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

## 素材生成视频（自动制作）

打开 `/production`，输入简短创意、剧本或分镜，选定风格、目标时长和画幅。提交后自动连续执行分镜、定妆、场景与关联道具、关键帧、真图生视频、合成和技术质检。参考片可选；直接上传时只在本机测色和估算切点，不上传视觉模型，不直接进时间线。可浏览资产引用图、预览视频与下载 MP4/OTIO。

- 项目与工作阶段保存在本机任务目录，网页退出不停止。在同一数据目录重启服务时，重排未完成且未暂停的项目；复用已完成阶段和资产。暂停、取消在现阶段做完后生效，不会强杀共享的 Tela 服务。
- 使用现有 Tela + pi‑H3 1.5；排队一次只生产一个自动项目，不以静帧运镜冒充其动态结果。合成前拒绝参考原件的精确副本、无生成来源、解码失败和持续冻结；冻结/解码失败只针对被标记镜头尝试一次改种子。重编码后相似的参考素材尚没有感知级拦截。
- 使用既有导演服务；配置了本机音乐库时优先找匹配音乐（音乐权限由本机素材管理保证），否则可按模式合成配乐或静音。没有更换账号或新增联网付费生成接口。技术通过不证明身份稳定、资产风格正确或视听完整。

## 小说生成 AI 视频

| 你看到的环节 | 系统实际做什么 |
| --- | --- |
| 1. 小说 → 分镜 | 导演模型提炼冲突、铺垫和反转，安排景别、时长、角色和场景。每张镜头卡都带可在小说中逐字找到的原文。 |
| 2. 分镜 → 提示词 | 摄影模型分批精修人物造型、神态表演、场景陈设、光影、取景、材质渲染和调色；连续性复核再检查道具和空间关系。分开输出静态首帧提示词与动态视频提示词。 |
| 3. 提示词 → 关键帧 | 你可以先编辑提示词再确认。Tela 生成定妆图、场景概念和关键帧；refmod 尽量稳定角色。关键帧画错，优先重做图。 |
| 4. 关键帧 → 逐镜视频 | 审完图才启动 H3 + pi‑H3。用首帧和已确认的视频提示词渲染；可逐镜重做。导演工作台不把动态静帧当成成功的图生视频。 |
| 5. 逐镜视频 → 成片 | 你确认后，系统配声、混音、排字幕、拼接和导出。配音时长在视频阶段已用于确定镜头时长。技术 QC 检查黑屏、冻结等问题，内容审片仍由人决定。 |

工作台会展示导演服务声明的实际模型和回报的 Token；不是靠缩短提示词省费用。精修的目标是生成**可执行且不冲突的细节**：例如「眼睛先看左侧门缝；右侧冷窗光擦亮眉骨，左脸留在阴影」，而不是反复堆砌“高级电影感”。

### 长文/整本小说：完整正文 + 8–12 镜非单调分镜

- 小说下载优先选完整正文书源（书海阁/爱下电子书/笔趣阁等聚合源排在起点、QQ阅读、番茄等易返回试读片段的官方源之前），并允许在搜索结果里手动切换书源。
- 章节下载后会检测“半句话截断”（例如结尾停在 `沾满了血污`、`丁前溪`）并自动匹配同名的完整书源补全；“下载全部”会先抽样检查首章，若当前来源只返回试读片段，会自动切换到完整源整本下载，改在页面上显示切换/补全提示。
- 正文框支持一次填入最多 500000 字（可用 `STORYVISION_MAX_STORY_CHARS` 调整），不再在 24000 字处静默截断；完整 TXT 也保留在任务目录中。
- 导演提示词会按素材长度生成 5/7/9/12 个镜头目标，并附带逐段全文覆盖任务：开头、发展、转折、结局都要有 `source_text` 落点；至少 4 种景别（≤300 字可 3 种）、相邻镜头景别不重复、≥3 种机位角度、≥2 种运镜、≥3 种时长。若模型偶尔把两句原文压缩成省略号，会自动锚定回原文连续片段，而不是整份分镜失败。
- 摄影与连续性复核阶段会把每镜的景别/机位/运镜/时长写成不可忽略的 `Framing contract`，追加到首帧与视频提示词；连续失败时最多再重试 1 次并保留通过结构校验的最佳方案，避免长篇制作长时间卡在重试。

### 明确指定成片时长

- 小说目标不超过 6 秒时只拍一镜，超过 6 秒至 12 秒拍两镜，超过 12 秒至 18 秒拍三镜；只表现原文一个紧凑事件，不扩写成全章。默认未指定时长时仍走自动节奏。
- 指定时长后，制作按整数帧分配镜头预算，扣除转场重叠，并为完整语音留出空间。容纳不下时提示调整台词或镜头，不静默截断对白。
- 导出的技术 QC 用 ffprobe 检查视频流时长（误差最多一帧）；这不证明镜头演技、画风或剪辑质量达标。

### 合成前校验

借鉴 [OpenMontage 的合成前质量门](https://github.com/OpenMontageInc/OpenMontage/blob/4daa0566053be270ee6109dee0b0c940bcce7301/tools/video/video_compose.py)：先验证交付输入，再合成成片。

- 导演工作台在进入视频生成前，阻止必要旁白或对白缺失的任务（有意省略的重复旁白不算缺失）。
- 完成逐镜视频和重新导出时，逐镜探测本地视频流。缺镜、文件不可读或仅有一帧时不合成；导演工作台不接受已知的关键帧动态化替代。旧缓存缺少来源记录时给人工核对提示，不把提示当作内容通过。
- 工作台显示具体镜头和原因；机器可读结果在任务目录的 `logs/delivery_gate.json`。命令行显式选择的关键帧动态化仍允许。前置校验不评估演技或动作是否符合提示词，也不替代成片质检。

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

### 素材剪辑：完整镜头、字幕线索与手调入出点

- 完整镜头模式先用画面硬切估计范围，再使用字幕主题或说话人找候选；字幕时间不是入出点。对白跨切时保留两侧，画面没切时不按人物离画或固定长度截断。渐变和身份识别尚不保证；也可切回字幕/停顿模式。
- `/materials` 支持选择 `9:16` / `16:9` / `1:1` 画幅预设，上传本地视频后点击「分析候选片段」，自动读取随传/粘贴的 SRT/VTT 字幕、视频内嵌字幕，或用 FFmpeg `silencedetect` 按音频停顿边界切片。
- 支持从同一长视频勾选多段并微调入出点与字幕文案，直接按精确时间线导出成片。

## 三条创作入口与视觉路线

小说入口使用结构化导演、摄影与连续性复核；直接提示词入口是一镜，不调用小说导演 LLM。两者都能先审提示词，再生成关键帧与 Tela 视频。素材剪辑是另一条独立工作流。

无参考片可选「写实短剧 / 悬疑电影 / 二维动画 / 风格化三维 / 自然纪实 / 拼贴片头」路线；自动模式由导演结合原文自行设计，不强制统一电影滤镜。风格路线是美术与镜头约束，不是额外下载的模型权重。用户提供的 MiniMax Design skills 经逐项阅读后，已把叙事、分镜、角色/场景、关键道具、视频拆解、H3 提示词等方法重写为本项目流程；详见 [技能吸纳说明](docs/SKILLS-ADAPTATION.md)。

## 上传参考片后会发生什么

- **总是执行：** 在本机抽取约 12 个画面、估计阴影／中间调／高光、明暗与饱和程度，对整段参考视频估计候选硬切点。结果和抽样小图可在界面审阅。色调统计会参与生成提示词，并对两条链路的剪辑输出施加轻量调色。
- **可选视觉分析：** 你主动开启后，将抽样帧发给服务器指定的视觉模型。视觉模型分析造型比例、服装材质、表情、置景、光影和镜头语言，并把它们作为导演与摄影流程的输入。人物不可见或模型分析失败时，界面会显示相应结果，仍可手填风格要求。
- **多片职责：** 一次至多四段，各自指定整体画风、人物造型、光影、运镜节奏或调色质感；导演逐段收到分析，后期取稳健的综合色盘。需要参考细节时，缺少视觉模型分析会明确报错，不把纯测色冒充看懂了人物。
- **它不是直接用参照片段训练或做整段视频条件生成。** 不会把原演员、参考画面或原声直接拼入作品，也不宣称从成片恢复原片的滤镜参数、镜头型号或制作引擎。参考越切题，效果越容易判断；不同题材的参考优先借用可迁移的风格，不照搬内容。

### 视觉参考搜索（B站 / 抖音）

- 右侧「视觉参考」面板新增搜索框：输入画面关键词（如「雨夜 电影感」「冷窗光 特写」）可同时搜索哔哩哔哩与抖音的视频作为参考；也支持直接粘贴视频链接或 App 分享文案。**链接和关键词可以同时出现**：会先解析链接得到精确卡片，再提取分享文案里的关键词搜索并合并去重，链接卡片始终排在最前。
- **B 站**使用 WBI 签名搜索 + curl_cffi 浏览器 TLS/HTTP2 指纹 + buvid cookie 预热，遇到 412/429/空响应自动换会话与 WBI/旧接口双路重试；会过滤音乐/壁纸/教程/解说，只保留 30 分钟以内、与关键词相关的视频，系列长片上下集不再被时长过滤掉。
- **抖音**使用 `so.douyin.com` 的移动 H5 视频搜索链路：先打开 SSR 搜索页取得匿名 `ttwid` 与 `search_webid`，再调用 `msite/item/single` 接口；每次请求带 `a_bogus` 签名（内置纯 Python bdms 移植）以及 `msToken`/`verifyFp`，并轮换 Android 设备与浏览器身份。无需登录账号/Cookie；命中 `verify_check/antispam_check` 会自动换身份、换代理重试。代理池支持 `storyvision.yaml: crawler.proxy_pool`、`STORYVISION_PROXY_POOL` 环境变量、代理文件，以及失败冷却/轮换；`/api/crawler/proxy-pool` 可查看状态。结果使用播放流 `play_addr`/`bit_rate`，不读取 `download_addr`，所以作者关闭“保存本地/允许下载”不影响抓取（私密、图文和已删除作品除外）。
- 点「采用为参考」后：抖音直链用 curl_cffi 流式下载（直链过期会自动从公开分享页重新解析），B 站用 yt-dlp 下载 ≤720p 视频+音频轨；随后走原有抽帧、调色盘、切点与可选视觉模型分析流程。分析进度和失败原因会直接显示在参考片面板。

## AI 自动剪辑

输入主题 → LLM 规划每段要找的画面（或用固定分段）→ 从上传素材及可选 Wikimedia 素材中检索、过滤许可、排候选、去重 → 从素材内选择连续画面 → 裁成竖屏、调色、混音 → 下载 MP4 和片段来源。参考片的节奏可供 AI 策划使用；它不会把实拍素材转成另一种人物建模。导出不会自动发布到平台。

## 素材与配乐搜索（小说 / 音乐 / 电影片段）

两个工作区各增加一组搜索面板：

| 工作区 | 素材搜索 | 配乐搜索 |
| --- | --- | --- |
| 小说生视频 | 搜索小说，查看目录，勾选章节后下载（或下载全部）；生成 TXT 并自动填入正文框（最多 500000 字，完整内容提供 TXT 下载；自动检测并补全截断章节） | 搜索网易云 / QQ / 汽水 / 哔哩哔哩的音乐，下载并选用为 BGM；可选“自动配乐 / 使用所选配乐 / 不配乐 · 保留原声” |
| AI 自动剪辑 | 搜索完整版电影（LibreTV 聚合采集源优先 + Internet Archive + 严格过滤后的 B 站兜底），可下载完整片；输入角色/动作提示词后优先用完整片字幕定位并切片，没有字幕则检索哔哩哔哩片段并下载；勾选至少 2 段即可作为自动剪辑素材 | 同上；默认“不配乐 · 保留视频原声”，按画面时间线保留片段原声，选用配乐后替换 |

选型不重复造轮子，全部通过成熟开源项目的能力拼接：

- **[go-music-dl](https://github.com/guohuiyuan/go-music-dl)**（7.5k+ stars）：网易云、QQ、汽水、B站、酷狗、酷我、咪咕等聚合搜索/下载，本地 Web 服务（`/music`）。QQ 搜索在上游接口报错时由内置的 QQ 公开搜索/vkey 适配器兜底（会员曲目自动匹配 B 站同曲）；汽水音乐整曲需在服务端配置 `QISHUI_SIGNER_URL`（及可选 `QISHUI_SIGNER_TOKEN`）签名服务。
- **[go-novel-dl](https://github.com/guohuiyuan/go-novel-dl)**（v1.0.24）：聚合起点、QQ阅读、番茄小说、笔趣阁等书源，支持搜索、目录、正文抓取；本项目的并行下载器只负责章节选择、并发抓取与导出 TXT。
- **[yt-dlp](https://github.com/yt-dlp/yt-dlp)**（216k stars）：B 站 / Internet Archive / YouTube / LibreTV HLS 等媒体下载（B 站 480p 匿名可下；YouTube 需要登录 Cookie；抖音默认改走无需 Cookie 的直链通道）。
- **[curl_cffi](https://github.com/lexiforest/curl_cffi)**（高星浏览器指纹库）：C 扩展 libcurl 浏览器 TLS/HTTP2 指纹模拟（Chrome/Edge/Safari）。B 站 WBI 搜索、抖音 H5 会话、直链下载、代理池与重试全部经它发送，取代原先固定 OpenSSL 指纹的 requests。
- **[LibreTV](https://github.com/LibreSpark/LibreTV)**（25k+ stars）：兼容 Apple CMS 采集源的聚合规范与公开源订阅格式。服务端直接读取 LibreTV-SourceList 订阅（`STORYVISION_MOVIE_CMS_SUBSCRIPTION`，或 `STORYVISION_MOVIE_CMS_SOURCES` 传入自定义源），并发检索后按片名/年份/“正片”组过滤，排除解说、剧集、预告与多集条目；同一影片合并多个采集源的直链候选，播放地址交给 yt-dlp 下载，下载完成后校验实际片长（<60 秒视为预告/片段并拒绝保存，可用 `STORYVISION_MOVIE_MIN_FULL_SECONDS` 调整；短片/动画完整正片也可正常保存）。
- **B 站公开搜索 + view API**（协议参考 [bilibili-API-collect](https://github.com/SocialSisterYi/bilibili-API-collect)，20k stars）：仅在 LibreTV 与 Internet Archive 都无结果时作为兜底，使用“片名精确匹配或明确完整版标识 + 单 P + 40–240 分钟 + 解说/音轨/剧集排除”的严格过滤，不再把长解说/Reaction 当完整片；也用于角色片段与视觉参考检索。**Internet Archive** advancedsearch + metadata 提供公版/经典全片和 `.asr.srt` 字幕。
- **FFmpeg**：字幕关键词匹配（无 LLM/VLM 时的离线启发式）、场景切点对齐与片段切割。

### 安装第三方爬虫工具

```bash
# 下载固定版本的 go-music-dl / go-novel-dl 二进制到 var/tools（校验 SHA-256）
.venv/bin/python scripts/install_crawler_tools.py
# Python 依赖（yt-dlp / curl_cffi / requests 等）
.venv/bin/pip install -e '.[web,crawl]'
```

两个 Go 工具由服务在首次使用时自动在回环地址启动（默认 `127.0.0.1:18765/music`、`127.0.0.1:18766/novel`，数据放在 `artifacts/web/_crawler/tools/`），无需手动常驻。可用环境变量调整：

- `STORYVISION_MUSIC_DL_PORT`、`STORYVISION_NOVEL_DL_PORT`
- `STORYVISION_MUSIC_DL_BIN`、`STORYVISION_NOVEL_DL_BIN`（自定义二进制路径）
- `STORYVISION_YTDLP_COOKIES`（cookies.txt 路径，供抖音/YouTube 下载）
- `STORYVISION_PROXY_POOL`（代理池：逗号/换行分隔的 HTTP/SOCKS 代理 URL；每次新建匿名会话轮换一个，用于极端 IP 风控场景）
- `STORYVISION_MOVIE_MAX_HEIGHT`（完整片下载高度上限，默认 480）
- `STORYVISION_MOVIE_MIN_FULL_SECONDS`（完整片最短时长校验，默认 60 秒；小于该值判定为预告/片段）
- `STORYVISION_MOVIE_CMS_SOURCES` / `STORYVISION_MOVIE_CMS_SUBSCRIPTION`（自定义 LibreTV 兼容采集源或订阅地址；`STORYVISION_MOVIE_CMS_DISABLE=1` 可关闭该来源）
- `STORYVISION_MAX_STORY_CHARS`（小说正文框一次可填入的最大字数，默认 500000）
- `STORYVISION_CRAWLER_MONITOR_INTERVAL`（反爬巡检周期秒数，默认 1800）、`STORYVISION_CRAWLER_MONITOR_DELAY`（启动后首次巡检延迟，默认 3 秒）、`STORYVISION_DISABLE_CRAWLER_MONITOR=1`（关闭巡检，测试用）
- `QISHUI_SIGNER_URL` / `QISHUI_SIGNER_TOKEN`（汽水音乐签名器，可选）

### 爬虫反拦截升级（B 站 / 抖音 / 播放直链）

针对“抖音、B 站老是被拦截/报错/无结果”，爬虫层已拆成共享传输层 + 平台专用客户端，不再各处手写脆弱的 `requests` 调用：

| 模块 | 作用 |
| --- | --- |
| `adapters/crawlers/net.py` | 统一 curl_cffi 浏览器指纹会话、代理池轮换、403/408/412/425/429/5xx 指数退避+抖动重试、验证页/空响应识别、Netscape/env Cookie 解析、流式直链下载与完整性校验。 |
| `adapters/crawlers/bilibili.py` | B 站 WBI 签名（`w_rid`/`wts`，密钥缓存 6h）、buvid3/buvid4 cookie 预热、串行节流、412/429/-352/-412/-799/-509 自动换会话并回退旧接口；view 结果缓存。 |
| `adapters/crawlers/douyin.py` | 公共 `ttwid` 注册 → H5 SSR 搜索页取 `search_webid` → H5 视频搜索 API（附带 `a_bogus` 签名、设备身份轮换、代理池重试）→ 解析 `raw_data.aweme_info` 卡片；收集播放流 `play_addr`/`bit_rate`/`snssdk/v1/play`（不依赖“保存本地”开关，不使用带水印 `download_addr`）；解析 `v.douyin.com` 短链与 `iesdouyin` 分享页。 |
| `adapters/crawlers/abogus.py` / `_sm3.py` | 抖音 bdms `a_bogus` 纯 Python 签名器（SM3 + 载荷编码，Apache-2.0 归属见文件头）；H5 搜索请求签名参数。 |
| `movies.py` / `visual_refs.py` | 电影、片段、视觉参考搜索统一经新客户端；视觉参考搜索支持「链接 + 关键词」混合输入（链接优先、关键词结果合并去重）；抖音 URL 走公开分享页解析与直链下载，不再报 “Fresh cookies are needed”。 |
| `core/pipeline/shot_splitter.py` | 平台混剪搜索与拆镜导入同样走新通道，抖音视频无需登录即可下载、去水印并拆成单镜。 |

重试策略参考了 Scrapy `RetryMiddleware`/`AutoThrottle` 的退避与节流思想（指数退避+随机抖动+每域串行间隔），WBI 算法遵循 bilibili-API-collect 文档，抖音分享页与 H5 接口兼容匿名 guest 访问；核心下载仍复用 yt-dlp（LibreTV HLS / B 站 / YouTube）与 curl_cffi 直链流。

### 启动反爬巡检与自动整改

服务启动时会自动拉起后台守护线程（不阻塞 Web 启动），首次延迟约 3 秒执行，此后每 30 分钟检查一次；也可在小说搜索卡片点击「立即巡检」手动触发：

- **书源探针**：通过 go-novel-dl 对起点、番茄、QQ阅读、书海阁、爱下电子书 5 个代表书源执行真实搜索，记录每个源的策略签名（ok / empty / 403 / 412 / 429 / timeout / TLS / EOF / captcha 等）与失败次数。
- **失效判定**：签名从 ok 变为 403/412/429/验证码等强反爬信号时立即判定策略变化；超时/空结果等弱信号连续 2 次失败才触发，避免偶发抖动误重启。
- **自动整改**：调用 go-novel-dl 的 `/api/version/check` 检查上游新版本，有新版时自动下载对应 Linux 发行包（官方/镜像回退，旧二进制备份到 `artifacts/web/_crawler/policy/backups/`）、替换并重启；无新版时重启助手以刷新会话/Cookie/请求头，清空小说元数据与详情缓存，然后复测探针。
- **书源隔离与降级**：复测仍失败的书源会临时加入隔离列表，后续搜索自动排除并切换到健康/备用书源；恢复后自动解除。`GET /api/crawler/guard/status` 可查看最近检查、策略版本、探针结果与整改动作；`POST /api/crawler/guard/check` 触发后台巡检。
- **搜索容错**：小说搜索本身也带 2 次请求重试、书源子集回退与最近结果缓存；单源失败以一行提示展示并自动切换，而不是让整个搜索框直接报错。

### 边界与说明

- 素材/配乐下载到 `artifacts/web/_crawler/`，供用户自行核对与使用；使用第三方内容前请自行确认授权与平台条款。抖音视频搜索/下载走公开 H5 访客接口与公开播放直链，无需登录账号；YouTube 仍可能需要 Cookie；汽水音乐完整搜索/整曲需要签名器，QQ 会员曲目匿名取流不可用时会提示换源。
- 角色片段定位在无 LLM/VLM 环境下是启发式：完整片优先匹配 SRT/VTT 字幕关键词并吸附场景切点；无字幕时按“片名 + 提示词关键词”检索 B 站短视频片段。结果始终展示命中字幕/标题与来源，不能保证画面语义完全正确。
- 自动剪辑使用已选电影片段时，至少选择 2 段；片段与上传文件二选一。音频模式为“不配乐”时保留片段原始音节拍对齐，不叠加 BGM。若 AI 规划所需的 LLM relay 不可用，任务会自动回退为固定分段规划（并在任务目录写入 `planner_fallback.txt`），不会让剪辑直接失败。
- 电影搜索结果会附带精简的 `clip_title`（去掉“完整版/年份”等词），角色片段检索使用该标题而不是 B 站点击诱饵式长标题，避免关键词被带偏。
- LibreTV 聚合的是公开采集源，源可用性与片源清理会随时间变化；每次搜索实时查询并在源失败时自动降级，不硬编码单个影片 ID。抖音 H5 接口仍可能随平台策略调整；此时会自动更换匿名身份/ttwid 会话、简化关键词并轮换代理池，极端 IP 风控可在 `storyvision.yaml` 的 `crawler.proxy_pool` 或 `STORYVISION_PROXY_POOL` 配置代理池，界面会明确提示失败原因，不会伪造结果。

### 工作台历史与视频预览

- 左侧历史项目每一行都有「×」删除按钮，顶部有「清空历史」；删除会移除本机项目目录且不可恢复，正在生成/运行中的项目会被拒绝或跳过并给出提示，当前正在查看的项目删除后自动回到空白工作台。
- 分镜的「展开全部镜头」与「导演细节与连续性复核」等折叠状态会跨轮询保持，不再几秒后自动收回；视频播放进度/播放状态在后台进度刷新后保持，内联播放器提供「放大预览」弹层、错误重试与下载原文件入口。
- 页面静态资源带版本参数且返回 `Cache-Control: no-cache`，更新代码后浏览器不会继续加载旧版脚本。

## 自动化测试

```bash
STORYVISION_DISABLE_CRAWLER_MONITOR=1 .venv/bin/python -m pytest -q
```

覆盖导演规则/长文覆盖与来源修复、CMS 完整版过滤与下载校验、反爬巡检整改、小说书源回退与章节补全、历史删除/清空、B 站 WBI 签名/回退、抖音 H5 卡片解析/反爬重试/分享页解析、curl_cffi 重试与直链下载、视觉参考搜索/下载，以及原有生产链路测试。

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
