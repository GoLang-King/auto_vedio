# V13 GitHub 候选研究与实际验证

GitHub 元数据于 2026-12-26 查询，官方 README 于 2026-12-27 读取。Star 为对应查询时值，数据与官方源码证据分别保存在 outputs/recovery/v13/github-research.json 和 research-0.json 至 research-5.json。

## 视频理解

| 项目 | Stars | 最近推送 UTC | 代码许可元数据 |
|---|---:|---|---|
| [QwenLM/Qwen3-VL](https://github.com/QwenLM/Qwen3-VL) | 20370 | 2026-01-30T04:47:30Z | Apache-2.0 |
| [OpenGVLab/InternVL](https://github.com/OpenGVLab/InternVL) | 10177 | 2025-09-22T01:36:48Z | MIT |
| [DAMO-NLP-SG/VideoLLaMA3](https://github.com/DAMO-NLP-SG/VideoLLaMA3) | 1194 | 2025-08-14T06:52:30Z | Apache-2.0 |

## TTS

| 项目 | Stars | 最近推送 UTC | 代码许可元数据 |
|---|---:|---|---|
| [bilibili/GPT-SoVITS](https://github.com/bilibili/GPT-SoVITS) | 65494 | 2026-11-11T16:26:18Z | MIT |
| [QwenAudio/CosyVoice](https://github.com/QwenAudio/CosyVoice) | 24970 | 2026-12-11T07:28:19Z | Apache-2.0 |
| [index-tts/index-tts](https://github.com/index-tts/index-tts) | 25681 | 2026-09-29T16:06:53Z | NOASSERTION |

## 视频拟音

| 项目 | Stars | 最近推送 UTC | 代码许可元数据 |
|---|---:|---|---|
| [hkchengrex/MMAudio](https://github.com/hkchengrex/MMAudio) | 2467 | 2026-02-23T06:09:19Z | MIT |
| [open-mmlab/FoleyCrafter](https://github.com/open-mmlab/FoleyCrafter) | 675 | 2026-06-15T04:39:18Z | Apache-2.0 |
| [Tencent-Hunyuan/HunyuanVideo-Foley](https://github.com/Tencent-Hunyuan/HunyuanVideo-Foley) | 1115 | 2025-09-28T17:48:49Z | NOASSERTION |

## 口型

| 项目 | Stars | 最近推送 UTC | 代码许可元数据 |
|---|---:|---|---|
| [TMElyralab/MuseTalk](https://github.com/TMElyralab/MuseTalk) | 7366 | 2026-12-17T04:11:30Z | MIT |
| [bytedance/LatentSync](https://github.com/bytedance/LatentSync) | 6462 | 2025-06-20T07:36:58Z | Apache-2.0 |
| [Rudrabha/Wav2Lip](https://github.com/Rudrabha/Wav2Lip) | 13315 | 2025-06-22T02:41:21Z | 未返回 |

## 选型与许可证核验

Qwen3-VL 2B Q4_K_M 与 F16 mmproj 已按固定 Hugging Face revision 下载，两个权重的 SHA 均与官方 LFS 对齐。使用官方 llama.cpp b13721 Vulkan 发布包，发布包 SHA 与 GitHub digest 对齐。单图与顺序多图在本机真实运行。多图倒序组粉色物体标签准确率只有 40%，因此候选仍处于实验状态。逐帧独立观测组三组均 5/5 命中，这项小样本结果只涉及可见颜色与物体标签。

InternVL 与 VideoLLaMA3 尚未安装或实测。当前 8GB 单卡同时承担 Ref2VA，模型加载、依赖与质量代价仍待对照，不能仅凭 Star 选定。

MMAudio README 给出的推理显存约 6GB，代码 MIT，checkpoint 明确为 CC-BY-NC 4.0。仓库代码许可不能覆盖模型权重的商业使用限制。尚未下载或实际拟音。FoleyCrafter 与 HunyuanVideo-Foley 的当前权重条款和本机依赖成本仍待核验。

MuseTalk 官方说明曾在 RTX 3050 Ti 4GB、fp16 模式生成 8 秒视频约 5 分钟。这是上游结果，本机尚未复现。LatentSync 官方给出 1.5 最低 8GB、1.6 最低 18GB；本机 8GB 仍需要桌面与其他服务余量。Wav2Lip 的商业权利需单独确认。三者均未被设为默认生产口型。

CosyVoice 当前 README 区分开源模型与独立付费 API，本轮只研究开源路径。IndexTTS 当前使用 bilibili Model Use License，商业用法需核对协议，不能按第三方 Apache 标注直接采用。GPT-SoVITS 尚未执行声线与硬件对照。现有 Edge 预设声线继续用于已授权的既有声音路径。

以上候选属于模型或算法库。项目已有 video-storyboard Skill 保留固定提交与上游许可，新增项目 Skills 使用真实 CLI/API 路由。小说改编、摄影、连续性、剪辑、质量检测和性能 Skills 的三候选覆盖与安装实测仍未完成。

## 已知研究限制

当前记录包含仓库推送日期和 README blob SHA。每个候选的最新提交、发布版本、全部依赖成本与实际影视成片对照尚未齐备。此记录不构成最终集成验收。
