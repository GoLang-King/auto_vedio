# StoryVision V15.0 — 导演与 6 层视频理解引擎基准报告

> 核心实现：`src/storyvision/v15/video_understanding.py`
> 正式 API：`POST /api/v15/understand`
> 实测产物：`artifacts/v15.0/understanding/ref_lying_explodes/six_layer_understanding.json`

## 1. 现有理解缺陷审计与 6 层架构重构

旧链路存在抽帧过少、丢失镜内动作过程、音频未进入导演决策、以及易将多图输入混同为原生视频理解的问题。V15.0 重构为 6 层结构化流水线：
1. **镜头边界识别**：0.2s 粒度 HSV 直方图相关 + 亮度跃变识别硬切与渐变转场。
2. **镜内自适应密集抽帧**：每镜抽取 3–4 帧保存至 `dense_frames/`，完整保留起止动作过程。
3. **人物与运动追踪**：YuNet 检测人脸数变化轨迹 + 镜内 Farneback 光流运动分级（`high_action` / `moderate_motion` / `quiet_or_static`）。
4. **音频事件分析**：16kHz 单声道 0.25s 滑窗 RMS 分段，提取对白/音效活跃区间与静默留白区间。
5. **导演大模型因果分析**：调用本地 `qwen4-35b-a3b`（`127.0.0.1:8899`），**显式声明 `native_video_input_claimed: false` 与 `input_mode: "structured_temporal_metrics_and_audio_events"`**，绝不虚报原生视频输入。
6. **结构化分镜输出**：输出每镜时间码、运动级别、人脸轨迹、音频节拍与下镜衔接条件。

## 2. 对《说谎你就会爆炸》（89.65s）的真实 6 层理解实测结果

- 实测耗时：`18s`（含 18 个核心镜头切点 + 密集抽帧 + 音频活跃段 + 本地 `qwen4-35b-a3b` 剪辑节奏提炼）。
- 提炼出的核心可复用影视规律：
  1. 开场前 4 镜快切（平均 3.7s）快速建立创意机制；
  2. 人数密度变化（`3 → 1 → 4 → 10 → 2 → 1`）控制群像爆发与 2 人核心对峙节奏；
  3. 67% 进度处设置高潮长镜头 + 随后短促 `moderate_motion` 呼吸缓冲；
  4. 结尾 12.8s 音频节拍收束形成余韵留白反转。
