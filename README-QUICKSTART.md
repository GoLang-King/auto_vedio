# StoryVision 快速使用

完整图文教程：**[打开在线使用指南](https://javaking84.github.io/auto_vedio/)**。

本机路径：`/home/user/projects/pyproject/auto_vedio`（仓库已更名 `00_skiill_ku` → `auto_vedio`）。

本机启动（已实测）：

```bash
cd /home/user/projects/pyproject/auto_vedio
./run_demo.sh web
```

打开 `http://127.0.0.1:8767/`，先选择「小说改编」或「直接粘贴提示词」，也可进入「AI 自动剪辑」。参考片可留空；若上传，可以多选并逐段指定借鉴职责。

前置条件（本机已满足）：Python 3.12.3（≥3.10）、FFmpeg/ffprobe 已装、`.venv` 已建好并 `pip install -e '.[web]'`。用到小说改编等 LLM 功能时，需先启动 `storyvision.yaml` 里配置的本机 relay（`http://127.0.0.1:8899/v1`）；视频渲染走本机 Tela + H3 权重（`~/.tela/models`，8GB 显存配置）。换端口：`STORYVISION_WEB_PORT=xxxx ./run_demo.sh web`。

在线教程展示了真实使用截图、逐阶段按钮、模型与 GPU 检查方法以及常见问题。GitHub Pages 仅托管文档，不运行本机模型。