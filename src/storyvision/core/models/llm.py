"""LLM 适配器：国产廉价大模型（OpenAI 兼容接口）→ 镜头单 JSON。

- 无 instructor 依赖时用原生 JSON mode + 重试修复
- 有 instructor 时自动升级（plugins 化，核心不改）
- 输出经 ShotCard 列表 pydantic 校验，坏字段直接报错而非静默吞掉
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

from storyvision.core.shot_manager.shot import ShotCard

SHOT_LIST_SCHEMA = {
    "type": "object",
    "properties": {
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "shot_id": {"type": "string"},
                    "plot_basis": {"type": "string", "description": "对应原文片段"},
                    "character_ids": {"type": "array", "items": {"type": "string"}},
                    "costume_props": {"type": "object"},
                    "framing": {"type": "string", "enum": ["远景", "全景", "中景", "近景", "特写"]},
                    "action": {"type": "string", "description": "首帧状态→动作过程→尾帧状态"},
                    "duration_s": {"type": "number"},
                    "narration": {"type": "string"},
                    "is_key_shot": {"type": "boolean", "description": "连续动作/关键道具交接=true"},
                },
                "required": ["shot_id", "plot_basis", "framing", "action", "narration", "is_key_shot"],
            },
        }
    },
    "required": ["shots"],
}

SYSTEM_PROMPT = """你是分镜师。把小说章节拆成镜头单 JSON。规则：
1. 每镜 2-5 秒；景别只用：远景/全景/中景/近景/特写
2. action 必须写成"首帧状态→动作过程→尾帧状态"三段式
3. is_key_shot：连续动作、关键道具交接、情绪特写为 true；对白反应、空镜为 false
4. narration 是该镜旁白（将用于定时间线），没有则空字符串
5. plot_basis 必须是原文中支持该镜头的片段
6. 只输出 JSON，不要解释"""


class LLMError(RuntimeError):
    pass


def llm_settings(config_path=None, **overrides) -> dict:
    """Use active StoryVision director profile when no explicit env/override is forced; fallback to loopback Qwen."""
    from storyvision.core.config import load_config

    cfg = load_config(config_path)["llm"]
    if not overrides and not os.getenv("STORYVISION_LLM_MODEL") and not os.getenv("STORYVISION_LLM_BASE_URL"):
        try:
            from storyvision.core.director.opencode_director import (
                _load_opencode_api_key,
                get_director_model_state,
            )

            st = get_director_model_state()
            eff = st.get("effective_profile")
            if eff in {"opencode_deepseek_v41_flash", "hybrid_qwen_vision_deepseek"}:
                key = _load_opencode_api_key()
                if key:
                    return {
                        "model": "deepseek-v4.1-flash",
                        "base_url": "https://opencode.ai/inference/go/openai/v1",
                        "api_key": key,
                    }
        except Exception:
            pass
    return {
        "model": overrides.get("model") or os.getenv("STORYVISION_LLM_MODEL") or cfg.get("model") or "qwen4-35b-a3b",
        "base_url": overrides.get("base_url") or os.getenv("STORYVISION_LLM_BASE_URL") or cfg.get("base_url") or "http://127.0.0.1:8899/v1",
        "api_key": overrides.get("api_key") or os.getenv("STORYVISION_LLM_API_KEY") or cfg.get("api_key") or "",
    }


def _chat(messages: list[dict], *, model: str, base_url: str, api_key: str,
          json_mode: bool = True, temperature: float = 0.3,
          usage_out: dict | None = None, max_tokens: int | None = None, timeout_s: float | None = None) -> str:
    """OpenAI 兼容 /chat/completions 最小客户端（无第三方依赖）。

    `usage_out` 非空时回填真实 token 用量，供成本核算使用
    （不猜、不估算：以服务端返回的 usage 为准）。
    """
    url = base_url.rstrip("/") + "/chat/completions"
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if json_mode and os.getenv("STORYVISION_LLM_JSON_MODE", "1") != "0":
        body["response_format"] = {"type": "json_object"}
    headers_dict = {
        "Content-Type": "application/json",
        **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
    }
    if "opencode.ai" in url:
        import time as _t
        headers_dict["x-opencode-session"] = f"storyvision-atelier-{int(_t.time())}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers=headers_dict,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s or int(os.getenv("STORYVISION_LLM_TIMEOUT", "240"))) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, ConnectionRefusedError) or "Connection refused" in str(reason):
            raise LLMError(
                f"LLM 服务不可达（{base_url}）：连接被拒绝。请启动本机 LLM relay/模型服务，"
                "或检查 storyvision.yaml 的 llm.base_url 配置。"
            ) from exc
        raise LLMError(f"LLM 服务请求失败（{base_url}）：{reason}") from exc
    except TimeoutError as exc:
        raise LLMError(f"LLM 服务响应超时（{base_url}）：请检查模型服务负载或增大 STORYVISION_LLM_TIMEOUT") from exc
    if usage_out is not None:
        u = data.get("usage") or {}
        usage_out.update({
            "prompt_tokens": int(u.get("prompt_tokens") or 0),
            "completion_tokens": int(u.get("completion_tokens") or 0),
            "total_tokens": int(u.get("total_tokens") or 0),
            "model": data.get("model") or model,
        })
    choice = data["choices"][0]
    answer = choice["message"].get("content")
    if choice.get("finish_reason") == "length":
        raise ValueError("模型输出达到长度上限，JSON 被截断")
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("模型返回空文本")
    return answer


def _extract_json(text: str) -> dict:
    """从模型输出中抽取 JSON（容忍 ```json 围栏和前后废话）。"""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def chapter_to_shot_cards(
    chapter_text: str,
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    max_retries: int = 2,
    config_path=None,
) -> list[ShotCard]:
    """小说章节 → 校验过的镜头单。

    解析顺序：显式参数 > storyvision.yaml > 环境变量 > 内置默认。
    环境变量：STORYVISION_LLM_MODEL / STORYVISION_LLM_BASE_URL / STORYVISION_LLM_API_KEY
    """
    settings = llm_settings(config_path, model=model, base_url=base_url, api_key=api_key)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"章节文本：\n\n{chapter_text}"},
    ]
    last_err: Exception | None = None
    raw = ""
    for attempt in range(max_retries + 1):
        try:
            raw = _chat(messages, **settings)
            data = _extract_json(raw)
            cards = [ShotCard.model_validate(item) for item in data["shots"]]
            if not cards:
                raise LLMError("镜头单为空")
            return cards
        except Exception as e:  # JSON 坏 → 把错误喂回去让模型修
            last_err = e
            messages.append({"role": "assistant", "content": raw})
            messages.append({
                "role": "user",
                "content": f"上面的输出无法解析（{e}）。只输出符合要求的 JSON。",
            })
    raise LLMError(f"镜头单生成失败（重试 {max_retries} 次）: {last_err}")
