# 产品需求文档（PRD）：StoryVision —— 本地优先的小说短片制作工具

> **版本**: v3.0  
> **日期**: 2026-12-15  
> **作者**: YG  
> **状态**: 草稿（已根据 GPT 评审意见修订）  
> **变更说明**: v3.0 根据 GPT 对 v2.0 的评审意见全面修订，核心变化：从"AI 视频生成与剪辑系统"转向"本地优先的小说短片制作工具"；新增 Toonflow 作为体验基线、Tela + pi-H3 1.5 作为本地关键镜头渲染器；新增 TelaVideoBackend 抽象层；修正所有 Stars 数据为 2026-12-15 查证值；新增 BUSL-1.1 / MiniMax H3 Community License 边界说明。

---

## 一、产品概述

### 1.1 产品名称
**StoryVision** —— 面向国产廉价大模型用户的本地优先小说短片制作工具

### 1.2 核心宗旨
让只能使用国产廉价大模型（如 Qwen4、DeepSeek V4.1 Flash、GLM 5.3 Flash）的用户，也能通过本系统将小说章节转化为可发布的 AI 短片。**素材留在本机、坏一镜只返工一镜**——这是核心卖点，不是"8 GB 显卡一键生成整集"。

### 1.3 产品定位
一个**本地优先、镜头级返工、预算控制、成片验收**的小说短片制作工具。首版核心不是"又一套生成引擎"，而是**镜头级返工、预算控制和成片验收**——这三点比多支持几个模型，更能区分 StoryVision 和现成的短视频工具。

### 1.4 首版核心路径
**角色定妆 → 可编辑分镜 → 只给关键镜头生成视频 → 可返修成片**

### 1.5 目标用户
- 使用国产廉价大模型的短视频创作者
- 小说/网文作者希望将作品视觉化
- 内容运营团队需要批量生产视频
- 对 AI 视频生成有需求但预算有限的个人开发者

---

## 二、核心功能需求

### 2.1 功能一：小说篇章 → AI 视频生成（修订版）

#### 2.1.1 需求描述
用户输入小说某一章节的文本内容，系统根据工作流自动生成描述该情景的 AI 视频。**首版不承诺全片扩散模型生成，而是先生成低成本预览（关键帧 + 旁白 + 轻微推拉），只对转折动作、情绪特写等少数关键镜头做视频生成。**

#### 2.1.2 功能拆解（修订版）

| 子功能 | 描述 | 优先级 | 变更说明 |
|--------|------|--------|----------|
| 文本解析与分镜 | 将小说文本拆分为场景、对话、动作描述，生成**可校验的镜头单** | P0 | 从"提示词"升级为"镜头单"，含剧情依据、角色 ID、服装道具状态、景别、动作、时长、旁白 |
| 角色定妆 | 为每个角色生成定妆关键帧（服装、道具、场景） | P0 | **新增**：先锁定关键帧，再让图动起来 |
| 关键帧生成 | 根据分镜生成场景关键帧（Qwen-Image-2.1） | P0 | **新增**：普通镜头先确认定妆、服装和场景关键帧 |
| 视频生成（仅关键镜头） | 只对高风险镜头（连续动作、关键道具交接）做图生视频 | P0 | **修订**：从"全片生成"改为"只给关键镜头生成" |
| 首尾帧控制 | 对高风险镜头做首尾双锚点（Tela FL2VA / Wan2.2 14B 首尾帧模板） | P1 | **新增**：锁定人物、手和道具位置 |
| 片段拼接 | 将多个视频片段按顺序拼接，添加转场 | P1 | 保留 |
| 配音与字幕 | 按句生成旁白，**以实际音频时长排字幕、决定镜头进出点** | P0 | **修订**：从"每镜固定五秒"改为"旁白定时间线" |
| 背景音乐 | 根据场景情绪自动匹配背景音乐 | P2 | 保留 |
| 镜头级返工 | 改第 4 镜，只重做第 4 镜和受影响的时间线 | P0 | **新增**：核心自研模块 |
| 预算控制 | 记录每个镜头的生成成本、重试次数、废片率 | P0 | **新增**：核心自研模块 |
| 成片验收 | 技术检查（FFmpeg）+ 内容检查（视觉模型辅助） | P0 | **新增**：核心自研模块 |

#### 2.1.3 技术选型（修订版，Stars 为 2026-12-15 查证值）

