# 模型审计（tela 0.5.21 + FL2VA + pi-H3 1.5）

> 审计原则：先实测、再记录。所有尺寸/参数均来自本机命令输出，不引用旧汇报。
> 审计时间：2026-12-15，设备 RTX 4060 Laptop 8GB。

## 1. 运行时：tela

| 项 | 实测值 |
|---|---|
| 命令 | `~/.local/bin/tela` |
| 版本 | `sfumato tela 0.5.21 (abi v5)` |
| 动态库 | `~/.local/lib/tela/lib`（需 `LD_LIBRARY_PATH`） |
| 模型根 | `~/.tela/models`（可用 `TELA_MODELS` 覆盖） |
| 输出 | `-o <path>`，无 `--out`；不指定则落 `~/tela-output/` |

`tela` 是**推理运行时**，不是模型。下文的 `.safetensors` 才是权重。

## 2. 权重清单（`~/.tela/models`）

| 类别 | 文件 | 字节数 | 说明 |
|---|---|---|---|
| diffusion_models | `minimax_h3_fl2va_pruned_int8_convrot.safetensors` | 20,970,379,616 | FL2VA 主干，H3，INT8，含 video+audio 输出头 |
| text_encoders | `qwen3vl_32b_minimax_h3_int8_convrot.safetensors` | 27,141,342,152 | Qwen3-VL 32B 文本/视觉编码器（INT8） |
| vae | `minimax_h3_video_vae_int8_convrot.safetensors` | 2,811,065,184 | 视频 VAE（DWD 路线不参与解码） |
| vae | `minimax_h3_audio_vae_fp32.safetensors` | 605,254,808 | 音频 VAE（32kHz 立体声） |
| dwd_adapters | `pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors` | 2,192,176,240 | **pi-H3 1.5** 2-step DWD 加速适配器 |

合计约 **51 GiB**。`tela doctor` 报 `1 checkpoints / te=1 vae=2 lora=0`，无 missing。

> 关键点：`dwd_adapters/` **不在** tela 的自动扫描目录里，必须通过
> `--dwd-adapter <绝对路径>` 显式加载，否则会静默退化为普通 VAE 解码路线。

## 3. pi-H3 1.5 是否真的生效

二进制里的校验串给出了硬约束：

```
requires a pruned H3 checkpoint
does not support CFG (--cfg > 1.0)
adapter overlays (e.g. pi-H3 DWD) cannot be applied to a pre-quantized self-contained checkpoint
```

推论与实测对照：

| 约束 | 本项目的取值 | 结论 |
|---|---|---|
| 必须用 pruned 检查点 | `minimax_h3_fl2va_pruned_int8_convrot` | ✅ 满足 |
| 必须 `--cfg 1.0` | `_build_cmd()` 硬编码 `--cfg 1.0` | ✅ 满足 |
| 必须显式给 adapter 路径 | `resolve_dwd_adapter()` 解析到绝对路径 | ✅ 满足 |
| sampler 用 `piflow` | `--sampler piflow --steps 2` | ✅ 满足 |

因此**成片使用的视频模型 = FL2VA pruned INT8 + pi-H3 1.5 2-step DWD adapter**。
2 步出片是该 adapter 的设计目标，步数调到 2 以上不会提升质量，只会变慢。

## 4. 文生图与图生视频分别用什么

| 用途 | 模型 | 关键参数 |
|---|---|---|
| 角色定妆 / 场景图 / 关键帧 | 同一份 FL2VA 检查点走 image 模式 | `--width/--height`、`--steps 6`、`--cfg 1.0`、`--ref <png>:prompt`、`--refmod <name>` |
| 图生视频 | 同一检查点 + pi-H3 1.5 DWD | `--first-frame <keyframe>`、`--frames 17k+5`、`--audio generate`、`--dwd-adapter`、`--lora none` |

没有第二套模型，也没有回退到 wan / 远程 API：`storyvision.yaml` 里
`video.default_backend: tela`，`fallback_backend: wan` 仅在 tela 未注册时才会用到，
而 `plugins/video_wan.py` 需要显式配置才会被选中。生产跑批时若后端不可用，
`production.py` 会降级为「关键帧动态化」并**在报告里写明**，不会冒充图生视频。

## 5. 参数支持情况（`tela render --help` 实测）

| 参数 | 是否支持 | 本项目用法 |
|---|---|---|
| `--ref <path>[:size|:match|:max][:w..][:prompt]` | ✅ | `:prompt` 只入提示词编码器，省显存 |
| `--refmod <name|path>[:strength[:copies]]` | ✅ | 角色身份锚点，`$TELA_MODELS/refmods/` |
| `--ref-tokens full|codec|pcrg` | ✅ | 未启用（保持默认 full） |
| `--ref-cache off|auto|dna` | ✅ | 未启用 |
| `--canvas image|video|latent` + `--denoise` | ✅ | 未启用（关键帧直出） |
| `--refiner-residency host` | ✅（H3 专用） | 未启用；需要时每次省约 1.5GiB 系统内存 |
| `--upscaler <name|path>:x<scale>` | ⚠️ **需要超分权重文件** | 本机无任何 upscaler 权重，故 1080P 走 ffmpeg 重采样 |
| `--latent-upscaler` | ⚠️ 需要 latent upscaler 权重 | 同上不可用 |
| `--facefix` | ✅ | 未启用（未验证效果，不写入生产链） |
| `--dub <video>` | ✅ | 未启用 |
| `--audio forced|generate|none|<path>` | ✅ | 生产用 `generate`（H3 原生 32kHz 立体声） |

## 6. 未改动 / 未破坏的既有能力

- 权重文件一个未删、未覆盖、未重新量化。
- `--checkpoint` 始终显式传真实文件名（preset 指向的
  `Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors` 本机不存在，
  依赖 preset 会直接失败）。
- 既有 53 项测试仍全绿，新增测试追加而非替换。

## 7. 结论

1. tela = 0.5.21 运行时，pi-H3 1.5 = DWD adapter，两者不是同一个东西。
2. FL2VA pruned INT8 + pi-H3 1.5（2 步）是本机唯一可用的真实视频生成组合。
3. 文生图与图生视频共用同一检查点，通过输出模式/首帧参数区分。
4. 原生 1080P 不可用（无 upscaler 权重，8GB 显存也不支持 1080p latent）；
   1080P 由 480×864 生成 + ffmpeg lanczos/unsharp 重采样得到，已在
   `RESOLUTION_ACCEPTANCE.md` 与 QC 报告里明确标注为非原生。
