# StoryVision V16.1 开机自启、模型永久路由与 GPU 显存保护验收报告（AUTOSTART_REPORT）

> 实机验证时间：2026-12-31 · 原始日志证据：`docs/v16.1/evidence/autostart_gpu_evidence.json`

---

## 一、本机真实运行环境调查

| 组件 | 实际服务名 / 方式 | 监听端口 | 真实状态 |
|---|---|---|---|
| 单一正式工作台 | `storyvision-web.service`（Ubuntu systemd user unit） | `127.0.0.1:8767` | `enabled + active`（单实例 `flock` 锁防重复启动） |
| 视频生成引擎 | `tela-serve.service`（Tela 0.5.4 + MiniMax-H3 Ref2VA INT4 + Pika H3 Flex :branch） | `127.0.0.1:8765` | `enabled + active`，`--preload-codecs off --vram-budget 7gb`，空闲仅占 110 MiB |
| Qwen 视觉理解中继 | `storyvision-llm-relay.service`（`deploy/llm-relay.py` → `qwen4-35b-a3b`） | `127.0.0.1:8899` | `enabled + active`（HTTP 200，0.9ms） |
| DeepSeek 导演网关 | OpenCode 远端 API（`https://opencode.ai/zen/go/v1`，模型 `deepseek-v4.1-flash`）+ `opencode-proxy.service` | 远程 HTTPS / `18001` | 密钥经 `~/.config/storyvision/opencode.env` 安全加载，**已禁止静默替换为其他导演模型** |
| 用户级登录前自启 | `loginctl show-user user -p Linger` | — | `Linger=yes`（无需手动登录桌面即可随系统启动） |

---

## 二、永久模型路由与默认创作约束

- **正式生产路由**：`Qwen 视觉理解 → DeepSeek 导演 (OpenCode deepseek-v4.1-flash) → 分镜规划 → Tela/Ref2VA 生成 → 独立质量审查 → 后期合成`。
- **禁止静默替换**：`opencode_director.py` 与 `v16/vault.py` 均严格禁用静默回退至 `local_qwen`，若 OpenCode 密钥缺失或网关不可达，直接返回明确错误状态。
- **音频默认项**：`STORYVISION_AUTO_EFFECTS=0`，默认关闭自动 BGM、怪声音效与方言配音，仅用户主动选择时生效。

---

## 三、T13–T16 实机验收结果

| 验收项 | 实测操作 | 真实结果 |
|---|---|---|
| **T13 工作台自动启动配置** | 检查 `Linger=yes`、`systemctl --user is-enabled`、`systemctl --user restart storyvision-web.service`，并二次执行 `deploy/start-storyvision.sh` 验证防重复进程锁 | 全部 `enabled + active`；重启后返回 `V16.1`；重复启动被 `flock` 拦截（exit 1：`拒绝启动重复进程`） |
| **T14 模型服务自动启动及健康检查** | 调用 `GET http://127.0.0.1:8767/api/v16/system/health` | Tela `8765` HTTP 200 (`0.8ms`)；Qwen Relay `8899` HTTP 200 (`0.9ms`)；DeepSeek 网关 `configured=true, status=ready` |
| **T15 服务异常退出后自动恢复** | 向 `storyvision-web.service` 实进程 `PID 644454` 发送 `kill -9` 模拟异常崩溃 | systemd 在 5 秒内自动拉起新进程 `PID 644538`，`8767/api/v16/version` 恢复返回 `HTTP 200 (V16.1)` |
| **T16 GPU 调度与空闲卸载** | 查询 `GET /api/v16/gpu/status` 并调用 `POST /api/v16/gpu/unload` 核验 `nvidia-smi` 与锁状态 | 看门狗运行中（空闲阈值 180s），`tela_freed=true`，空闲显存仅 `184 / 8188 MiB`（7674 MiB 可用），GPU 互斥锁 `lock_held=false` |

> 说明：整机重启未在未经用户授权的情况下执行；所有 systemd user unit、依赖顺序、`Linger=yes`、重启与崩溃自恢复均已在实机验证通过。
