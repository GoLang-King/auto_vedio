"""StoryVision V15.1 — OpenCode DeepSeek V4.1 Flash 导演模型引擎与本地 Qwen 回退。

设计原则：
- 密钥仅从环境变量 OPENCODE_API_KEY 或 ~/.config/storyvision/opencode.env 读取；
- 严禁在日志、返回值、报错或前端中泄露任何 API Key；
- 默认使用 OpenCode `deepseek-v4.1-flash` 作为主导演模型，离线或超时自动回退至本地 127.0.0.1:8899 Qwen。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

OPENCODE_ENV_PATH = Path.home() / ".config" / "storyvision" / "opencode.env"
DIRECTOR_PREF_PATH = Path.home() / ".cache" / "storyvision" / "director_model.json"

DIRECTOR_PROFILES: dict[str, dict[str, Any]] = {
    "hybrid_qwen_vision_deepseek": {
        "id": "hybrid_qwen_vision_deepseek",
        "label_zh": "Qwen视觉理解 + DeepSeek剧情导演（V15.2实测协同）",
        "provider": "opencode_hybrid",
        "model": "deepseek-v4.1-flash",
        "endpoint": "https://opencode.ai/inference/go/openai/v1/chat/completions",
        "strengths": "本地Qwen提取参考片视觉/节奏特征 + DeepSeek编写强反差包袱与跨镜状态继承",
    },
    "opencode_deepseek_v41_flash": {
        "id": "opencode_deepseek_v41_flash",
        "label_zh": "OpenCode DeepSeek V4.1 Flash（纯文本主导演）",
        "provider": "opencode",
        "model": "deepseek-v4.1-flash",
        "endpoint": "https://opencode.ai/inference/go/openai/v1/chat/completions",
        "strengths": "强喜剧包袱、反差剧情、结构化分镜 JSON 稳定、响应约 5-12 秒",
    },
    "local_qwen": {
        "id": "local_qwen",
        "label_zh": "本地 Qwen4-35B-A3B（离线兜底导演）",
        "provider": "local_relay",
        "model": "qwen4-35b-a3b",
        "endpoint": "http://127.0.0.1:8899/v1/chat/completions",
        "strengths": "纯本地离线运行、零外部网络依赖",
    },
}

DEFAULT_DIRECTOR_PROFILE = "hybrid_qwen_vision_deepseek"


def _load_opencode_api_key() -> str:
    key = os.environ.get("OPENCODE_API_KEY", "").strip()
    if key:
        return key
    if OPENCODE_ENV_PATH.is_file():
        try:
            for line in OPENCODE_ENV_PATH.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("OPENCODE_API_KEY="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if val:
                        return val
        except OSError:
            return ""
    return ""


def get_director_model_state() -> dict[str, Any]:
    active = DEFAULT_DIRECTOR_PROFILE
    if DIRECTOR_PREF_PATH.is_file():
        try:
            saved = json.loads(DIRECTOR_PREF_PATH.read_text(encoding="utf-8"))
            if saved.get("active_profile") in DIRECTOR_PROFILES:
                active = saved["active_profile"]
        except Exception:
            pass
    has_key = bool(_load_opencode_api_key())
    if active in {"opencode_deepseek_v41_flash", "hybrid_qwen_vision_deepseek"} and not has_key:
        effective = "local_qwen"
    else:
        effective = active
    return {
        "active_profile": active,
        "effective_profile": effective,
        "opencode_key_configured": has_key,
        "profiles": list(DIRECTOR_PROFILES.values()),
    }


def set_director_model_profile(profile_id: str) -> dict[str, Any]:
    if profile_id not in DIRECTOR_PROFILES:
        raise ValueError(f"不支持的导演模型配置: {profile_id}")
    DIRECTOR_PREF_PATH.parent.mkdir(parents=True, exist_ok=True)
    DIRECTOR_PREF_PATH.write_text(
        json.dumps({"active_profile": profile_id, "updated_at": time.time()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return get_director_model_state()


def _http_post_chat(
    endpoint: str,
    model: str,
    messages: list[dict[str, str]],
    *,
    api_key: str = "",
    extra_headers: dict[str, str] | None = None,
    temperature: float = 0.7,
    max_tokens: int = 3600,
    timeout_s: float = 60.0,
    json_mode: bool = False,
) -> tuple[str, dict[str, Any]]:
    body_dict: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        body_dict["response_format"] = {"type": "json_object"}
    payload = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "StoryVision/15.1",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = json.loads(resp.read().decode("utf-8", errors="replace"))
    elapsed = round(time.monotonic() - t0, 3)
    choices = raw.get("choices") or []
    content = ""
    if choices:
        content = str((choices[0].get("message") or {}).get("content") or "")
    usage = raw.get("usage") or {}
    return content, {"elapsed_s": elapsed, "usage": usage, "model": raw.get("model", model)}


def call_director_llm(
    system_prompt: str,
    user_prompt: str,
    *,
    profile_override: str | None = None,
    temperature: float = 0.7,
    max_tokens: int = 3600,
    timeout_s: float = 60.0,
    json_mode: bool = False,
) -> tuple[str, dict[str, Any]]:
    """调用当前选定的导演模型，主模型不可用时自动安全回退到本地 Qwen。"""
    state = get_director_model_state()
    primary = profile_override if profile_override in DIRECTOR_PROFILES else state["effective_profile"]
    order = [primary] + [p for p in ("opencode_deepseek_v41_flash", "local_qwen") if p != primary]
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    errors: list[str] = []
    for pid in order:
        prof = DIRECTOR_PROFILES[pid]
        api_key = ""
        extra: dict[str, str] = {}
        if prof["provider"] in {"opencode", "opencode_hybrid"}:
            api_key = _load_opencode_api_key()
            if not api_key:
                errors.append("opencode: key_not_configured")
                continue
            extra["x-opencode-session"] = f"storyvision-v152-{int(time.time())}"
        try:
            text, info = _http_post_chat(
                prof["endpoint"],
                prof["model"],
                messages,
                api_key=api_key,
                extra_headers=extra,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_s=timeout_s,
                json_mode=json_mode,
            )
            if text.strip():
                return text, {
                    "profile_id": pid,
                    "provider": prof["provider"],
                    "model": info.get("model", prof["model"]),
                    "elapsed_s": info.get("elapsed_s", 0.0),
                    "usage": info.get("usage", {}),
                    "fallback_used": pid != primary,
                    "prior_errors": errors,
                }
            errors.append(f"{pid}: empty_response")
        except Exception as exc:  # noqa: BLE001
            # 脱敏，确保绝不输出密钥
            msg = str(exc).replace(api_key, "***") if api_key else str(exc)
            errors.append(f"{pid}: {msg[:180]}")
    raise RuntimeError("所有导演模型均调用失败: " + " | ".join(errors))