| 模块 | 推荐项目 | GitHub Stars | 理由 |
|------|----------|--------------|------|
| **结构化输出** | [Instructor](https://github.com/567-labs/instructor) | 14.2k | 强制 LLM 输出可校验的镜头单 JSON，而非自由文本提示词 |
| **提示词评测** | [Promptfoo](https://github.com/promptfoo/promptfoo) | 26.1k | 用同一批中文章节比较"便宜模型一次结构化输出" vs "PenShot 多阶段分镜" |
| **图像生成（定妆/关键帧）** | [Qwen-Image-2.1](https://github.com/QwenLM/Qwen-Image-2.1) | 2.3k | 7B 参数，原生 2K 输出，RGBA 透明通道，支持最多 10 张参考图编辑，ComfyUI 原生工作流 |
| **视频生成（本地关键镜头）** | [Tela](https://github.com/sfumato-ai/tela) | 2049 | **新增**：Bare-metal C++20/CUDA 推理引擎，支持 MiniMax-H3，FL2VA 首尾帧控制，pi-H3 1.5 加速，8GB 显存可跑 |
| **视频生成（云端对照）** | [Wan2.2](https://github.com/Wan-Video/Wan2.2) | 18.8k | 阿里出品，中文场景最友好，支持 T2V/I2V/首尾帧控制，TI2V-5B 混合模型 |
| **视频生成（低成本对照）** | [HunyuanVideo-1.5](https://github.com/Tencent-Hunyuan/HunyuanVideo-1.5) | 4.6k | 腾讯出品，官方最低 14GB（模型卸载），有 480p I2V 步数蒸馏版本 |
| **视频生成（多镜头对照）** | [LTX-2](https://github.com/Lightricks/LTX-2) | 8.1k | Lightricks 出品，官方 ComfyUI 工作流支持原生多镜头，适合连续对话或同场景转机位 |
| **TTS 配音** | [CosyVoice](https://github.com/QwenAudio/CosyVoice) | 24.7k | 阿里出品，多语言语音生成，按句生成旁白 |
| **视觉模型辅助验收** | [Qwen3-VL](https://github.com/QwenLM/Qwen3-VL) | 20.3k | 阿里出品，多模态理解，用于内容检查（人物漂移、动作缺失、构图裁切） |
| **视频剪辑** | [FFmpeg](https://github.com/FFmpeg/FFmpeg) | 62.2k | 工业级剪辑能力，技术检查（黑帧、冻结、异常静音、响度） |
| **时间线交换** | [OpenTimelineIO](https://github.com/AcademySoftwareFoundation/OpenTimelineIO) | 1.9k | Academy Software Foundation 项目，接达芬奇时做时间线导出 |
| **AI 短剧工具（体验基线）** | [Toonflow](https://github.com/HBAI-Ltd/Toonflow-app) | 24475 | **新增**：已把角色资产、分镜、预演和按镜头生成做进同一工作台，是很好的体验基线 |

#### 2.1.4 为什么选择这些项目（修订版）

**Instructor + Promptfoo vs 原 PRD 的 LiteLLM**：
- LiteLLM 解决"多模型接入"，但不解决"输出质量"
- Instructor 强制 LLM 输出可校验的镜头单 JSON（剧情依据、角色 ID、服装道具状态、景别、动作、时长、旁白）
- Promptfoo 用同一批中文章节做 A/B 测试：便宜模型一次结构化输出 vs PenShot 多阶段分镜
- **多智能体只有在成片采纳率或返工时间上有明确收益，才值得留在默认路径**

**Qwen-Image-2.1 vs 其他图像模型**：
- 7B 参数，消费级显卡可跑
- 原生 2K 输出，RGBA 透明通道（定妆照需要透明背景）
- 支持最多 10 张参考图编辑（角色一致性）
- ComfyUI 原生工作流，无需额外插件

**Tela vs 其他视频模型**：
- **新增**：Bare-metal C++20/CUDA 推理引擎，零 Python 依赖，单二进制文件
- 支持 MiniMax-H3，FL2VA 首尾帧控制（`--first-frame`、`--last-frame`）
- pi-H3 1.5 加速：pi-Flow v2 少步蒸馏 + DWD（Decoding Without a Decoder），跳过 VAE 解码器
- 8GB 显存可跑：社区实测 RTX 4060 Laptop 8GB，512² turbo 4-step ~194s，768² ~412s；峰值 VRAM ~2.8-3.5GB
- **注意**：Tela 是 BUSL-1.1 许可，个人/学术/年收入 <$1M 免费；托管推理 API 或 ≥$1M 需要商业许可
- **注意**：pi-H3 是 MiniMax H3 Community License Agreement，美国/欧盟/英国/韩国是排除地区

**Wan2.2 vs Wan2.1 vs 其他视频模型**：
- Wan2.2 是 Wan2.1 的升级版，支持首尾帧控制（14B 模板）
- TI2V-5B 混合模型：一个模型同时支持 T2V 和 I2V
- 官方文档：TI2V-5B 在 24GB 显存下可跑 720p@24fps；ComfyUI 原生卸载模板称 8GB 有望跑起来
- **注意**：不同执行配置的显存需求不同，不能把低显存的可运行性和另一套配置的速度合并承诺

**HunyuanVideo-1.5 vs Wan2.2**：
- 官方最低 14GB（模型卸载），有 480p I2V 步数蒸馏版本
- 适合在约 16GB 档与 Wan 跑相同镜头，比较一次可用率，而不只比单次速度

**LTX-2 vs 其他**：
- 官方 ComfyUI 工作流支持原生多镜头
- 适合试连续对话或同场景转机位
- **不建议首版用它整集直出**（Reddit 同片逐镜重制对比显示接镜有改善，但仍遇到景别偏离、身份漂移和内存压力）

**CosyVoice vs 其他 TTS**：
- 阿里出品，中文支持好
- 多语言语音生成，按句生成旁白
- 24.7k stars，社区活跃

**Qwen3-VL vs 其他视觉模型**：
- 阿里出品，多模态理解
- 用于内容检查：对照定妆图、分镜和镜头首中尾帧，标出人物漂移、动作缺失、构图裁切
- **模型标记用于复核，不把"稳定、清晰"误当成"拍对了"**

**Toonflow vs 其他**：
- **新增**：已把角色资产、分镜、预演和按镜头生成做进同一工作台
- 是很好的体验基线：用户应能先换关键帧、再重做这一镜，而不是回到开头重跑
- **注意**：Toonflow 是 MIT 许可，24475 stars，TypeScript 开发

---

### 2.2 功能二：固定框架 → 自动爬取素材 → 剪辑 → 发布（修订版）

#### 2.2.1 需求描述
用户根据工作流固定好的框架生成提示词，大模型根据提示词自动爬取素材（视频、音乐），然后配乐、定制风格、剪辑主题，最后自动发布。**首版素材只接用户素材库 + 一个官方库存接口（如 Pexels 视频 API），不追求"无视版权限制"。**

#### 2.2.2 功能拆解（修订版）

| 子功能 | 描述 | 优先级 | 变更说明 |
|--------|------|--------|----------|
| 框架模板管理 | 用户定义/保存/加载视频框架模板 | P0 | 保留 |
| 提示词生成 | 根据框架模板生成爬取提示词 | P0 | 保留 |
| 素材爬取（视频） | 根据提示词爬取视频素材 | P0 | **修订**：首版只接用户素材库 + Pexels API |
| 素材爬取（音乐） | 根据提示词爬取背景音乐素材 | P1 | **降级**：首版不接音乐爬取 |
| 反爬对抗 | 侦查脚本 + 根据拦截情况选型武器 | P1 | **降级**：首版不追求反爬，用官方 API |
| 素材筛选与排序 | 对爬取素材进行质量评估和排序 | P0 | 保留 |
| 自动配乐 | 根据视频情绪匹配背景音乐 | P1 | 保留 |
| 风格定制 | 应用预设风格（色调、滤镜、节奏） | P1 | 保留 |
| 自动剪辑 | 根据主题和内核自动剪辑 | P0 | 保留 |
| 多平台发布 | 自动发布到抖音/快手/小红书/视频号等 | P1 | **降级**：首版只接一个平台（如抖音），且区分"待确认/已提交/审核中/已公开/失败" |

#### 2.2.3 技术选型（修订版）

| 模块 | 推荐项目 | GitHub Stars | 理由 |
|------|----------|--------------|------|
| **短视频生成框架（基线对照）** | [MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo) | 99.7k | 一站式 AI 短视频生成，适合当中文配音、字幕、库存素材成片的基线 |
| **素材检索与时间线（研究对照）** | [OpenMontage](https://github.com/calesthio/OpenMontage) | 39.5k | 值得研究的是素材检索、语义排序和时间线，不是把整套 Agent 当核心依赖 |
| **视频素材 API** | [Pexels Video API](https://www.pexels.com/api/documentation/#videos-search) | - | 官方库存接口，免费商用，首版唯一素材来源 |
| **多平台发布** | [social-auto-upload](https://github.com/docker-easyconnect/social-auto-upload) | 9k+ | 支持抖音/小红书/视频号/TikTok/YouTube/Bilibili/快手，CLI + Skill 双入口 |
| **抖音官方发布 API** | [抖音开放平台](https://open.douyin.com/platform/resource/docs/openapi/video-management/douyin/create/create-video/) | - | 官方创建视频接口，明确区分创建和审核 |

#### 2.2.4 反爬对抗策略（修订版：首版不启用）

**原 PRD 的反爬对抗策略保留为后续迭代方向，首版不启用。**

**首版素材策略**：
- 只接用户素材库 + Pexels 视频 API
- 入库记录来源、授权信息和文件指纹
- 先筛画幅、长度和使用范围，再按镜头意图排序
- **不把"抓到"和"发出"算成功**：发布先交付预览、封面和导出包，再只接一个平台

**后续迭代方向（非首版）**：
- 侦查脚本 + 武器库（camoufox/patchright/Crawl4AI）
- 多源素材聚合（footage-mcp）
- 版权风险自动标记

---

### 2.3 功能三：逆向工程能力（保留）

#### 2.3.1 需求描述
遇到必要的技术难点，通过本地 `/home/user/Dev/Projects/rea` 项目逆向部分核心技术源码。

#### 2.3.2 可用工具

| 工具 | 路径 | 能力 |
|------|------|------|
| **REA** | `/home/user/Dev/Projects/rea/rea_01` | ELF/PE/Mach-O 分析、JS/Electron 应用分析、WASM、.NET、APK 逆向 |
| **reverse-skill** | `/home/user/Dev/Projects/rea/rea_02/reverse-skill` | 逆向技能路由包，按任务类型路由到对应工具链 |

#### 2.3.3 应用场景
- 逆向即梦 AI 等闭源产品的视频生成逻辑
- 分析视频生成模型的推理优化技术
- 提取特定功能的实现细节

---

## 三、核心自研模块（新增）

### 3.1 镜头级返工

**问题**：原 PRD 的"失败就整条重跑"不可接受。改第 4 镜，只重做第 4 镜和受影响的时间线。

**方案**：
- 每个镜头保存**输入资产版本、模型版本、工作流版本、候选结果和已选结果**
- 改第 4 镜，只重做第 4 镜和受影响的时间线
- 切后端时，如果新模型没有首尾帧能力，就明确提示，而不是静默丢掉尾帧
- **最有说服力的验收**：主动杀掉渲染进程，再恢复；替换一个镜头，确认其余已选镜头未重算

**技术实现**：
- SQLite + 文件产物（首版）
- ComfyUI 负责执行生成图，StoryVision 负责记录任务及产物，两边别各自维护一套业务状态
- 多机、长任务上线后，再评估 [Temporal](https://github.com/temporalio/temporal)（24.6k stars）

### 3.2 预算控制

**问题**：全片跑扩散模型成本不可控。

**方案**：
- 先用关键帧、旁白和轻微推拉生成完整预览
- 对白反应、空镜和信息交代可以保留静帧
- 转折动作、情绪特写等少数镜头再生成视频
- 记录每个镜头的生成成本、重试次数、废片率
- **把原来的"10 分钟/章节"拆成首个完整预览耗时和首条可用成片耗时**：后者计入排队、废片、重试和渲染；另记人工修片分钟数

### 3.3 成片验收

**问题**：剪得出来但不好看。

**方案**：
- **技术检查用 FFmpeg**：非预期黑帧、冻结、异常静音、响度和输出规格
- **内容检查用视觉模型辅助**：对照定妆图、分镜和镜头首中尾帧，标出人物漂移、动作缺失、构图裁切，给出镜头号和时间点
- **模型标记用于复核，不把"稳定、清晰"误当成"拍对了"**
- 首版输出 **MP4 + SRT + 可编辑镜头清单**
- 需要接达芬奇时，再做 OpenTimelineIO 导出；先验证基础剪切和音轨往返，别默认转场和特效也能无损交换

### 3.4 TelaVideoBackend（新增）

**问题**：Tela 是本地关键镜头渲染器，不是整个项目的核心。需要抽象层让同一镜头卡可以走 Tela 或 Wan。

**方案**：
- **TelaVideoBackend**：新增后端抽象层，同一镜头卡可以走 Tela 或 Wan
- **StoryVision** 持有镜头 ID、参考图版本、候选片段、重试和时间线
- **Tela** 负责本地关键镜头渲染（FL2VA 首尾帧控制、pi-H3 1.5 加速）
- **Wan** 负责云端关键镜头渲染（首尾帧控制、TI2V-5B 混合模型）
- **先 CLI 单镜头**，再 `tela serve` 异步任务接口
- **Tela 原生音频 = 环境音候选**，不是对白；对白仍走独立 TTS（CosyVoice）
- **时间线仍由 StoryVision 持有**，FFmpeg 做最终剪辑

**Tela 集成边界**：
- **Tela 是外部渲染器**，不打包运行时/权重
- **Tela 是 BUSL-1.1 许可**，个人/学术/年收入 <$1M 免费；托管推理 API 或 ≥$1M 需要商业许可
- **pi-H3 是 MiniMax H3 Community License Agreement**，美国/欧盟/英国/韩国是排除地区
- **Tela 支持 GPU**：NVIDIA RTX 30/40/50 系列（sm_86 Ampere, sm_89 Ada Lovelace, sm_120/sm_121）；sm_80（A100）不支持
- **Tela 模型根目录**：`$TELA_MODELS`（默认 `~/.tela/models`），`$COMFYUI_MODELS` 回退
- **Tela 权重**：~21GB INT8 每检查点；DWD 与预量化 INT4/NVFP4 基础和滑动窗口不兼容

**Tela PoC 验证方案**：
- **样本**：《停电后的红信封》7镜/41秒 shot list
- **选择**：递信封/还信封两镜头
- **对比**：Tela vs Wan，各跑 2-3 次
- **参数**：~3s/480p/竖屏
- **测量**：提交→MP4 等待、冷启动、VRAM/RAM 峰值、每接受镜头总时间
- **验收**：人物没换、信封没拆、交接顺序拍对
- **决策**：如果 Tela 让难镜头更容易一次过 → 提升为主后端；如果只是采样更快但废片更多 → 保留为可选后端

---

## 四、产品形态建议（修订版）

### 4.1 形态对比

| 形态 | 优势 | 劣势 | 适合场景 |
|------|------|------|----------|
| **独立项目** | 完全控制、架构灵活、可商业化 | 开发成本高、维护负担重 | 长期产品、有团队支持 |
| **Skill/插件** | 轻量、易集成、复用现有生态 | 受限于宿主平台、功能受限 | 快速验证、个人使用 |
| **软件（桌面/Web）** | 用户体验好、易推广 | 开发周期长、技术栈复杂 | 面向大众用户 |
| **CLI 工具** | 开发快、易自动化、适合开发者 | 用户门槛高 | 开发者/自动化场景 |

### 4.2 推荐方案：**分层架构 + 多入口**（保留）

```
┌─────────────────────────────────────────┐
│           用户入口层                      │
│  CLI / Web UI / API / Agent Skill       │
├─────────────────────────────────────────┤
│           工作流编排层                    │
│  LangGraph / 自定义 DAG 引擎             │
├─────────────────────────────────────────┤
│           核心能力层                      │
│  文本解析 | 分镜生成 | 视频生成 | 剪辑    │
├─────────────────────────────────────────┤
│           模型适配层                      │
│  LLM 适配器 | 视频生成适配器 | TTS 适配器 │
├─────────────────────────────────────────┤
│           外部服务层                      │
│  爬虫 | 素材库 | 发布平台 | 音乐库        │
└─────────────────────────────────────────┘
```

**理由**：
1. **CLI 优先**：开发快，适合敏捷迭代，自动化友好
2. **Web UI 后续补充**：降低用户门槛，但不阻塞核心功能
3. **Agent Skill 入口**：复用现有 AI Agent 生态（Claude Code/Cursor 等）
4. **API 接口**：支持第三方集成

---

## 五、架构设计（修订版）

### 5.1 设计原则

1. **可插拔**：每个模块可独立替换（视频生成模型、LLM、爬虫引擎等）
2. **工作流驱动**：用 DAG（有向无环图）描述工作流，支持动态编排
3. **模型无关**：通过适配器模式支持任意 LLM/视频生成模型
4. **敏捷迭代**：MVP 先行，每个 Sprint 交付可用功能
5. **镜头级可恢复**：每个镜头是独立任务，可单独重做（新增）
6. **预算感知**：记录成本、重试、废片率（新增）
7. **本地优先**：素材留在本机，坏一镜只返工一镜（新增）
8. **防重构三支柱**（v3.1 新增）：
   - **插件注册表**：新功能 = `plugins/` 下新文件 + `@registry.register(kind, name)`，`autoload()` 自动发现；kind 约定 `video_backend` / `pipeline` / `acceptance` / `tts` / `image` / `publisher` / `asset_source`
   - **事件总线**：生产者只 emit（如 `shot.accepted`），消费者按需订阅；加 QC/通知/统计不动渲染代码
   - **配置外置**：`storyvision.yaml` + `STORYVISION_*` 环境变量覆盖；新后端/新参数进配置默认值，不改调用方

### 5.2 技术栈建议（修订版）

| 层级 | 技术 | 理由 |
|------|------|------|
| **语言** | Python 3.10+ | AI 生态最丰富，视频生成模型原生支持 |
| **工作流引擎** | LangGraph / 自定义 DAG | 支持条件分支、并行、错误重试 |
| **LLM 适配** | LiteLLM + Instructor | 统一接口 + 结构化输出 |
| **图像生成** | Qwen-Image-2.1 | 定妆/关键帧生成 |
| **视频生成（本地）** | Tela + pi-H3 1.5 | **新增**：本地关键镜头渲染器，FL2VA 首尾帧控制 |
| **视频生成（云端）** | Wan2.2 / HunyuanVideo-1.5 / LTX-2 | 关键镜头生成 |
| **TTS** | CosyVoice | 按句生成旁白 |
| **视频剪辑** | FFmpeg + video-use | 工业级剪辑能力 + Agent 友好 |
| **视觉验收** | Qwen3-VL | 内容检查 |
| **时间线交换** | OpenTimelineIO | 接达芬奇 |
| **爬虫** | Crawl4AI + camoufox（后续） | 首版不启用 |
| **发布** | social-auto-upload + 抖音官方 API | 首版只接一个平台 |
| **存储** | SQLite / PostgreSQL | 轻量起步，后续可扩展 |
| **队列** | Redis / Celery | 异步任务处理 |
| **任务恢复** | Temporal（后续） | 多机、长任务上线后评估 |

### 5.3 核心模块设计（修订版）

```
storyvision/
├── plugins/                 # ★ 插件目录：新增功能只加文件，不改核心（v3.1）
│   ├── __init__.py          #   Registry + autoload
│   ├── video_tela.py        #   @registry.register("video_backend", "tela")
│   └── video_wan.py         #   @registry.register("video_backend", "wan")
├── core/
│   ├── events.py            # ★ 事件总线（v3.1）
│   ├── config.py            # ★ 配置加载：YAML + 环境变量（v3.1）
│   ├── workflow/          # 工作流引擎
│   │   ├── dag.py         # DAG 定义与执行
│   │   ├── nodes.py       # 节点类型
│   │   └── scheduler.py   # 任务调度
│   ├── models/            # 模型适配器
│   │   ├── llm.py         # LLM 统一接口（Instructor 结构化输出）
│   │   ├── image_gen.py   # 图像生成适配（Qwen-Image-2.1）
│   │   ├── video_gen.py   # 视频生成适配（经 registry 取后端）
│   │   └── tts.py         # TTS 适配（CosyVoice）
│   ├── backends/          # 后端抽象基类（具体实现在 plugins/）
│   │   └── base.py        # VideoBackend / RenderRequest / RenderResult
│   ├── pipeline/          # 核心流水线
│   │   ├── novel2video.py # 小说转视频
│   │   ├── template2video.py # 模板转视频
│   │   └── edit.py        # 剪辑引擎
│   ├── shot_manager/      # 镜头管理（新增）
│   │   ├── shot.py        # 镜头数据模型
│   │   ├── budget.py      # 预算控制
│   │   └── rework.py      # 镜头级返工
│   ├── acceptance/        # 成片验收（新增）
│   │   ├── technical.py   # FFmpeg 技术检查
│   │   └── content.py     # Qwen3-VL 内容检查
│   └── utils/             # 工具函数
├── adapters/              # 外部服务适配器
│   ├── crawler/           # 爬虫（首版不启用）
│   │   ├── scout.py       # 侦查脚本
│   │   ├── weapons.py     # 武器库
│   │   └── engines.py     # 爬虫引擎
│   ├── publisher/         # 发布平台
│   │   ├── douyin.py      # 抖音官方 API
│   │   └── social_auto.py # social-auto-upload
│   └──素材/              # 素材库
│       ├── pexels.py      # Pexels API（首版唯一来源）
│       └── user_lib.py    # 用户素材库
├── cli/                   # CLI 入口
├── api/                   # API 入口
├── web/                   # Web UI（后续）
└── skills/                # Agent Skill 入口
```

---

## 六、敏捷迭代计划（修订版）

### 6.1 Sprint 规划（修订版）

| Sprint | 周期 | 目标 | 交付物 |
|--------|------|------|--------|
| **Sprint 1** | 2周 | MVP：小说文本 → 镜头单 → 定妆关键帧 → 完整预览 | CLI 工具，支持单章节转换，输出 MP4 + SRT + 可编辑镜头清单 |
| **Sprint 2** | 2周 | 关键镜头视频生成（Tela + pi-H3 1.5） | 只对高风险镜头做图生视频，首尾帧控制 |
| **Sprint 3** | 2周 | 镜头级返工 + 预算控制 | 改第 4 镜只重做第 4 镜，记录成本/重试/废片率 |
| **Sprint 4** | 2周 | 成片验收（FFmpeg + Qwen3-VL） | 技术检查 + 内容检查，标出人物漂移/动作缺失 |
| **Sprint 5** | 2周 | 素材库 + Pexels API | 用户素材库 + Pexels 视频 API 接入 |
| **Sprint 6** | 2周 | 单平台发布（抖音） | 区分"待确认/已提交/审核中/已公开/失败" |
| **Sprint 7+** | 持续 | 多平台发布 / Web UI / Agent Skill / 反爬对抗 | 根据反馈迭代 |

### 6.2 MVP 定义（Sprint 1，修订版）

**最小可用产品**：
- 输入：小说文本（单章节）
- 处理：镜头单生成 → 定妆关键帧 → 完整预览（关键帧 + 旁白 + 轻微推拉）
- 输出：MP4 + SRT + 可编辑镜头清单
- 入口：CLI

**验证目标**：
- 国产廉价大模型（Qwen4/DeepSeek V4.1 Flash）能否生成可用镜头单
- Qwen-Image-2.1 本地部署能否生成可用定妆关键帧
- 端到端流程是否跑通
- **首个完整预览耗时**和**首条可用成片耗时**（后者计入排队、废片、重试和渲染）

---

## 七、技术难点与解决方案（修订版）

### 7.1 国产廉价大模型的能力边界（保留）

**问题**：Qwen4/DeepSeek V4.1 Flash/GLM 5.3 Flash 不擅长视频/图片理解，能否生成高质量视频？

**分析**：
- 这些模型**不需要**理解视频/图片，它们只需要：
  1. 理解小说文本 → 生成镜头单（剧情依据、角色 ID、服装道具状态、景别、动作、时长、旁白）
  2. 根据镜头单 → 生成图像/视频模型的提示词
- 视频/图片理解是**视频生成模型**和**剪辑引擎**的事
- 关键：镜头单质量决定视频质量

**解决方案**：
- 使用 Instructor 强制结构化输出
- 使用 Promptfoo 做 A/B 测试：便宜模型一次结构化输出 vs PenShot 多阶段分镜
- **多智能体只有在成片采纳率或返工时间上有明确收益，才值得留在默认路径**

### 7.2 视频生成模型选型（修订版）

**问题**：哪个视频生成模型最适合？

**对比（Stars 为 2026-12-15 查证值）**：

| 模型 | Stars | 中文支持 | VRAM 需求 | 分辨率 | 特点 |
|------|-------|----------|-----------|--------|------|
| **Tela** | 2049 | ⭐⭐⭐ | 8GB（社区实测） | 512²/768² | **新增**：Bare-metal C++20/CUDA，FL2VA 首尾帧，pi-H3 1.5 加速 |
| Wan2.2 | 18.8k | ⭐⭐⭐⭐⭐ | TI2V-5B: 24GB（官方）/ 8GB（ComfyUI 卸载） | 720p@24fps | 阿里出品，中文最好，支持首尾帧 |
| HunyuanVideo-1.5 | 4.6k | ⭐⭐⭐⭐ | 14GB（模型卸载） | 480p I2V | 腾讯出品，步数蒸馏版本 |
| LTX-2 | 8.1k | ⭐⭐⭐ | - | - | Lightricks 出品，原生多镜头 |

**推荐**：**Tela + pi-H3 1.5**（本地关键镜头渲染器，FL2VA 首尾帧控制，8GB 显存可跑）

**注意**：
- 不同执行配置的显存需求不同，不能把低显存的可运行性和另一套配置的速度合并承诺
- 社区 8GB 案例报告了接镜色差
- 首版应承诺**可以发现并修复漂移**，而不是承诺参考图能消除漂移

### 7.3 人物换脸、服装漂移（新增）

**问题**：人物换脸、服装漂移是 AI 视频生成的核心痛点。

**解决方案**：
- **先锁定关键帧，再让图动起来**：普通镜头先确认定妆、服装和场景关键帧，再走图生视频
- **跨场景回到定妆资产**：不无限沿用上一段的尾帧
- **连续动作、关键道具交接**：只给这些高风险镜头做首尾双锚点
- **若需要精确姿态或运镜**：再单独评估 Wan VACE 的参考图和控制视频模板
- **工程层面最成熟的组合**：ReferenceOnly + IP-Adapter Face（8G 显存可落地）

**Reddit 正反案例**：
- 一位创作者用定妆、角色 LoRA 和首尾帧做了 30 秒短片，但仍把屋顶跳跃改成了暗示性剪辑
- 另一位用户用 Wan2.2 I2V 仍遇到明显的面部漂移
- **所以首版应承诺可以发现并修复漂移，而不是承诺参考图能消除漂移**

### 7.4 显存、成本、等待时间（新增）

**问题**：全片跑扩散模型成本不可控。

**解决方案**：
- **默认方案不是全片跑扩散模型**：先用关键帧、旁白和轻微推拉生成完整预览
- **对白反应、空镜和信息交代可以保留静帧**
- **转折动作、情绪特写等少数镜头再生成视频**
- **剧情或旁白还没定下来时，返工只改静帧和时间线**

| 路线 | 建议怎么用 |
|------|------------|
| **Tela + pi-H3 1.5：本地关键镜头渲染器** | **新增**：Bare-metal C++20/CUDA 推理引擎，FL2VA 首尾帧控制，pi-H3 1.5 加速。社区实测 RTX 4060 Laptop 8GB，512² turbo 4-step ~194s，768² ~412s；峰值 VRAM ~2.8-3.5GB。适合本地关键镜头渲染，但不是整个项目的核心。 |
| **Wan2.2 TI2V-5B：首测基线** | 两份官方文档的口径值得区分：Wan 官方脚本示例写的是至少 24GB；ComfyUI 原生卸载模板称 8GB 有望跑起来。是不同执行配置，不能把低显存的可运行性和另一套配置的速度合并承诺。社区 8GB 案例也报告了接镜色差。 |
| **HunyuanVideo-1.5：低成本对照** | 官方最低 14GB 的前提是模型卸载，且有 480p I2V 步数蒸馏版本。适合在约 16GB 档与 Wan 跑相同镜头，比较一次可用率，而不只比单次速度。 |
| **LTX-2：同场景多镜头对照** | 官方 ComfyUI 工作流支持原生多镜头，适合试连续对话或同场景转机位；不建议首版用它整集直出。Reddit 同片逐镜重制对比显示接镜有改善，但仍遇到景别偏离、身份漂移和内存压力。 |

### 7.5 失败就整条重跑（新增）

**问题**：改第 4 镜，只重做第 4 镜和受影响的时间线。

**解决方案**：
- 每个镜头保存**输入资产版本、模型版本、工作流版本、候选结果和已选结果**
- 改第 4 镜，只重做第 4 镜和受影响的时间线
- 切后端时，如果新模型没有首尾帧能力，就明确提示，而不是静默丢掉尾帧
- Temporal 能恢复执行进度，但渲染扣费和发布仍需业务侧去重
- **最有说服力的验收**：主动杀掉渲染进程，再恢复；替换一个镜头，确认其余已选镜头未重算

### 7.6 素材和发布（修订版）

**问题**：素材爬取和发布如何不踩坑？

**解决方案**：
- **首版素材只接用户素材库 + 一个官方库存接口**（如 Pexels 视频 API）
- 入库记录来源、授权信息和文件指纹
- 先筛画幅、长度和使用范围，再按镜头意图排序
- **发布先交付预览、封面和导出包，再只接一个平台**
- 以抖音为例，官方创建视频接口明确区分创建和审核，所以产品状态至少要区分 **待确认 / 已提交 / 审核中 / 已公开 / 失败**
- **不把"抓到"和"发出"算成功**

### 7.7 Tela 集成边界（新增）

**问题**：Tela 是本地关键镜头渲染器，不是整个项目的核心。需要明确集成边界。

**解决方案**：
- **Tela 是外部渲染器**，不打包运行时/权重
- **Tela 是 BUSL-1.1 许可**，个人/学术/年收入 <$1M 免费；托管推理 API 或 ≥$1M 需要商业许可
- **pi-H3 是 MiniMax H3 Community License Agreement**，美国/欧盟/英国/韩国是排除地区
- **Tela 支持 GPU**：NVIDIA RTX 30/40/50 系列（sm_86 Ampere, sm_89 Ada Lovelace, sm_120/sm_121）；sm_80（A100）不支持
- **Tela 模型根目录**：`$TELA_MODELS`（默认 `~/.tela/models`），`$COMFYUI_MODELS` 回退
- **Tela 权重**：~21GB INT8 每检查点；DWD 与预量化 INT4/NVFP4 基础和滑动窗口不兼容
- **Tela 原生音频 = 环境音候选**，不是对白；对白仍走独立 TTS（CosyVoice）
- **时间线仍由 StoryVision 持有**，FFmpeg 做最终剪辑

**Tela PoC 验证方案**：
- **样本**：《停电后的红信封》7镜/41秒 shot list
- **选择**：递信封/还信封两镜头
- **对比**：Tela vs Wan，各跑 2-3 次
- **参数**：~3s/480p/竖屏
- **测量**：提交→MP4 等待、冷启动、VRAM/RAM 峰值、每接受镜头总时间
- **验收**：人物没换、信封没拆、交接顺序拍对
- **决策**：如果 Tela 让难镜头更容易一次过 → 提升为主后端；如果只是采样更快但废片更多 → 保留为可选后端

---

## 八、开源项目选型总结（修订版）

### 8.1 核心依赖项目（Stars 为 2026-12-15 查证值）

| 项目 | 用途 | Stars | 协议 | 选择理由 |
|------|------|-------|------|----------|
| [Instructor](https://github.com/567-labs/instructor) | 结构化输出 | 14.2k | MIT | 强制 LLM 输出可校验的镜头单 JSON |
| [Promptfoo](https://github.com/promptfoo/promptfoo) | 提示词评测 | 26.1k | MIT | A/B 测试：便宜模型一次结构化输出 vs PenShot 多阶段分镜 |
| [Qwen-Image-2.1](https://github.com/QwenLM/Qwen-Image-2.1) | 图像生成 | 2.3k | Apache-2.0 | 7B 参数，原生 2K，RGBA 透明通道，10 张参考图 |
| [Tela](https://github.com/sfumato-ai/tela) | 视频生成（本地） | 2049 | BUSL-1.1 | **新增**：Bare-metal C++20/CUDA，FL2VA 首尾帧，pi-H3 1.5 加速，8GB 显存可跑 |
| [Wan2.2](https://github.com/Wan-Video/Wan2.2) | 视频生成（云端） | 18.8k | Apache-2.0 | 阿里出品，中文最好，支持首尾帧，TI2V-5B 混合模型 |
| [HunyuanVideo-1.5](https://github.com/Tencent-Hunyuan/HunyuanVideo-1.5) | 视频生成（对照） | 4.6k | - | 腾讯出品，14GB 最低，480p I2V 步数蒸馏 |
| [LTX-2](https://github.com/Lightricks/LTX-2) | 视频生成（对照） | 8.1k | - | Lightricks 出品，原生多镜头 |
| [CosyVoice](https://github.com/QwenAudio/CosyVoice) | TTS | 24.7k | Apache-2.0 | 阿里出品，多语言语音生成 |
| [Qwen3-VL](https://github.com/QwenLM/Qwen3-VL) | 视觉验收 | 20.3k | - | 阿里出品，多模态理解 |
| [FFmpeg](https://github.com/FFmpeg/FFmpeg) | 视频剪辑 | 62.2k | LGPL/GPL | 工业级剪辑能力 |
| [OpenTimelineIO](https://github.com/AcademySoftwareFoundation/OpenTimelineIO) | 时间线交换 | 1.9k | Apache-2.0 | Academy Software Foundation 项目 |
| [MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo) | 短视频框架（基线） | 99.7k | MIT | 中文配音、字幕、库存素材成片基线 |
| [OpenMontage](https://github.com/calesthio/OpenMontage) | 素材检索（研究） | 39.5k | - | 素材检索、语义排序和时间线研究 |
| [Toonflow](https://github.com/HBAI-Ltd/Toonflow-app) | AI 短剧工具（体验基线） | 24475 | MIT | **新增**：角色资产、分镜、预演和按镜头生成同一工作台 |
| [social-auto-upload](https://github.com/docker-easyconnect/social-auto-upload) | 多平台发布 | 9k+ | - | 支持国内主流平台 |
| [Temporal](https://github.com/temporalio/temporal) | 任务恢复（后续） | 24.6k | MIT | 多机、长任务上线后评估 |

### 8.2 为什么这些项目比同类更适合（修订版）

**Instructor + Promptfoo vs LiteLLM**：
- LiteLLM 解决"多模型接入"，但不解决"输出质量"
- Instructor 强制结构化输出，Promptfoo 做 A/B 测试
- **多智能体只有在成片采纳率或返工时间上有明确收益，才值得留在默认路径**

**Qwen-Image-2.1 vs 其他图像模型**：
- 7B 参数，消费级显卡可跑
- 原生 2K 输出，RGBA 透明通道
- 支持最多 10 张参考图编辑
- ComfyUI 原生工作流

**Tela vs 其他视频模型**：
- **新增**：Bare-metal C++20/CUDA 推理引擎，零 Python 依赖，单二进制文件
- 支持 MiniMax-H3，FL2VA 首尾帧控制（`--first-frame`、`--last-frame`）
- pi-H3 1.5 加速：pi-Flow v2 少步蒸馏 + DWD（Decoding Without a Decoder），跳过 VAE 解码器
- 8GB 显存可跑：社区实测 RTX 4060 Laptop 8GB，512² turbo 4-step ~194s，768² ~412s；峰值 VRAM ~2.8-3.5GB
- **注意**：Tela 是 BUSL-1.1 许可，个人/学术/年收入 <$1M 免费；托管推理 API 或 ≥$1M 需要商业许可
- **注意**：pi-H3 是 MiniMax H3 Community License Agreement，美国/欧盟/英国/韩国是排除地区

**Wan2.2 vs HunyuanVideo-1.5 vs LTX-2**：
- Wan2.2 中文支持最好（阿里出品）
- 支持首尾帧控制（14B 模板）
- TI2V-5B 混合模型：一个模型同时支持 T2V 和 I2V
- HunyuanVideo-1.5 适合低成本对照（14GB 最低）
- LTX-2 适合多镜头对照（原生多镜头）

**MoneyPrinterTurbo vs ShortGPT**：
- MoneyPrinterTurbo 架构更清晰（MVC）
- 支持模型更多（100+ vs ShortGPT 有限）
- 社区更活跃（99.7k stars）
- **适合当中文配音、字幕、库存素材成片的基线**

**OpenMontage vs 其他**：
- 值得研究的是素材检索、语义排序和时间线
- **不是把整套 Agent 当核心依赖**

**Toonflow vs 其他**：
- **新增**：已把角色资产、分镜、预演和按镜头生成做进同一工作台
- 是很好的体验基线：用户应能先换关键帧、再重做这一镜，而不是回到开头重跑
- **注意**：Toonflow 是 MIT 许可，24475 stars，TypeScript 开发

---

## 九、验证方案（新增）

### 9.1 三组盲评

**如果只做一轮验证，建议拿 12 段中文样本做三组盲评**：

| 组别 | 方案 | 说明 |
|------|------|------|
| **A** | 原 PRD 的纯文生视频 | 全片扩散模型生成 |
| **B** | 定妆关键帧 + 图生视频 | 先锁定关键帧，再让图动起来 |
| **C** | 定妆关键帧 + 只动画化关键镜头 | 首版默认方案 |

**样本覆盖**：单人、双人交接道具、跨场景三类

**控制变量**：三组用相同的成片时长、旁白和返工预算

### 9.2 比较指标

| 指标 | 说明 |
|------|------|
| **首版成片采纳率** | 第一版成片被采纳的比例 |
| **跨镜头连续性** | 镜头间人物、服装、场景的一致性 |
| **修到能发的人工分钟数** | 从第一版到可发布版本的人工修片时间 |
| **每条可用成片的总成本** | 计入排队、废片、重试和渲染 |

**先用这轮结果决定默认路线，再决定要不要上 LTX、Temporal 或多平台发布。**

### 9.3 Tela PoC 验证方案（新增）

**样本**：《停电后的红信封》7镜/41秒 shot list

**选择**：递信封/还信封两镜头

**对比**：Tela vs Wan，各跑 2-3 次

**参数**：~3s/480p/竖屏

**测量**：
- 提交→MP4 等待
- 冷启动
- VRAM/RAM 峰值
- 每接受镜头总时间

**验收**：人物没换、信封没拆、交接顺序拍对

**决策**：
- 如果 Tela 让难镜头更容易一次过 → 提升为主后端
- 如果只是采样更快但废片更多 → 保留为可选后端

---

## 十、风险与对策（修订版）

| 风险 | 影响 | 对策 |
|------|------|------|
| 国产大模型镜头单质量不稳定 | 视频质量差 | Instructor 结构化输出 + Promptfoo A/B 测试 |
| 视频生成模型 VRAM 不足 | 无法本地部署 | 支持 API 调用（如 fal.ai）；HunyuanVideo-1.5 低成本对照 |
| 人物换脸、服装漂移 | 成片质量差 | 定妆关键帧 + 首尾帧控制 + ReferenceOnly + IP-Adapter Face |
| 全片扩散模型成本不可控 | 预算超支 | 只给关键镜头生成视频；预算控制模块 |
| 失败就整条重跑 | 返工成本高 | 镜头级返工模块；每个镜头独立任务 |
| 素材爬取版权风险 | 法律风险 | 首版只接用户素材库 + Pexels API；记录来源和授权 |
| 发布平台 API 变更 | 发布失败 | 适配层隔离 + 监控告警；区分"待确认/已提交/审核中/已公开/失败" |
| **Tela 许可风险** | **法律风险** | **新增**：Tela 是 BUSL-1.1 许可，个人/学术/年收入 <$1M 免费；托管推理 API 或 ≥$1M 需要商业许可 |
| **pi-H3 许可风险** | **法律风险** | **新增**：pi-H3 是 MiniMax H3 Community License Agreement，美国/欧盟/英国/韩国是排除地区 |

---

## 十一、成功指标（修订版）

| 指标 | 目标 | 测量方式 |
|------|------|----------|
| 镜头单生成准确率 | >80% | 人工评估 |
| 定妆关键帧生成成功率 | >90% | 自动统计 |
| 首个完整预览耗时 | <5分钟/章节 | 自动计时 |
| 首条可用成片耗时 | <30分钟/章节 | 自动计时（计入排队、废片、重试和渲染） |
| 修到能发的人工分钟数 | <10分钟/章节 | 人工计时 |
| 每条可用成片的总成本 | <1元/章节 | 自动统计 |
| 跨镜头连续性 | 盲评评分 >3.5/5 | 三组盲评 |
| 首版成片采纳率 | >60% | 三组盲评 |

---

## 十二、附录

### 12.1 参考项目链接

- [Instructor](https://github.com/567-labs/instructor)
- [Promptfoo](https://github.com/promptfoo/promptfoo)
- [Qwen-Image-2.1](https://github.com/QwenLM/Qwen-Image-2.1)
- [Tela](https://github.com/sfumato-ai/tela)
- [Wan2.2](https://github.com/Wan-Video/Wan2.2)
- [HunyuanVideo-1.5](https://github.com/Tencent-Hunyuan/HunyuanVideo-1.5)
- [LTX-2](https://github.com/Lightricks/LTX-2)
- [CosyVoice](https://github.com/QwenAudio/CosyVoice)
- [Qwen3-VL](https://github.com/QwenLM/Qwen3-VL)
- [FFmpeg](https://github.com/FFmpeg/FFmpeg)
- [OpenTimelineIO](https://github.com/AcademySoftwareFoundation/OpenTimelineIO)
- [MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo)
- [OpenMontage](https://github.com/calesthio/OpenMontage)
- [Toonflow](https://github.com/HBAI-Ltd/Toonflow-app)
- [social-auto-upload](https://github.com/docker-easyconnect/social-auto-upload)
- [Temporal](https://github.com/temporalio/temporal)
- [Pexels Video API](https://www.pexels.com/api/documentation/#videos-search)
- [抖音开放平台](https://open.douyin.com/platform/resource/docs/openapi/video-management/douyin/create/create-video/)

### 12.2 本地逆向资源

- REA: `/home/user/Dev/Projects/rea/rea_01`
- reverse-skill: `/home/user/Dev/Projects/rea/rea_02/reverse-skill`

### 12.3 关键文档链接

- [Tela CLI 文档](https://github.com/sfumato-ai/tela/blob/main/docs/cli.md)
- [Tela FL2VA 首尾帧控制](https://github.com/sfumato-ai/tela#6-first-frame--firstlastframe-conditioning-fl2va)
- [Tela pi-H3 1.5 加速](https://github.com/sfumato-ai/tela#decoder-free-pi-h3-15)
- [Wan2.2 ComfyUI 官方工作流](https://docs.comfy.org/tutorials/video/wan/wan2_2)
- [Qwen-Image-2.1 ComfyUI 原生工作流](https://blog.comfy.org/p/qwen-image-21-in-comfyui-open-weight)
- [Wan VACE 参考图和控制视频模板](https://github.com/Comfy-Org/docs/blob/main/tutorials/video/wan/vace.mdx)
- [FFmpeg 滤镜文档](https://www.ffmpeg.org/ffmpeg-filters.html)
- [OpenTimelineIO 适配器能力矩阵](https://opentimelineio.readthedocs.io/en/v0.18.1/tutorials/feature-matrix.html)
- [Temporal 重试与幂等文档](https://docs.temporal.io/develop/python/best-practices/error-handling)
- [ComfyUI 队列与历史 API](https://docs.comfy.org/development/comfyui-server/comms_routes)

### 12.4 Reddit 正反案例

- [一位创作者用定妆、角色 LoRA 和首尾帧做了 30 秒短片](https://www.reddit.com/r/comfyui/comments/1y7af2v/last_light_a_30s_photoreal_short_made_with_only/)
- [另一位用户用 Wan2.2 I2V 仍遇到明显的面部漂移](https://www.reddit.com/r/comfyui/comments/1uhrv93/facial_featuresexpression_drift/)
- [Wan2.2 8GB VRAM 测试](https://www.reddit.com/r/comfyui/comments/1n4e35i/wan_22_test_on_8gb/)
- [LTX-2 同片逐镜重制对比](https://www.reddit.com/r/comfyui/comments/1vo6enw/same_247_minidocumentary_rebuilt_shotforshot_with/)

### 12.5 Tela 8GB 显存实测（新增）

- [Kinoloom 研究文档：MiniMax H3 on 8 GB](https://github.com/harlixay7/Kinoloom/blob/main/docs/research/VIDEOLAB_01_H3_STREAMING_AND_8GB_LIMITS.md)
- [animede/Diffusers_minimax-h3：8GB 显存实测](https://raw.githubusercontent.com/animede/Diffusers_minimax-h3/main/README.md)

---

**文档结束**