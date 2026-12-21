# Toonflow 接入本地 LLM Relay

## 1. 事实起点

| 项 | 实测 |
|---|---|
| Toonflow 版本 | v2.0.12（Electrobun 2.0.7 / bun 1.4.5），解压在 `~/Dev/Projects/Toonflow/app/toonflow` |
| 数据目录 | `~/Dev/Projects/Toonflow/app/toonflow/../../../../../data` → 实际解析到 `~/.local/share/toonflow/data` |
| 配置载体 | `data/settings.json`，主进程用 `conf.set("settings", ...)` 读写 |
| 端口 | 每次启动随机，`data/desktopRuntime.json` 里的 `port` 字段是唯一可信来源（本次为 `32785`） |
| 本地 relay | `http://127.0.0.1:8899/v1`，模型 `qwen4-35b-a3b` |

## 2. 配置注入点

在 23MB 的 `Resources/app/bun/index.js` 里定位到设置路由：

```js
customProviders: it(um.extend({ id: W().min(1).refine(e => e.toLowerCase() !== "toonflow"), label: W() })).optional()
```

即 `settings.json → settings.customProviders` 是一个数组，元素为供应商对象
（`id` / `label` 必填，其余走 `um` 的服务商字段）。账号供应商 `toonflow`
的 ID 被保留，不能占用。

据此写入（不覆盖其他配置，先备份 `settings.json.bak`）：

```json
{
  "id": "sv-local-relay",
  "label": "StoryVision 本地 Relay",
  "apiUrl": "http://127.0.0.1:8899/v1",
  "protocol": "openai-chat",
  "apiKey": "local",
  "models": [{ "id": "qwen4-35b-a3b", "label": "qwen4-35b-a3b", "type": "text" }]
}
```

脚本：`scripts/toonflow_relay.py`（幂等，可重复执行）。

## 3. 验收结果（`artifacts/toonflow_relay_evidence.json`）

| 验收项 | 结果 | 证据 |
|---|---|---|
| 配置写入 | PASS | `configured.ok = true`，`settings.json` 已含该 provider |
| 服务重启后仍有效 | PASS | `pkill` → 重新 `start-toonflow.sh` → 回读 `settings.json`，`persisted_provider` 仍在 |
| 真实 LLM 调用 | PASS | 单次调用 **55.32s**，`prompt_tokens=198 / completion_tokens=399` |
| 中文长文本 | PASS | 输入约 200 字中文小说，输出 862 字符，`cn_ok = true` |
| 结构化 JSON | PASS | `json_ok = true`，顶层键 `title / shots`，`structure_ok = true` |
| 分镜字段 | PASS | `{"shot_id":"S01","shot_size":"全景","emotion":"压抑",...}` |
| 超时/错误处理 | PASS | 1ms 超时抛 `TimeoutError`，没有静默成功 |
| 端口不硬编码 | PASS | 端口只从 `desktopRuntime.json` / 启动日志读取，脚本内无固定端口 |

## 4. 与 StoryVision 的关系

- 两者共用同一个 relay：`storyvision.yaml → llm.base_url` 与 Toonflow 的
  `apiUrl` 完全一致，改一处即可两边同时换模型。
- Toonflow 的 provider 定义是**文件式插件**（`P1` 文件名校验 + `CF(dir,name)` 读 `.ts` 源码），
  本仓库不生成该插件文件：这属于 Toonflow 自身的供应商打包格式，
  写错会让它启动时读配置失败。本接入只落到官方设置层的 `customProviders`，
  保证不破坏 Toonflow 独立运行能力。
- relay 侧一次调用的真实成本为 0（本地模型），因此在 CostManager 里
  `llm.token_in_per_1k = 0`，但 token 用量仍如实记录，换成云 API 只需改单价。

## 5. 复现命令

```bash
cd /home/user/Dev/Projects/pyproject/jianji
.venv/bin/python scripts/toonflow_relay.py
```

输出末尾的 `verdict` 为 `true` 即全部通过；证据落在
`artifacts/toonflow_relay_evidence.json`。
