"""配置加载：YAML 文件 + 环境变量覆盖，新增配置项不改代码。

优先级：环境变量 STORYVISION_<KEY> > 项目配置 <cwd>/storyvision.yaml > 内置默认。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

_DEFAULTS: dict[str, Any] = {
    "llm": {"provider": "openai_compat", "model": "", "base_url": "", "api_key": ""},
    "image": {"backend": "tela", "comfyui_url": "http://127.0.0.1:8188"},
    "video": {"default_backend": "tela", "fallback_backend": "", "size": "480p", "aspect": "9:16"},
    "tts": {"backend": "edge"},
    "tela": {
        "bin": "tela",
        "models_dir": None,
        "checkpoint": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "dwd_adapter": "pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors",
        "steps": 2,
        # 本地常驻 Tela HTTP 推理服务（tela serve，开机由 deploy/tela-serve.service 启动）
        "api_url": "http://127.0.0.1:8765",
        # http = 调用常驻推理服务并复用显存；cli = 兼容旧独立 tela render 子进程
        "mode": "http",
        "api_timeout_s": 1800,
    },
    "storage": {"db": "storyvision.db", "artifacts": "./out"},
    "budget": {"max_retries_per_shot": 3, "max_cost_per_chapter": 1.0},
    # 价格表默认全部未知：不配置就标 UNKNOWN，绝不默认 0
    "pricing": {
        "currency": "CNY",
        "budget_cny": None,
        "local": {"gpu_second": 0.0, "cpu_second": 0.0, "storage_gb_hour": None},
        "services": {},
    },
    "audio": {"music_dir": "", "allow_synth_music": True, "duck_db": -9.0},
    # 爬虫代理池：YAML 列表或逗号分隔字符串；STORYVISION_PROXY_POOL 环境变量优先。
    "crawler": {
        "proxy_pool": [],
        "proxy_file": "",
        "proxy_cooldown_s": 45,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _shallow_copy_defaults() -> dict[str, Any]:
    """默认值深拷贝，避免调用方就地修改污染全局。"""
    import copy

    return copy.deepcopy(_DEFAULTS)


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    cfg = _shallow_copy_defaults()
    if path is None:
        path = Path("storyvision.yaml")
    p = Path(path)
    if p.exists():
        cfg = _deep_merge(cfg, yaml.safe_load(p.read_text()) or {})
    # 环境变量覆盖：STORYVISION_VIDEO__DEFAULT_BACKEND=wan
    for env_key, env_val in os.environ.items():
        if not env_key.startswith("STORYVISION_"):
            continue
        parts = env_key[len("STORYVISION_"):].lower().split("__")
        node = cfg
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = env_val
    return cfg
