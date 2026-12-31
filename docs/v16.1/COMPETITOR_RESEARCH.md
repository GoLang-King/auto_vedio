# StoryVision V16.1 竞品与成熟开源素材方案调研报告（COMPETITOR_RESEARCH）

> 遵循「先调研，再执行，禁止闭门造车」永久原则。以下结论均基于实际开源项目架构源码/官方文档与本机实测接口验证，严禁编造。

---

## 一、六大标杆产品架构源码调研

| 标杆产品 | 重点源码路径 / 核心机制 | 值得 StoryVision 借鉴的设计 | StoryVision V16.1 落地映射 |
|---|---|---|---|
| **OpenCut** (`OpenCut-app/editor`) | `rust/crates/time`（`120,000 ticks/s` 整数时钟、有理数帧率）、`apps/web` 本地优先媒体库 + RMS 懒加载波形、Editor/Plugin API | 1. 媒体素材与时间线共享统一本地 Media Store；<br>2. 音频使用真实 RMS 波形与懒渲染；<br>3. Web/Agent 共享同一套 Editor API | 统一 `AssetRepository` 作为分页与传统三工作台共用媒体仓；配乐/音效界面提供真实音频播放与波形展示；保留 V16 统一时钟 |
| **Kdenlive** (`KDE/kdenlive`) | `src/bin`（Project Bin 资产树 + `Mlt::Producer` 代理/缩略图/波形）、`src/monitor`（Clip Monitor 与 Project Monitor 分离）、`src/timeline2/model` + `view` MVC 解耦 | 1. 资产箱按媒体类型区分展示与元数据（视频/音频/图片/序列）；<br>2. 预览监视器独立于素材列表，支持入出点裁剪；<br>3. 时间线固定位于底部剪辑区 | 彻底拆分左栏导航与中央素材/工作区；视频与电影提供独立监视器+切片/镜头索引；剪辑模式底部固定时间线 |
| **Blender** (`blender/blender`) | `source/blender/blenkernel/intern/workspace.cc`（`WorkSpace` 与 `Main` 数据块解耦）+ `source/blender/editors/screen/`（`screen_edit.cc` / `workspace_edit.cc`） | **同一 `Main` 数据模型承载多套 Workspace 布局切换**：切换工作区只换视图组合，不复制项目数据、不新建平行后端 | 固定唯一入口 `http://127.0.0.1:8767`，分页工作室与传统三工作台作为同一应用的两种布局视图，共享后端 API、项目状态、素材仓与历史回收站 |
| **ComfyUI** (`comfyanonymous/ComfyUI`) | `comfy/model_management.py`（`VRAMState`、`load_models_gpu`、`unload_all_models`、LRU 驱逐）、`comfy/model_patcher.py`、`execution.py` 拓扑执行与清理钩子 | 1. **服务常驻、模型按需加载、空闲卸载显存**；<br>2. 显存预算管理与执行后清理钩子，防止 8GB 显卡开机即占满卡死 | 复用 `tela-serve.service` 常驻进程 + `gpu-inference.lock` 跨进程互斥锁 + 新增 GPU 空闲自动卸载看门狗（空闲调用 `POST /free`）+ `/api/v16/gpu/status` & `/unload` |
| **Immich** (`immich-app/immich`) | `server/src`（`search.service` / `person.repository`）+ `machine-learning/`（FastAPI 独立模型服务：CLIP 语义检索 + InsightFace 人脸检测/对齐/向量聚类） | 1. 资产元数据索引与 AI 推理服务解耦；<br>2. 人物检索基于真实人脸特征嵌入，支持按人物快速过滤全片镜头 | 电影原片素材类型内置 `PySceneDetect` 全片镜头索引 + `SFace`（阈值 0.363）指定人物镜头检索，复用 `identity_sface.py` |
| **VS Code** (`microsoft/vscode`) | `src/vs/workbench/browser/layout.ts`（Activity Bar / Primary Side Bar / Editor Area / Auxiliary Bar / Panel / Status Bar）、`IViewContainersRegistry`、`IViewsRegistry`、`contributions.ts` | 1. **严格分区职责**：左侧只做导航，中央主工作区，右侧按需检查器，底部面板；<br>2. 声明式 Registry 贡献模型，新增扩展不侵入核心壳层 | 建立 `ProviderRegistry` 声明式素材来源注册中心；新增素材源仅注册适配器，前端根据后端能力声明自动渲染，不修改其他素材业务 |

---

## 二、十二项成熟开源素材与媒体工具实测调研

