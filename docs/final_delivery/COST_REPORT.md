# 成本报告

数据来源：`artifacts/final_acceptance/run/cost/cost_ledger.json` 与
`COST_REPORT.md`（由 CostManager 在阶段 10 自动写出，非手工填写）。

## 一 · 本次 E2E 实际成本

| 项 | 值 |
|---|---|
| 项目 | final |
| 币种 | CNY |
| 预算上限 | 20.0 |
| 远程 API 成本 | **0.0000 CNY** |
| 本地名义成本 | 0.0191 CNY |
| 价格未知条目 | **0 条** |
| 台账条目 | 33 条 |
| 预算是否超限 | 否 |

## 二 · 分服务明细

| 服务 | 归属 | 计量 | 金额 | 未知 |
|---|---|---|---|---|
| llm | remote | token_in=1326 / token_out=4144 | 0.0000 CNY | 0 |
| edge_tts | remote | tts_char=122 | 0.0000 CNY | 0 |
| tela | local | gpu_second=954.829 | 0.0191 CNY | 0 |
| synth | local | cpu_second=1.932 | 0.0000 CNY | 0 |
| storage | local | gb_hour=0.142 | 0.0000 CNY | 0 |

## 三 · 为什么远程成本是 0

不是漏记，是**单价确实为 0**，且这个 0 是被显式配置出来的：

- `llm` 走本地 relay `http://127.0.0.1:8899/v1`（模型 `qwen4-35b-a3b`），
  本地推理不产生 API 账单。`storyvision.yaml` 的
  `pricing.services.llm.token_in_per_1k: 0.0` 是显式声明，不是缺省。
- `edge_tts` 是微软公开免费接口，无计费。同样显式配 0。

Token 用量是真实回填的：`llm._chat()` 通过 `usage_out` 参数从 relay 响应的
`usage` 字段读取 `prompt_tokens` / `completion_tokens`，不是估算。
本次 1326 输入 / 4144 输出 token 来自一次章节分析调用。

## 四 · 本地成本语义

`tela` 的 954.829 GPU 秒是真实墙钟累计（阶段 6 片段 540.6s + 阶段 4 关键帧
265.5s + 角色/场景图 148.7s）。单价 `local.gpu_second: 0.00002` CNY 是
**名义折算价**（约 0.072 CNY/小时），用于横向比较，不代表实际支出。

关键语义：**本地 GPU 时间不会被记成 API 费用**。`CostEntry.bucket` 字段区分
`local` / `remote`，`known_remote_total()` 只累加 remote 桶。预算闸门
`require_budget()` 也只拦远程 —— 本地渲染再久也不会触发预算阻断。

## 五 · UNKNOWN 语义

价格表中缺失的服务/计量单位，`unit_price()` 返回哨兵值 `UNKNOWN`，
`CostEntry.cost` 为 `UNKNOWN` 而非 0，`unknown_entries()` 会列出这些条目，
报告里单独成段。本次 0 条未知，是因为价格表覆盖了实际用到的全部 5 个服务。

接入任何未配价的新服务时，台账会出现 `cost: "UNKNOWN"` 的行，
`COST_REPORT.md` 的「价格未知条目」计数会大于 0 —— 这是设计意图：
宁可显示未知，不可默认为 0 元。

## 六 · 预算闸门

`CostManager.require_budget(projected, what=...)` 在每次远程付费请求前调用，
超限时抛 `BudgetExceeded`，调用方捕获后跳过该请求并记录原因。
本次预算 20 CNY，实际远程 0 CNY，未触发。

单测覆盖：`tests/test_cost.py::test_budget_gate_blocks`（构造超限场景，
断言抛异常且台账不写入）。

## 七 · 资源统计

| 项 | 值 |
|---|---|
| GPU 秒 | 954.83 |
| CPU 秒 | 1.93（音频合成） |
| 显存峰值 | 5.95 GiB |
| 产物存储 | 152.99 MB |
| 全链路墙钟 | 1078.32s |

阶段耗时分解见 `logs/performance.json`：
analyze 20.6 / characters 73.0 / scenes 76.4 / keyframes 265.5 /
tts 22.8 / clips 540.6 / audio_director 1.9 / assemble 13.2 /
resolution 61.8 / qc 4.4。