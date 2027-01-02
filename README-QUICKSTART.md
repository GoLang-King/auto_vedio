# StoryVision 快速使用

## 1. 打开

已经配置好的电脑，直接开 [http://127.0.0.1:8767](http://127.0.0.1:8767/)。

新安装请用 Python 3.12 和 Node.js 22（含 npm）。安装 `ffmpeg`、`ffprobe` 并加入 PATH；中文字幕还需要可用的中文字体。先从源码构建前端，缺少构建产物时服务会明确返回 503。

**Ubuntu 24.04**

```bash
sudo apt install python3-venv ffmpeg fonts-noto-cjk
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[web,dev]'
(cd frontend && npm ci && npm run build && npm test)
.venv/bin/python scripts/smoke_local.py
.venv/bin/storyvision-web
```

**Windows 10/11（PowerShell）**

```powershell
Get-Command py, npm.cmd, ffmpeg, ffprobe
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[web,dev]"
Push-Location frontend
try {
    npm.cmd ci
    if ($LASTEXITCODE) { throw "npm ci failed" }
    npm.cmd run build
    if ($LASTEXITCODE) { throw "frontend build failed" }
    npm.cmd test
    if ($LASTEXITCODE) { throw "frontend tests failed" }
} finally {
    Pop-Location
}
.\.venv\Scripts\python.exe scripts/smoke_local.py
.\.venv\Scripts\storyvision-web.exe
```

测试通过后打开 `/studio`。两个系统共用一个后端和一个 Vite 构建；`/novel`、`/materials`、`/production` 保留各自专用功能；新导航位于 `/studio/workbench/<类型>`，历史书签仍有效。`/app` 转向工作室，`/classic` 仅供旧工作流兼容。Windows 手工运行入口不依赖 Bash 或 systemd；Ubuntu systemd 仅为已部署主机的可选守护方式。烟测使用临时回环端口，不启动爬虫或模型，也不操作现有 8767 服务。附加 `--media` 会用本机 FFmpeg 生成无声测试素材、验证中文路径和带字幕裁剪导出，不调用生成模型。

只使用固定分段和自有素材的剪辑模式，不需要 GPU、Tela 或文本模型。小说模式需要能访问的文本模型、对应的 Tela 权重和配音网络。新机器先用 `tela doctor` 检查，权重名称看 [storyvision.yaml](storyvision.yaml)，包括 FL2VA INT8 基座、pi‑H3 1.5 DWD、H3 文本编码器、兼容视频/音频 VAE。总权重约 54 GB。先选择标准生成档，精细档不是显存承诺。

## 2. 小说生成 AI 视频

1. 打开 **说个故事**，粘贴自己的一个完整场景；旧书签 `/novel` 仍可直接打开小说工作台。
2. 可选：在 **参考片** 上传一段短剧。点 **分析参考片**；希望系统识别角色造型、滤镜、运镜等，且已配置视觉模型时，勾选视觉分析。可补充「参考什么、不参考什么」。
3. 点 **生成分镜与提示词**。这一步只跑导演模型，不渲染视频。展开 S01 等镜头，先检查原文和分镜，再编辑**图片提示词**、**视频提示词**。
4. 点 **确认提示词 · 生成关键帧**。看角色、光、构图和道具。如果某张图错了，修改图片提示词并点 **重做这张关键帧**。
5. 点 **确认关键帧 · 生成逐镜视频**。如果图对但动作错，只改视频提示词并点 **重做这段视频**。重做一镜时，先提交该镜改动，再编辑其他镜头。
6. 确认镜头后点 **剪辑并导出**。页面提供播放和下载；**技术 QC PASS 不等于审美合格**。刷新后可从制作记录重新打开。

## 3. AI 自动剪辑

到 [AI 自动剪辑](http://127.0.0.1:8767/materials)，填写主题，上传至少三份不同素材，或勾选补充 Wikimedia。无文本模型时选 **固定分段**。参考片与可剪素材分别上传。完成后可下载成片、片段来源、字幕和署名；如果报告素材不足，检查是否有重复文件或是否覆盖了每段需求。

## 4. 换导演与视觉模型

在启动服务前设置环境变量。以下为 DeepSeek 官方文本端点，模型名以 [官方文档](https://api-docs.deepseek.com/) 为准：

```bash
export STORYVISION_LLM_BASE_URL=https://api.deepseek.com
export STORYVISION_LLM_MODEL=deepseek-flash
# 将 STORYVISION_LLM_API_KEY 注入环境；密钥不要提交到仓库。
.venv/bin/storyvision-web
```

外部付费端点还要在本机配置文件中填写 `pricing.llm_price_endpoint` 和 `pricing.services.llm` 的输入/输出单价（每千 Token）。有预算而价格未知时停止付费调用。Qwen、GLM 等改用接入商提供的真实模型 ID 和 OpenAI 兼容地址；某些 relay 会改写模型，以镜头页显示的返回值为准。服务不支持 JSON 模式参数时可设 `STORYVISION_LLM_JSON_MODE=0`，系统仍会校验返回 JSON。

视觉服务配置独立：`STORYVISION_VLM_BASE_URL`、`STORYVISION_VLM_MODEL`，需要时设置 `STORYVISION_VLM_API_KEY`。端点需支持 Chat Completions 消息中的 `image_url`（本地 JPEG 以 data URL 发送）。未配置也可使用本地抽帧、色调／节奏测量和手填风格。勾选视觉分析才发抽样帧；使用远端视觉服务前可按服务价格管理调用额度。

## 5. 查问题从哪里来

| 你遇到的问题 | 在哪一环检查 |
| --- | --- |
| 角色动机、剧情或节奏不对 | 检查原文引用与分镜，修改小说或导演要求后重新生成分镜。 |
| 图片上的脸、服装或光线不对 | 编辑图片提示词并重做关键帧。 |
| 图对，视频动作却不对 | 调整视频提示词里的起始、动作、结果和机位；只重做这一镜。 |
| 参考人物造型没体现 | 检查参考片是否确实抽到人物，以及使用了视觉分析还是仅测了色调。 |
| 配音、字幕、交付清晰度不对 | 对照成片和逐镜片段区分生成问题还是后期；低清放大不会增加真实细节。 |

默认产物在 `artifacts/web/`（可用 `STORYVISION_WEB_DIR` 更换）。服务默认仅监听本机。开发验收：先构建前端，再执行 `python -m pytest -q`。Windows 的无模型门槛是 `tests/test_platform_compat.py` 和 `scripts/smoke_local.py`；模型生产、GPU 驱动和 FFmpeg 实际导出需单独实机验收。