| 候选工具/平台 | 社区定位与许可证 | 本机实测接口/兼容性结果 | V16.1 选型决策与说明 |
|---|---|---|---|
| **yt-dlp** | GitHub 高星视频提取器（Unlicense） | 已安装在本机 `.venv`，抖音/B站/YouTube 实测可用（YouTube 经代理，受限视频诚实提示） | **采用（视频素材核心引擎）**：支撑抖音、B站、YouTube 预览与直下 |
| **FFmpeg** | 行业标准多媒体框架（LGPL/GPL） | 本机已安装（含 `ffmpeg` / `ffprobe`），实测稳定 | **采用**：支撑预览转码、音频截取/音量调节、视频抽帧、波形提取与成片封装 |
| **PySceneDetect** | 视频镜头切点检测（BSD-3-Clause） | 已安装于 `~/.cache/storyvision/venv_v16_models`（`scenedetect==0.7.4`） | **采用**：支撑视频分镜切片与「电影原片」全片镜头索引 |
| **SAM 2** (`sam2.1-hiera-tiny`) | Meta 图像/视频主体分割（Apache-2.0） | 已部署于本机 `venv_v16_models` | **采用**：支撑图片/视频主体提取与人物定妆抠图 |
| **Openverse** | WordPress 维护开放授权媒体搜索引擎（MIT 代码；音频均为 CC0/CC-BY 等） | **本机直连实测 HTTP 200**（`https://api.openverse.org/v1/audio/?q=piano` 返回 240+ 真实 CC 音频含直链、创作者与授权链接） | **采用（配乐 + 音效核心在线源）**：免密钥即可匿名检索并真实试听、下载，完整透传 CC 授权信息 |
| **Internet Archive** | 非营利公共数字图书馆（公版 / CC 授权） | **本机直连实测全部 HTTP 200**：<br>- Audio (`mediatype:audio`)<br>- 公版小说 (`collection:gutenberg`)<br>- 公版完整电影 (`collection:feature_films`) | **采用（配乐 + 音效 + 公版小说 + 公版电影原片）**：严格区分公版完整原片与预告片/解说 |
| **Wikimedia Commons** | 维基共享资源（CC / 公版） | **本机直连实测 HTTP 200**（`filetype:audio` 返回真实免费音频文件） | **采用（配乐/音效补充开放源）** |
| **Freesound API v2** | 开放音效库（CC0/CC-BY；API 免费非商用，需 Token） | 需要 `FREESOUND_API_KEY` Token | **采用为声明式可选适配器**：注册在 `sfx` 类型下；配置 Key 即直连真实检索，未配置时前端诚实显示需配置 Key 提示，不伪造结果 |
| **Pixabay Music** | 免版税音乐（Pixabay Content License，可商用；需免费 API Key） | 官方 API 需 `PIXABAY_API_KEY`，且音频接口权限受账户政策约束 | **采用为声明式可选适配器**：注册在 `music` 类型下；明确标注授权与 Key 状态，未配置时诚实提示，绝不越权抓取 |
| **Project Gutenberg / Gutendex** | 75,000+ 公版小说（公版） | 本机直连 `gutendex.com` 超时，但 **Internet Archive `collection:gutenberg` 实测 HTTP 200（66ms）** 且可获取公版 TXT/EPUB | **采用（通过 Internet Archive Gutenberg 镜像 + 本地 TXT/EPUB/MD 导入 + 正文粘贴）** |
| **Standard Ebooks** | 高排版质量公版电子书（公版/CC0） | 本机探测 `standardebooks.org/opds/all` 返回 `401 Unauthorized`（上游现要求赞助会员认证访问 OPDS） | **不作为免认证默认源**：实测记录上游认证限制，不绕过访问控制 |
| **Calibre / ebooklib** | Calibre（GPLv3 重量级桌面套件）；ebooklib（AGPLv3，网络服务传染风险） | Python 标准库 `zipfile` + `xml.etree.ElementTree` + `html.parser` 即可无传染许可证零依赖解析标准 EPUB2/EPUB3 OPF spine 与章节 | **不安装 AGPL `ebooklib` 与重量级 Calibre**：采用自研轻量标准库 EPUB/TXT/Markdown 解析器（完整支持 EPUB container.xml → OPF manifest/spine → XHTML 章节提取），零许可证冲突 |

---

## 三、关键选型结论
1. **视频素材（`video`）**严格限定为：**抖音、B站、YouTube、本地视频导入**，绝不重新塞回用户之前要求移除的 6 个通用图库。
2. **配乐（`music`）**使用：**Openverse 开放音乐、Internet Archive 开放音频、Wikimedia 音频、本地音乐库/上传、Pixabay Music（需 Key）**（同时兼容既有 `go-music-dl` 授权音乐元数据）。
3. **小说原文（`novel`）**使用：**公版小说库（Project Gutenberg / Internet Archive）、本地 TXT/EPUB/Markdown 文件导入、正文粘贴**，支持章节自动拆分、人物分析与剧情分析。
4. **电影原片（`movie`）**使用：**用户本地合法电影导入、公版完整电影库（Internet Archive Feature Films）、已授权视频来源**，严格禁止将电影简介/预告片/解说混作原片，并集成 PySceneDetect 全片镜头索引与 SFace 指定人物镜头检索。
5. **音效（`sfx`）**使用：**Openverse 音效、Internet Archive 音效、Freesound（需 Key）、本地音效库/导入**，支持试听、分类、FFmpeg 截取与音量调节。
6. **图片素材（`image`）**与**人物定妆（`character_portrait`）**：支持从视频抽帧、本地图片导入、裁剪、SAM2 主体提取、角色绑定、定妆审批与版本管理。
