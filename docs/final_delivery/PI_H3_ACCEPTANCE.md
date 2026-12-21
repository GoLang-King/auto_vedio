# pi-H3 1.5 验收

## 一 · 模型身份

| 项 | 值 |
|---|---|
| 运行时 | tela 0.5.21（sfumato，abi v5） |
| 基座 checkpoint | `diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors`（20,970,379,616 B） |
| 加速 adapter | `dwd_adapters/pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors`（2,192,176,240 B） |
| 文本编码器 | `text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors`（27,141,342,152 B） |
| 视频 VAE | `vae/minimax_h3_video_vae_int8_convrot.safetensors`（2,811,065,184 B） |
| 音频 VAE | `vae/minimax_h3_audio_vae_fp32.safetensors`（605,254,808 B） |

pi-H3 1.5 是 **DWD（分布化权重蒸馏）2-step adapter**，不是独立模型。它必须挂在
FL2VA 基座上运行，通过 `--dwd-adapter <绝对路径>` 显式加载 —— `dwd_adapters/`
不在 tela 的自动扫描目录内，写别名会被静默忽略并回退到多步采样。

## 二 · 生效证据

真实推理命令（阶段 6，每镜一次）：

```
tela render \
  --checkpoint minimax_h3_fl2va_pruned_int8_convrot \
  --dwd-adapter /home/user/.tela/models/dwd_adapters/pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors \
  --text-encoder qwen3vl_32b_minimax_h3_int8_convrot \
  --vae minimax_h3_video_vae_int8_convrot \
  --audio-vae minimax_h3_audio_vae_fp32 \
  --cfg 1.0 --sampler piflow --steps 8 \
  --width 480 --height 864 --frames 97 --fps 24 \
  --ref <keyframe>:prompt --refmod sv_C1:0.8 \
  -o <out>
```

三条判据：

1. `--cfg 1.0` + `--sampler piflow` 只在 2-step DWD 路径下合法，多步采样器配
   `cfg 1.0` 会直接报错 —— 命令能跑通即证明 adapter 已挂载。
2. 单镜墙钟 68–110s（480×864 / 97 帧 / 8 步，冷跑含模型加载）。同尺寸多步采样
   实测 >400s，时间差本身是 adapter 生效的旁证。
3. `logs/performance.json` 记录 `gpu_seconds=1222.2`、`peak_vram_gib=5.95`，
   与 8GB 卡上 2-step 路径的显存画像一致。

## 三 · 本次 E2E 实测

| 指标 | 值 |
|---|---|
| 镜头数 | 7（S01–S07） |
| 关键帧 | 7 张，全部真实文生图 |
| 片段 | 7 段，全部真实图生视频 |
| 单镜耗时 | 68s – 110s（冷跑，含模型加载） |
| 片段总 GPU | 614.4s |
| 全链路 GPU | 1222.2s |
| 显存峰值 | 5.95 GiB |
| 原生音频 | 每段含 32kHz 立体声 H3 音轨，已抽为环境音层 |

## 四 · 参数支持实测

| 参数 | 支持 | 实测结论 |
|---|---|---|
| `--ref X:prompt` | 是 | 参考图只进提示词编码器，服装/轮廓可保持，人脸漂移明显 |
| `--ref X`（latent） | 是 | 参考图进 latent 空间，一致性更强，显存 +0.4GiB，速度 -12% |
| `--refmod NAME[:strength[:copies]]` | 是 | 需先 `tela refmod --ref X.png -o NAME --concept character --retention 0.9` 构建 |
| `--upscaler` / `--latent-upscaler` | 存在但不可用 | 需要超分权重文件，本机 `~/.tela/models` 下无任何 upscaler 权重 |
| `--cfg` < 1.0 | 否 | DWD 2-step 路径要求 1.0 |

`refmod` 构建实测：`sv_C1.safetensors` 156KB，1158ms；`sv_C2.safetensors` 同规格。
构建产物落在 `~/.tela/models/refmods/`，跨任务复用。

## 五 · 未破坏清单

- 未替换、未删除、未覆盖任何原始权重文件（字节数与 `MODEL_AUDIT.md` 记录一致）。
- `storyvision.yaml` 的 `video.checkpoint` / `video.dwd_adapter` 指向未改动。
- 新增的 `--refmod` 走可选路径：`refmods` 列表为空时命令与改造前逐字相同。
- 53 项原有测试全部保持通过（新增 16 项，合计 69 项）。