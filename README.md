# StoryVision

本地优先的双模式视频工作台：**小说做成视频**，也可以**根据主题找素材剪片**。小说运动镜头默认保留 **Tela + MiniMax H3 FL2VA INT8 + pi‑H3 1.5 DWD**，改一镜可另存修订版，不重生成其他镜头。

## 立即使用

Linux / Python 3.10+，系统需要 FFmpeg、ffprobe。建议安装含中文字符的字体，例如 Noto Sans CJK。

```bash
./run_demo.sh                        # http://127.0.0.1:8767
./run_demo.sh material 瀑布          # 不用 GPU / LLM 密钥，联网查 Wikimedia
./run_demo.sh novel                   # 内置原创小说，需 Tela 权重和 LLM 接口
```

无界面也可使用 `python -m pip install -e '.[web]'` 后的 CLI。默认生成文件落到 `artifacts/`，不进 Git。若不想访问公开 API，可用自己的素材库：

```bash
storyvision material-edit 瀑布 --library /path/to/my-media --own --local-only --workdir ./artifacts/my-edit
storyvision export-material ./artifacts/my-edit --out ./artifacts/my-edit.zip
```

`--own` 是自有声明；混合素材库改用与素材同目录的 `assets.json`，键为相对文件路径，条目可填写 `title`、`keywords`、`license`、`author`、`source`、`license_url`。`CC-BY` 条目须保留作者、原始来源和许可链接。Wikimedia 只取一组可改编许可：Public Domain、CC0、CC BY，跳过未知、NC、ND、SA 和额外限制。支持视频优先、同镜不足时静图轻推拉；交付前可按时间线复核裁切和署名。素材包在本地完成质检和签收，不会代你向平台上传。

## 实际接线

| 阶段 | 当前实现 |
|---|---|
| 小说导演与分镜 | OpenAI 兼容 JSON → Pydantic `StoryBible`。默认回环 LLM relay；也可通过 `produce --toonflow <storyboard.json>` 从 Toonflow 导入，导入时逐镜核对原文引用。 |
| 人物、场景、静态关键帧 | Tela/H3，记录定妆与参考图；可用 refmod 做身份锚点。锚点改善一致性，不保证像素级复现。 |
| 运动镜头 | Tela CLI，H3 FL2VA + pi‑H3 DWD。缺指定 adapter、渲染失败会记录；全片可明确降级为关键帧运动，单镜返工要求真实渲染成功。选配 Wan 是独立的 ComfyUI 接口。 |
| 音轨与字幕 | Edge TTS（联网）、按实测配音布局的 SRT/ASS，程序配乐或自有配乐、拟音与 H3 环境音，FFmpeg 混音。 |
| 剪辑与质检 | FFmpeg 统一时长、画幅、转场、合成；检查解码、黑屏、冻结、电平、音画同步与字幕。技术 QC 通过不等于叙事和构图合格。 |
| 素材剪辑 | 开场/细节/收束模板或 `--planner llm` → 本机素材与 Wikimedia → 授权过滤、下载上限、去重、元数据相关性和画幅排序 → 低清切点检测 → FFmpeg 剪辑与配乐 → MP4/SRT/EDL/署名/校验清单。 |
| 调度与可返工 | FastAPI 工作台 / Typer CLI、SQLite 阶段状态。Web 同一进程串行运行视频任务。镜头级修订保留原片和其他镜头的生成文件。 |

```bash
storyvision produce examples/lighthouse.txt --workdir artifacts/lighthouse
storyvision rework artifacts/lighthouse --shot S01 \
  --motion 'A slow lateral camera glide, the copper lamp remains still; no cut.' \
  --seed 2301 --out artifacts/lighthouse-rev1
```

生产用 `produce`；旧 `novel2video` 仍是可明确区分的分镜预览工具（没有真实图时用占位帧）。`480p` 是低显存原生生成档，`720p` 和 `1080p` 输出使用 Lanczos 重采样与锐化，而非原生高清或神经超分。`storyvision probe-res` 为独立显存探针。

## 本地依赖与网络边界

- Tela 运行时与权重需独立安装。本机验证档为 Linux + RTX 4060 Laptop 8 GB；总权重约 54 GB（十进制）。检查点、DWD adapter、采样步数见 [storyvision.yaml](storyvision.yaml)；另需兼容的 H3 文本编码器与音/视频 VAE。
- `STORYVISION_LLM_BASE_URL`、`STORYVISION_LLM_MODEL`、`STORYVISION_LLM_API_KEY` 可覆盖模型连接；不设置云端地址就不会自动切到云端。回环 relay 自己可能连接上游；Edge TTS 会发送配音文本，Wikimedia 会收到检索词。素材归档、SQLite 和渲染留在本机并不代表所有模型调用离线。
- 小说用外部付费 LLM 且设置预算时，为对应 endpoint 配置 `pricing.llm_price_endpoint` 和 `pricing.services.llm` 的输入/输出单价。回环代理上游账单由代理端管理。
- 可选 Wan2.2：设 `STORYVISION_WAN_URL`、`STORYVISION_WAN_WORKFLOW`，传入已配置 Wan 权重的 ComfyUI API 格式工作流。工作流输入使用 `$PROMPT`、`$FIRST_FRAME`、可选 `$LAST_FRAME`、`$WIDTH`、`$HEIGHT`、`$FRAMES`、`$SEED` 作为整值绑定，输出 MP4；该后端不是默认体验要求。
- 本项目 MIT；外部运行时和权重按各自的 [Tela](https://github.com/sfumato-ai/tela)、[MiniMax H3](https://huggingface.co/MiniMaxAI/MiniMax-H3) 与 [pi‑H3](https://huggingface.co/Lakonik/pi-H3) 条款使用。

```bash
python -m pip install -e '.[web,dev]'
python -m pytest -q
```

## 编辑质量与实机检查

- `tela doctor` 查看运行时识别的 CUDA 设备；实际渲染时用
  `nvidia-smi --query-compute-apps=pid,gpu_uuid,process_name,used_gpu_memory --format=csv` 查看推理进程落在哪块显卡。CPU/RAM/NVMe 权重流式加载不代表 CPU 推理。
- 生成端给 H3 提供独立的首态／可见动作／尾态／机位／微动态描述，并为同一作品共享调色、镜头质感提示。默认用已有首帧；在该任务的 `keyframes/` 放置自有并审过的 `S03_end.png`（按实际镜头 ID 命名），下次重做该镜会把它作为可选尾帧。素材切换仍需内容审片，不用技术报告代替。
- `cut` 按帧硬切；旧分镜的 `dissolve` 解释为交叉叠化，而不是 FFmpeg 像素溶解。离屏旁白可利用前镜余量先入，ASS 字幕跟随语音；画面中说话的人物不套用这个偏移。H3 原声默认不生成，历史缓存原声不进入混音。
- 已有作品可复制一份并重新剪辑、调色、排字幕、混音，不重新调用模型：

```bash
storyvision remaster artifacts/lighthouse --out artifacts/lighthouse-new --profile 480p --no-music
```

- 素材模式默认用简洁片名和按主题选择的连续合成环境床，不把模板阶段标签烧进画面。若提供有实际意义的自定义分镜字幕，仍可以烧录。通用后期预设只做轻量饱和度和对比度处理，不宣称自动匹配素材色彩、神经网络超分或语音情绪控制。
