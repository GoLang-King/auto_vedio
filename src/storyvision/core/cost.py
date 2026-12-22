"""成本核算：本地 GPU 时间与远程 API 调用分账，价格未知标 UNKNOWN。

三条硬规则：
1. 本地 GPU 秒数**不折算**成 API 费用，单独计入 local 桶，只记秒数与资源消耗。
2. 价格表里查不到的服务，cost 记为 UNKNOWN，绝不写 0。
3. 预算闸门只拦"会产生新费用"的请求；已完成的产物与本地渲染不受影响。

价格表来源（优先级从高到低）：
- `CostManager(prices=...)` 显式传入
- storyvision.yaml 的 `pricing:` 段
- 内置默认（全部 UNKNOWN，强制用户显式配置）
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

UNKNOWN = "UNKNOWN"

# 计费单位
UNIT_GPU_SECOND = "gpu_second"
UNIT_CPU_SECOND = "cpu_second"
UNIT_TOKEN_IN = "token_in"
UNIT_TOKEN_OUT = "token_out"
UNIT_IMAGE = "image"
UNIT_VIDEO_SECOND = "video_second"
UNIT_TTS_CHAR = "tts_char"
UNIT_REQUEST = "request"
UNIT_GB_HOUR = "gb_hour"


class BudgetExceeded(RuntimeError):
    """预算上限命中，新的付费请求被拒绝。"""


@dataclass
class CostEntry:
    """一条可审计的成本记录。"""

    stage: str
    service: str            # tela / llm / edge_tts / image_api ...
    model: str
    bucket: str             # local / remote
    units: float
    unit: str
    unit_price: float | None
    cost: float | str       # UNKNOWN 或金额
    currency: str = "CNY"
    note: str = ""
    elapsed_s: float = 0.0
    ts: float = field(default_factory=time.time)

    @property
    def known(self) -> bool:
        return self.cost != UNKNOWN

    def to_dict(self) -> dict:
        d = asdict(self)
        d["cost"] = self.cost
        return d


# 默认价格表：全部未知，逼着使用者显式配置，避免"看起来免费"
_DEFAULT_PRICES: dict[str, Any] = {
    "currency": "CNY",
    "local": {
        # 本地电费可自行填：例如 0.00002 元/GPU 秒
        "gpu_second": None,
        "cpu_second": None,
        "storage_gb_hour": None,
    },
    "services": {},
    "budget_cny": None,
}


def _deep_get(d: dict, *keys: str, default=None):
    cur: Any = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


class CostManager:
    """一次生产任务的成本台账。

    用法：
        cm = CostManager.from_config(cfg, ledger=wd/"logs"/"cost_ledger.json")
        cm.local_gpu("keyframe", "tela", seconds=23.7, model="minimax_h3_fl2va")
        cm.remote("llm", "qwen4-35b-a3b", UNIT_TOKEN_IN, tokens)
        cm.require_budget()   # 付费调用前调用，超限抛 BudgetExceeded
        cm.totals(); cm.write()
    """

    def __init__(
        self,
        prices: dict[str, Any] | None = None,
        *,
        ledger: Path | None = None,
        project_id: str = "",
    ):
        self.prices = self._merge_prices(prices)
        self.ledger = Path(ledger) if ledger else None
        self.project_id = project_id
        self.entries: list[CostEntry] = []
        self.local_gpu_seconds = 0.0
        self.local_cpu_seconds = 0.0
        self.storage_bytes = 0
        self.t0 = time.monotonic()

    def restore(self) -> None:
        """Resume costs rather than resetting the remote budget after a restart."""
        if not self.ledger or not self.ledger.is_file():
            return
        payload = json.loads(self.ledger.read_text("utf-8"))
        for data in payload.get("entries", []):
            entry = CostEntry(**data)
            self.entries.append(entry)
            if entry.unit == UNIT_GPU_SECOND and entry.bucket == "local":
                self.local_gpu_seconds += entry.units
            if entry.unit == UNIT_CPU_SECOND and entry.bucket == "local":
                self.local_cpu_seconds += entry.units

    # ---------- 构造 ----------

    @staticmethod
    def _merge_prices(prices: dict[str, Any] | None) -> dict[str, Any]:
        out = json.loads(json.dumps(_DEFAULT_PRICES))
        if not prices:
            return out
        for k, v in prices.items():
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k].update(v)
            else:
                out[k] = v
        return out

    @classmethod
    def from_config(cls, cfg: dict[str, Any] | None, *, ledger: Path | None = None,
                    project_id: str = "") -> "CostManager":
        cfg = cfg or {}
        return cls(cfg.get("pricing") or {}, ledger=ledger, project_id=project_id)

    # ---------- 价格查询 ----------

    @property
    def currency(self) -> str:
        return str(self.prices.get("currency", "CNY"))

    @property
    def budget_cny(self) -> float | None:
        v = self.prices.get("budget_cny")
        return float(v) if isinstance(v, (int, float)) else None

    def unit_price(self, service: str, unit: str) -> float | None:
        """按服务 + 单位查单价。services 段支持两种写法：

            services:
              llm: {token_in_per_1k: 0.001, token_out_per_1k: 0.002}
              image_api: {image: 0.35}

        token 类单位折算成"每个 token"。
        """
        svc = _deep_get(self.prices, "services", service)
        if not isinstance(svc, dict):
            return None
        # 直接命中
        if unit in svc and isinstance(svc[unit], (int, float)):
            return float(svc[unit])
        # 每千单位写法
        k = f"{unit}_per_1k"
        if k in svc and isinstance(svc[k], (int, float)):
            return float(svc[k]) / 1000.0
        return None

    # ---------- 记账 ----------

    def record(
        self,
        *,
        stage: str,
        service: str,
        units: float,
        unit: str,
        bucket: str = "remote",
        model: str = "",
        price: float | None = None,
        note: str = "",
        elapsed_s: float = 0.0,
        currency: str | None = None,
    ) -> CostEntry:
        if price is None:
            price = self.unit_price(service, unit)
        if price is None:
            cost: float | str = UNKNOWN
        else:
            cost = round(float(price) * float(units), 6)
        e = CostEntry(
            stage=stage, service=service, model=model, bucket=bucket,
            units=round(float(units), 4), unit=unit, unit_price=price,
            cost=cost, currency=currency or self.currency, note=note,
            elapsed_s=round(float(elapsed_s), 3),
        )
        self.entries.append(e)
        return e

    def local_gpu(self, stage: str, service: str, *, seconds: float,
                  model: str = "", note: str = "", price: float | None = None) -> CostEntry:
        """本地 GPU 时间。默认单价为 0（自己的卡不按 API 计价），只累计秒数。"""
        self.local_gpu_seconds += max(0.0, seconds)
        if price is None:
            price = _deep_get(self.prices, "local", "gpu_second")
            if price is None:
                price = 0.0  # 本地资源按 0 计，但秒数如实记录
        return self.record(
            stage=stage, service=service, model=model, bucket="local",
            units=seconds, unit=UNIT_GPU_SECOND, price=float(price), note=note,
            elapsed_s=seconds,
        )

    def local_cpu(self, stage: str, service: str, *, seconds: float,
                  note: str = "") -> CostEntry:
        self.local_cpu_seconds += max(0.0, seconds)
        price = _deep_get(self.prices, "local", "cpu_second") or 0.0
        return self.record(
            stage=stage, service=service, bucket="local", units=seconds,
            unit=UNIT_CPU_SECOND, price=float(price), note=note, elapsed_s=seconds,
        )

    def remote(self, stage: str, service: str, unit: str, units: float, *,
               model: str = "", note: str = "", elapsed_s: float = 0.0) -> CostEntry:
        return self.record(
            stage=stage, service=service, model=model, bucket="remote",
            units=units, unit=unit, note=note, elapsed_s=elapsed_s,
        )

    def tokens(self, stage: str, service: str, *, model: str,
               prompt_tokens: int = 0, completion_tokens: int = 0,
               elapsed_s: float = 0.0) -> list[CostEntry]:
        out = []
        if prompt_tokens:
            out.append(self.remote(stage, service, UNIT_TOKEN_IN, prompt_tokens,
                                   model=model, note="prompt"))
        if completion_tokens:
            out.append(self.remote(stage, service, UNIT_TOKEN_OUT, completion_tokens,
                                   model=model, note="completion"))
        return out

    def storage(self, stage: str, *, nbytes: int, note: str = "") -> CostEntry:
        self.storage_bytes += max(0, int(nbytes))
        gb_hour = nbytes / (1024 ** 3)
        price = _deep_get(self.prices, "local", "storage_gb_hour")
        return self.record(
            stage=stage, service="storage", bucket="local",
            units=round(gb_hour, 6), unit=UNIT_GB_HOUR,
            price=float(price) if isinstance(price, (int, float)) else 0.0,
            note=note or f"{nbytes / 1e6:.1f}MB",
        )

    # ---------- 预算 ----------

    def known_remote_total(self) -> float:
        return round(sum(e.cost for e in self.entries
                         if e.bucket == "remote" and e.known), 6)

    def unknown_entries(self) -> list[CostEntry]:
        return [e for e in self.entries if not e.known]

    def would_exceed(self, projected_cost: float = 0.0) -> bool:
        b = self.budget_cny
        if b is None:
            return False
        return (self.known_remote_total() + max(0.0, projected_cost)) > b

    def require_budget(self, projected_cost: float = 0.0, *, what: str = "") -> None:
        """付费调用前调用；超预算直接抛错，调用方负责降级到本地路径。"""
        if self.would_exceed(projected_cost):
            raise BudgetExceeded(
                f"预算上限 {self.budget_cny} {self.currency} 命中："
                f"已花 {self.known_remote_total():.4f}，本次预计 {projected_cost:.4f}"
                + (f"（{what}）" if what else "")
            )

    # ---------- 汇总 ----------

    def totals(self) -> dict:
        remote_known = 0.0
        remote_unknown_units = 0.0
        local_known = 0.0
        by_service: dict[str, dict] = {}
        for e in self.entries:
            svc = by_service.setdefault(
                e.service,
                {"units": {}, "cost": 0.0, "unknown": 0, "bucket": e.bucket},
            )
            svc["units"][e.unit] = round(svc["units"].get(e.unit, 0.0) + e.units, 3)
            if e.known:
                svc["cost"] = round(svc["cost"] + float(e.cost), 6)
                if e.bucket == "remote":
                    remote_known += float(e.cost)
                else:
                    local_known += float(e.cost)
            else:
                svc["unknown"] += 1
                if e.bucket == "remote":
                    remote_unknown_units += e.units

        return {
            "project": self.project_id,
            "currency": self.currency,
            "budget_cny": self.budget_cny,
            "budget_exceeded": bool(self.budget_cny is not None
                                    and remote_known > self.budget_cny),
            "remote_api_cost": round(remote_known, 6),
            "local_notional_cost": round(local_known, 6),
            "total_known_cost": round(remote_known + local_known, 6),
            "unknown_entries": len(self.unknown_entries()),
            "unknown_remote_units": round(remote_unknown_units, 3),
            "local_gpu_seconds": round(self.local_gpu_seconds, 2),
            "local_cpu_seconds": round(self.local_cpu_seconds, 2),
            "storage_mb": round(self.storage_bytes / 1e6, 2),
            "entries": len(self.entries),
            "by_service": by_service,
        }

    def to_dict(self) -> dict:
        return {
            "totals": self.totals(),
            "prices": self.prices,
            "entries": [e.to_dict() for e in self.entries],
        }

    def write(self, path: Path | None = None, md_path: Path | None = None) -> Path | None:
        target = Path(path) if path else self.ledger
        if target is None:
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        if md_path is not None:
            Path(md_path).parent.mkdir(parents=True, exist_ok=True)
            Path(md_path).write_text(self.report_markdown(), encoding="utf-8")
        return target

    def report_markdown(self) -> str:
        t = self.totals()
        cur = t["currency"]
        lines = [
            "# 成本报告",
            "",
            f"- 项目：{self.project_id or '（未命名）'}",
            f"- 币种：{cur}",
            f"- 预算上限：{t['budget_cny'] if t['budget_cny'] is not None else '未设置'}"
            + ("　**已超预算**" if t["budget_exceeded"] else ""),
            f"- 远程 API 成本：**{t['remote_api_cost']:.4f} {cur}**",
            f"- 本地名义成本：{t['local_notional_cost']:.4f} {cur}"
            f"（GPU {t['local_gpu_seconds']:.1f}s / CPU {t['local_cpu_seconds']:.1f}s）",
            f"- 价格未知条目：{t['unknown_entries']} 条",
            "",
            "## 分服务明细",
            "",
            "| 服务 | 归属 | 计量 | 金额 | 未知条目 |",
            "|---|---|---|---|---|",
        ]
        for name, svc in sorted(t["by_service"].items()):
            units = " / ".join(f"{k}={v}" for k, v in svc["units"].items())
            lines.append(
                f"| {name} | {svc['bucket']} | {units} | {svc['cost']:.4f} {cur} | {svc['unknown']} |"
            )
        unknown = self.unknown_entries()
        if unknown:
            lines += ["", "## 价格未配置（UNKNOWN，未计入金额）", "",
                      "| 阶段 | 服务 | 模型 | 用量 |", "|---|---|---|---|"]
            for e in unknown[:40]:
                lines.append(f"| {e.stage} | {e.service} | {e.model or '-'} | {e.units} {e.unit} |")
            lines += ["", "> 在 `storyvision.yaml` 的 `pricing.services` 下补齐单价即可自动折算。"]
        return "\n".join(lines) + "\n"


def estimate_image_cost(cm: CostManager, count: int, service: str = "image_api") -> float | None:
    """按单价预估 N 张图费用；未知返回 None（而不是 0）。"""
    p = cm.unit_price(service, UNIT_IMAGE)
    return None if p is None else round(p * count, 6)


def estimate_video_seconds(cm: CostManager, seconds: float, service: str = "video_api") -> float | None:
    p = cm.unit_price(service, UNIT_VIDEO_SECOND)
    return None if p is None else round(p * seconds, 6)
