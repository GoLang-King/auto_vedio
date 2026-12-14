# 架构变更（本轮）

## 一句话

管线从「文字 → 灰底占位帧 → Ken Burns 预览」升级为「文字 → 真实生成关键帧 → 图生视频 → 配音 → 自动剪辑 → 内容 QC」，全部在本机 8GB 显存内完成。

## 新增分层

```
src/storyvision/
├── core/director/            新增 · 故事理解层
│   ├── bible.py              Character / Scene / Shot / StoryBible（pydantic）
│   └── analyze.py            LLM 导演分析 + 结构完整性校验
├── core/backends/
│   └── image_base.py         新增 · 图像后端抽象（ImageRequest/ImageResult）
├── core/editors/             新增 · 剪辑层
│   ├── subtitle.py           SRT / ASS 生成，旁白与对白分样式
│   └── assemble.py           归一化 / xfade / 混音 / 烧字幕 / 封面 / 底噪
├── core/acceptance/
│   └── quality.py            新增 · 内容级 QC
├── core/taskstore.py         新增 · 任务断点续跑
├── core/pipeline/
│   └── production.py         新增 · 完整生产管线
└── plugins/
    ├── vision_tela.py        新增 · tela 文生图（image_backend）
    ├── tts_edge.py           新增 · edge-tts 配音（tts_backend）
    └── video_tela.py         增强 · 自定义尺寸 / 种子 / PATH 兜底 / 显存上报
```

## 数据流

```
故事文本
  │
  ├─ analyze.py ──► StoryBible ──► input/bible.json
  │                   ├ characters[]（id/性别/外貌/服装/负面特征）
  │                   ├ scenes[]（空间/光线/色调）
  │                   └ shots[]（景别/机位/运动/image_prompt/video_prompt/台词）
  │
  ├─ vision_tela ──► characters/C1.png        定妆图（中性背景全身）
  ├─ vision_tela ──► scenes/S1.png            场景概念图（无人）
  ├─ vision_tela ──► keyframes/S01.png        关键帧（--ref 挂角色与场景，保一致性）
  │
  ├─ tts_edge ─────► audio/S01_narration.mp3  旁白（固定旁白音色）
  │                  audio/S03_d0.mp3         对白（按角色性别+声线固定音色）
  │
  ├─ 时长决策 ─────► shot_dur = clamp(max(导演规划, 音频+0.5s), 1.5, 14)
  │                  超长则 atempo 轻度压缩（≤1.3x）防台词被切
  │
  ├─ video_tela ───► generated_clips/S01.mp4  图生视频（H3 + pi-H3 2step DWD）
  │                  失败则降级关键帧 zoompan，并在 errors 里标注
  │
  ├─ assemble.py ──► tmp/norm/*.mp4           统一分辨率/帧率/时长
  │                  tmp/video_noaudio.mp4    xfade 串联（cut/fade/dissolve 混用）
  │                  audio/S01_mix.wav        每镜混音
  │                  audio/full_mix.wav       全局铺轨
  │                  audio/ambient.wav        棕噪声底噪
  │
  ├─ subtitle.py ──► subtitles/subtitle.ass   全局时间轴，含片名卡
  │                  subtitles/subtitle.srt
  │
  ├─ assemble.py ──► final/final.mp4          H.264 + AAC，loudnorm -16 LUFS
  │                  cover/cover.jpg
  │
  └─ quality.py ───► qc/qc_report.json/.md    16 项检查
```

## 关键设计决策

**1. 图像生成不引入新模型**

`tela` 的 `render` 子命令本身支持 `-o out.png` 出静帧。实测单张 480×864 耗时 23.7–26.6s、峰值显存 5.93–6.08 GiB，已在 8GB 卡上验证。因此没有安装 diffusers / 下载 SDXL，复用已有的 20.97GB FL2VA INT8 权重。省下约 15GB 磁盘与一次完整的 CUDA 环境搭建。

**2. 角色一致性用 `--ref ...:prompt`**

tela 的 `--ref` 支持三种模式。`:prompt` 只把参考图送进提示词编码器，不占 VAE 潜空间，在 8GB 卡上比 `latent` 模式省显存。代价是外观一致性弱于 latent 模式，但配合「角色外貌描述强制拼进 prompt」可以接受。

**3. 提示词顺序按注意力权重排**

早期实现把风格串和场景长描述放最前，导致 `特写` 镜头被渲染成整间空走廊（实测 S02 该出「手持铜钥匙特写」，实际出了全景走廊）。改为：主体 → 景别机位 → 角色外观 → 场景名 → 风格，并对特写追加 `wide shot, full room` 负面词。

**4. 镜头时长由音频反推，不由导演拍脑袋**

TTS 先跑，拿到真实音频长度后再决定镜头时长。否则会出现「导演说 3 秒、旁白念了 5.4 秒」的截断。超出上限时用 atempo 轻度压缩而不是硬切。

**5. 分镜 QC 做结构校验，不做主观评判**

`_enforce_director_rules()` 检查：镜头数 ≥3、shot_id 唯一、景别至少 2 种、每镜有 image_prompt、duration ∈ (0,12]、场景 ID 存在、角色 ID 存在。不合格直接抛错并把错误喂回模型重试，而不是静默放行。**没有**做「是否偏离原著」这类需要人判断的检查——那部分交给 `qc_report` 里的人工复核项。

**6. 占位图从生产路径移除**

`novel2video.py` 的 `_placeholder_frame()` 路径仍然存在但只在 `render_key_shots=False` 的预览模式使用。`production.py` 完全没有占位图分支：关键帧生成失败 → 该镜头标记失败并写入 `errors`，不会悄悄拿灰图顶替。

## 配置变化

`storyvision.yaml` 新增 `tela.checkpoint` / `tela.dwd_adapter` / `tela.steps`，LLM 段新增 `api_key`（默认取本地 relay）。图像与 TTS 后端通过 `ProductionOptions` 传入，不写死在导演或剪辑模块里。

## 不兼容变更

无。`novel2video` 命令保持原样可用；新增的是 `produce` / `qc` / `tasks` 三个子命令。
