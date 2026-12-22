# StoryVision V11.0 视觉质量增强模块（`storyvision.visual_quality`）集成说明

> 分支：`integration/antigravity-v11-visual-quality`  
> 目标：供 Codex 统一审核、合并至 `develop` 并部署至正式环境（`127.0.0.1:8767`）。

## 1. 模块边界与代码所有权

新增能力全部封装在独立命名空间：

- `src/storyvision/visual_quality/`
  - `gpu_lock.py`：跨进程 GPU 推理锁与实时显存探测
  - `profiles.py`：A（现代都市真人）/ B（二维手绘动画）/ C（真人文艺电影）/ `auto` / `off` 风格策略与等比分辨率规划
  - `models.py`：开源免登录超分模型注册表与 Spandrel FP16 分块推理引擎
  - `temporal.py`：DIS 光流运动补偿时序稳定器、风格精修与口型区域保护（`MouthRegionGuard`）
  - `encoding.py`：零中间 JPEG 压缩的 rawvideo RGB24 管道直写高质量 H.264/H.265 编码器
  - `engine.py`：统一入口 `enhance_video()`、`enhance_image()`、`VisualQualityConfig`、`EnhancementResult`
  - `metrics.py`：空间细节、过锐振铃、暗部层次、光流时序闪烁与 PSNR/SSIM/LPIPS 评测及对照拼图/并排视频生成
  - `api.py`：独立 FastAPI 路由 `/api/visual-quality/{status,enhance,evaluate}`

最小共享文件改动（不触碰口型同步、TTS、音频时间轴与混音模块）：

1. `src/storyvision/core/postprocess/upscale.py`：在 `upscale_video()` 新增可选参数 `engine="ffmpeg"|"ai"`、`style="auto"|"urban_live"|"anime_2d"|"art_film"`、`preserve_mouth_region=False`；默认 `engine="ffmpeg"`，100% 保持既有行为向后兼容。
2. `src/storyvision/api/app.py`：末尾以 `try/except` 方式挂载 `visual_quality_router`，无可选依赖时零影响。
3. `pyproject.toml`：新增可选依赖组 `[project.optional-dependencies].visual-quality`，不污染基础核心依赖。

## 2. 跨进程 GPU 资源协调协议（必读）

本机仅有一张 **RTX 4060 8GB**，且常驻 `tela serve` 占用约 **5.2 GB** 显存。
双方必须共同遵守以下跨进程锁协议：

- **锁文件路径**：`/home/user/.cache/storyvision/gpu-inference.lock`（支持环境变量 `STORYVISION_GPU_LOCK` 覆盖）。
- **锁机制**：Linux 内核级 `fcntl.flock(fd, LOCK_EX)` 独占锁，进程异常退出自动释放，不会留下死锁。
- **使用方式**（Codex 侧口型同步 / Tela 推理可直接复用）：

```python
from storyvision.visual_quality import acquire_gpu_lock

with acquire_gpu_lock(owner="codex-lipsync", timeout_s=300.0) as gpu:
    # 此时保证无其他视觉增强/Tela 推理在抢占 GPU
    ...
```

## 3. 与 Codex 口型同步（MuseTalk / Lip-Sync）的兼容接口与执行顺序

### 推荐执行顺序

1. **首选顺序（先口型同步 → 后视觉增强，开启口型保护）**：
   - 原因：口型同步模型（如 MuseTalk V1.5）通常在 256×256 人脸裁剪上重绘嘴部区域，若先超分到 1080p 再做口型同步，会导致嘴部区域分辨率骤降并出现贴片边界。
   - 因此应在原生分辨率完成口型同步后，调用 `enhance_video(..., preserve_mouth_region=True)`：
     - 整帧由 AI 超分并做光流时序稳像，消除嘴部贴片接缝；
     - `MouthRegionGuard` 对检测到的下半脸嘴部区域与原图高质量 Lanczos 插值做柔边混合（默认 35% 原口型权重），确保**不改写已同步的嘴唇开合形态**。
2. **严格硬约束保证**：
   - `enhance_video()` 保证输出视频与输入视频的**帧数、帧率（分数形式 `r_frame_rate`）、时长、宽高比**完全一致；
   - 默认 `preserve_audio=True` 使用 `-c:a copy` 无损透传原始音轨，绝不偏移音频时间轴。

## 4. 三大工作台统一调用示例

小说生视频、素材生视频、AI 自动剪辑可直接调用同一底层接口：

```python
from pathlib import Path
from storyvision.visual_quality import VisualQualityConfig, enhance_video

result = enhance_video(
    src=Path("shot_raw.mp4"),
    dst=Path("shot_720p_enhanced.mp4"),
    config=VisualQualityConfig(
        style="urban_live",        # auto | urban_live | anime_2d | art_film | off
        resolution="720p",         # original | 720p | 1080p | custom
        codec="h264",              # h264 | h265
        preserve_mouth_region=True,
    ),
)
```

或直接复用 `storyvision.core.postprocess.upscale.upscale_video(..., engine="ai", style="urban_live")`。
