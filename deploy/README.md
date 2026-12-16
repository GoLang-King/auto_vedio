# deploy/ — Tela + pi-H3 1.5 常驻推理服务与自启配置

| 文件 | 说明 |
| --- | --- |
| `gpu-offload.env` | NVIDIA 独显固定环境（`CUDA_VISIBLE_DEVICES=GPU-c05003a6-2247-ea47-e5f6-3199cf238248`、PRIME offload、VK ICD 等），供 systemd EnvironmentFile 与 shell source |
| `preflight-tela.sh` | `tela-serve` 的 ExecStartPre：校验 tela、ffmpeg/ffprobe、三个关键权重字节数、等待最多 60s 检测到 RTX 4060 |
| `tela-serve.service` | Tela 常驻 HTTP 推理服务（`127.0.0.1:8765`，`--device 0`，FL2VA INT8 + pi-H3 1.5 DWD adapter，piflow/2步/cfg1.0/shift12/3/spark on/lora none） |
| `llm-relay.py` | 本机 LLM relay（`127.0.0.1:8899`）：把 `storyvision.yaml` 的 `llm.base_url` 转发到校园 vLLM `qwen4-35b-a3b`，关闭思考链，供小说改编/分镜使用 |
| `storyvision-llm-relay.service` | LLM relay 的 user systemd 单元（密钥读 `/home/user/.config/storyvision-llm-relay.env`） |
| `storyvision-web.service` | StoryVision Web 工作台（127.0.0.1:8767，`Wants/After=tela-serve.service storyvision-llm-relay.service`） |
| `start-storyvision.sh` | 加载 GPU 环境后执行 `./run_demo.sh web` |
| `run-with-dgpu.sh` | 手动以独显运行任意命令：`./deploy/run-with-dgpu.sh tela doctor` |
| `download_tela_models.py` | ModelScope 断点续传/分块下载器（SHA256 校验） |
| `web_e2e_acceptance.py` | 通过真实 StoryVision Web API 完成一次提示词→关键帧→逐镜视频→导出验收 |
| `acceptance-report.md` | 完整验收报告与证据 |
| `task-state.json` / `execution-log.md` | 阶段状态与执行日志 |
| `logs/` | 安装、下载、真实推理采样与验收输出 |
| `backups/` | 修改前的配置/源码备份 |
| `web.Dockerfile` | StoryVision Web 容器镜像：仅 Web + Python 依赖 + FFmpeg，无 Tela/模型/GPU |
| `compose.host.yaml` | 仅 Web 跑容器（`network_mode: host`），经 `127.0.0.1:8765` 连宿主机 Tela；无 `ports`、无 GPU |

## 常用命令

```bash
# 状态
systemctl --user status tela-serve.service storyvision-web.service
curl -fsS http://127.0.0.1:8765/readyz
curl -fsS http://127.0.0.1:8765/health
curl -fsS http://127.0.0.1:8767/api/inference/status

# 日志
journalctl --user -u tela-serve.service -f
journalctl --user -u storyvision-web.service -f

# 重启服务（会重新加载权重）
systemctl --user restart tela-serve.service

# 重新安装/更新单元并启用
install -m 644 deploy/tela-serve.service ~/.config/systemd/user/
install -m 644 deploy/storyvision-llm-relay.service ~/.config/systemd/user/
install -m 644 deploy/storyvision-web.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable tela-serve.service storyvision-llm-relay.service storyvision-web.service
# 首次配置 relay 密钥（0600，勿提交 Git）
printf 'QWEN4_COLLEGE_API_KEY=...\n' > ~/.config/storyvision-llm-relay.env && chmod 600 ~/.config/storyvision-llm-relay.env
```

## 模式与回滚

- `storyvision.yaml` 默认 `tela.mode: http`，所有图像/视频请求走常驻 Tela HTTP 服务；只有显式改为 `mode: cli` 才回到旧的独立 `tela render` 子进程模式。
- 回滚单文件：从 `backups/` 拷回；停用自启：`systemctl --user disable --now tela-serve.service storyvision-web.service`。

## Web 容器化（只装 Web，Tela 仍由宿主机管理）

`deploy/compose.host.yaml` 只起一个 `storyvision-web` 容器：`network_mode: host`、无 `ports`、无 GPU 分配、不挂载 Tela 二进制或在容器里启动任何模型；通过环境变量 `STORYVISION_TELA_API_URL=http://127.0.0.1:8765` 访问宿主机常驻 `tela serve`（主机 netns 共享后 `127.0.0.1` 即宿主机回环）。宿主机的 `tela-serve.service` / `storyvision-web.service` 单元文件不做改动。

```bash
cd /home/user/projects/pyproject/auto_vedio
# 1) 确认宿主机 Tela 已就绪（这是真正的推理端）
curl -fsS http://127.0.0.1:8765/readyz

# 2) 若宿主机 Web 单元仍在跑（占 127.0.0.1:8767），先停它，避免 host 网络端口冲突；
#    或者用 STORYVISION_WEB_PORT=8768 临时避让
systemctl --user stop storyvision-web.service

# 3) 构建镜像并启动容器
export STORYVISION_WEB_IMAGE='storyvision-web:local'
docker compose -p storyvision-web-host -f deploy/compose.host.yaml config -q
docker compose -p storyvision-web-host -f deploy/compose.host.yaml up -d --build

# 4) 验证：服务端就绪 + 能连到宿主机 Tela
curl -fsS http://127.0.0.1:8767/api/health
curl -fsS http://127.0.0.1:8767/api/inference/status | head -c 600

# 5) 撤下容器（不影响宿主机 Tela；如需恢复宿主机 Web：systemctl --user start storyvision-web.service）
docker compose -p storyvision-web-host -f deploy/compose.host.yaml down
```

容器内与宿主机共用的只有：`./artifacts`（任务与产物，读写）、`storyvision.yaml`（只读）、`~/.tela/models`（只读，仅用于状态面板校验文件字节数，不加载模型）；`pid: host` 仅用于只读 `/proc` 校验宿主机 `tela serve` 的启动参数。容器内不装 `nvidia-smi`、不映射 GPU 设备，因此状态面板的 GPU 利用率一栏会显示"不可用/未知"，但 `READY` 徽标和所有走 HTTP 的分镜/视频按钮以 `/readyz` 为准，照常可用。
