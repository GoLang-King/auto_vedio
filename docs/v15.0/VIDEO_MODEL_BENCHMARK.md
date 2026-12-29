# StoryVision V15.0 — 视频生成模型技术栈与路由基准报告

> 注册表实现：`src/storyvision/v15/model_router.py`
> 正式 API：`GET /api/v15/models?shot_category=<category>`

## 1. 本机 8GB 显存（RTX 4060 Laptop）与开源候选模型真实核验

| 模型 ID | 架构/量化 | 许可证 | 最低显存 | 本机权重 | 本机可运行 | 核心优势 | 实测局限与决策 |
|---|---|---|---:|---|---|---|---|
| `tela_ref2va_int4` | MiniMax H3 Ref2VA INT4 + Pika H3 Flex (`:1.0:branch`, W4A8, 6 steps) | Open-weight (MiniMax-H3) | `6.5 GB` | **已就绪** | **是（主生产）** | 原生支持多参考图（空场景 `<Picture 1>` + 角色 `<Picture 2>`），864×480 约 88s/镜、1024×576 约 119s/镜，0 OOM | 原生音轨仅 -54dB 需外挂四轨混音；精确帧级特效需独立合成层 |
| `tela_fl2va_int8` | MiniMax H3 FL2VA INT8 + pi-H3 1.5 | Open-weight | `6.5 GB` | **已就绪** | **是（备选）** | 首尾帧过渡稳定，适合纯风景空镜 | 不支持多参考图人物锁定 |
| `wan21_vace_1_3b` | Wan2.1-VACE-1.3B | Apache-2.0 | `8.0 GB` | 未下载 | 否（候选） | 支持参考视频与编辑控制 | 8GB 需 FP8/GGUF + CPU offload，推理慢于 Tela 6-step |
| `ltx_video_2b_fp8` | LTX-Video 2B 0.9.8 Distilled FP8 | LTX-Video Open License | `6.0 GB` | 未下载 | 否（候选） | 速度快，适合风景预演 | 写实亚洲人物面部细节与多参考锁定弱于 Ref2VA |
| `hunyuan_video_13b` | HunyuanVideo 13B | Tencent Community | `24.0 GB` | 未下载 | 否（远程候选） | 电影感强 | 8GB 显存无法本地实用推理，仅作未来用户授权远程 Provider 候选 |
| `cogvideox_5b` | CogVideoX-5B-I2V | Apache-2.0 / CogVideoX | `12.0 GB` | 未下载 | 否（候选） | I2V 运动自然 | 8GB 需重度 offload，无多参考身份锁定 |

## 2. 八类镜头动态路由策略（拒绝一刀切）

- `natural_landscape` → `tela_ref2va_int4` (`1024×576`, `use_first_frame=True`, **严禁人脸修复与口型同步**)
- `urban_live` / `character_closeup` / `prop_interaction` / `anime_2d` → `tela_ref2va_int4` (`864×480`, `use_first_frame=False`, 双参考隔离 `<Picture 1>=空场景 + <Picture 2>=角色定妆照`)
- `two_person_dialogue` → 拆分为正反打单人聚焦镜头 + 过肩构图，彻底避免单帧双人身份混淆
- `vfx_shot` → 主体表演由 `tela_ref2va_int4` 生成，精确时间点特效（如金色银杏叶旋风）由独立确定性粒子合成层叠加
- 严禁未经授权调用任何付费云端 API。
