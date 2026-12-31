"""StoryVision V16 密钥管理器与全链路脱敏器。

严格遵循工作边界：
- 凭据仅从独立密钥存储（`~/.config/storyvision/*.env`，权限 0600，或系统环境变量）只读加载；
- 缺失时返回结构化降级状态，绝不崩溃或伪造成功；
- 提供全局 `redact_obj` / `redact_text`，确保任何日志、请求追踪、报错和验收报告绝不出现真实密钥值。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

VAULT_DIR = Path.home() / ".config" / "storyvision"

_KNOWN_KEYS = (
    "OPENCODE_API_KEY",
    "STORYVISION_LLM_API_KEY",
    "PEXELS_API_KEY",
    "STORYVISION_PEXELS_API_KEY",
    "PIXABAY_API_KEY",
    "STORYVISION_PIXABAY_API_KEY",
    "TELA_API_KEY",
)

_SECRET_PATTERN = re.compile(
    r"(oc_sk_[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9._-]{12,})"
)


def _read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            val = v.strip().strip('"').strip("'")
            if val:
                out[k.strip()] = val
    except OSError:
        return {}
    return out


def get_secret(name: str, *aliases: str) -> str:
    """按优先级读取密钥：环境变量 -> ~/.config/storyvision/{opencode,providers}.env。"""
    candidates = (name, *aliases)
    for key in candidates:
        val = os.environ.get(key, "").strip()
        if val:
            return val
    for fname in ("opencode.env", "providers.env", "credentials.env"):
        store = _read_env_file(VAULT_DIR / fname)
        for key in candidates:
            if store.get(key):
                return store[key]
    return ""


def _active_secret_values() -> list[str]:
    vals: list[str] = []
    for k in _KNOWN_KEYS:
        v = get_secret(k)
        if v and len(v) >= 6:
            vals.append(v)
    return sorted(set(vals), key=len, reverse=True)


def redact_text(text: str) -> str:
    if not text:
        return text
    out = str(text)
    for secret in _active_secret_values():
        out = out.replace(secret, "[REDACTED_SECRET]")
    out = _SECRET_PATTERN.sub(
        lambda m: "Bearer [REDACTED]" if m.group(0).startswith("Bearer ") else "[REDACTED_KEY]",
        out,
    )
    return out


def redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in ("api_key", "secret", "authorization", "cookie", "token")) and isinstance(v, str) and v:
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_obj(v)
        return out
    if isinstance(obj, list):
        return [redact_obj(x) for x in obj]
    if isinstance(obj, tuple):
        return tuple(redact_obj(x) for x in obj)
    return obj


def credential_health_summary() -> dict[str, dict[str, Any]]:
    opencode_ok = bool(get_secret("OPENCODE_API_KEY"))
    pexels_ok = bool(get_secret("PEXELS_API_KEY", "STORYVISION_PEXELS_API_KEY"))
    pixabay_ok = bool(get_secret("PIXABAY_API_KEY", "STORYVISION_PIXABAY_API_KEY"))
    yt_cookies = os.environ.get("STORYVISION_YTDLP_COOKIES", "").strip()
    return {
        "opencode": {
            "configured": opencode_ok,
            "fallback": "disabled (严格禁止静默替换导演模型)",
            "status": "ready" if opencode_ok else "unavailable_missing_opencode_api_key",
        },
        "freesound": {
            "configured": bool(get_secret("FREESOUND_API_KEY")),
            "fallback": "openverse_sfx + internet_archive_sfx + local_sfx_library",
            "status": "ready" if get_secret("FREESOUND_API_KEY") else "missing_api_key (可在 ~/.config/storyvision/providers.env 配置 FREESOUND_API_KEY)",
        },
        "pexels": {
            "configured": pexels_ok,
            "fallback": "unsplash_napi + openverse + wikimedia + local_semantic_vault",
            "status": "ready" if pexels_ok else "missing_api_key (可在 ~/.config/storyvision/providers.env 配置 PEXELS_API_KEY)",
        },
        "pixabay": {
            "configured": pixabay_ok,
            "fallback": "internet_archive_hd + unsplash_napi + local_semantic_vault",
            "status": "ready" if pixabay_ok else "missing_api_key (可在 ~/.config/storyvision/providers.env 配置 PIXABAY_API_KEY)",
        },
        "youtube_cookies": {
            "configured": bool(yt_cookies and Path(yt_cookies).is_file()),
            "fallback": "anonymous_yt_dlp_public_extractor",
            "status": "cookie_file_ready" if (yt_cookies and Path(yt_cookies).is_file()) else "anonymous_public_mode",
        },
    }
