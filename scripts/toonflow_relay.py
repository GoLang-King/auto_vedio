"""Toonflow ← 本地 LLM Relay 接入与验收。

Toonflow 2.0.12 的供应商配置落在 `~/.local/share/toonflow/data/settings.json`
的 `settings.customProviders`（Electrobun 主进程用 conf 读写，见 bundle 里的
`conf.set("settings", ...)`）。本脚本做四件事：

1. 备份并写入一条指向本地 relay 的自定义供应商（不覆盖其他配置）。
2. 重启 Toonflow 后重新读取 settings.json，证明配置持久化。
3. 通过同一个 base_url/model 真实调用一次 LLM：中文长文本 + 要求 JSON 输出，
   校验返回是合法 JSON，并记录 token 用量与耗时。
4. 用 1ms 超时验证错误处理路径（连接失败必须报错，不能静默成功）。

全部结论以 JSON 证据落盘，不做"能访问就等于成功"的推断。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

DATA = Path.home() / ".local" / "share" / "toonflow" / "data"
SETTINGS = DATA / "settings.json"
START = Path.home() / "Dev" / "Projects" / "Toonflow" / "start-toonflow.sh"

BASE_URL = "http://127.0.0.1:8899/v1"
MODEL = "qwen4-35b-a3b"
PROVIDER_ID = "sv-local-relay"


def _get(url: str, timeout: float = 10.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def relay_models(base_url: str = BASE_URL) -> list[str]:
    try:
        data = _get(base_url.rstrip("/") + "/models")
        return [m.get("id", "") for m in data.get("data", [])]
    except Exception:
        return []


def chat(prompt: str, *, timeout: float = 120.0, model: str = MODEL,
         base_url: str = BASE_URL, api_key: str = "local") -> dict:
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是分镜师，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"},
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode())
    elapsed = time.monotonic() - t0
    return {
        "elapsed_s": round(elapsed, 2),
        "content": data["choices"][0]["message"]["content"],
        "usage": data.get("usage") or {},
        "model": data.get("model"),
    }


def write_provider(base_url: str = BASE_URL, model: str = MODEL) -> dict:
    """把本地 relay 写进 Toonflow 的自定义供应商列表（幂等）。"""
    if not SETTINGS.exists():
        return {"ok": False, "error": f"settings.json 不存在: {SETTINGS}"}
    shutil.copy2(SETTINGS, SETTINGS.with_suffix(".json.bak"))
    data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    settings = data.setdefault("settings", {})
    providers = settings.setdefault("customProviders", [])
    entry = {
        "id": PROVIDER_ID,
        "label": "StoryVision 本地 Relay",
        "apiUrl": base_url,
        "protocol": "openai-chat",
        "apiKey": "local",
        "models": [
            {"id": model, "label": model, "type": "text"},
        ],
    }
    providers = [p for p in providers if p.get("id") != PROVIDER_ID]
    providers.append(entry)
    settings["customProviders"] = providers
    SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "provider": entry, "settings_path": str(SETTINGS)}


def restart_toonflow() -> dict:
    """重启 Toonflow 并回读配置，验证"重启后仍有效"。"""
    subprocess.run(["pkill", "-f", "toonflow/bin"], capture_output=True)
    time.sleep(2)
    if not START.exists():
        return {"ok": False, "error": f"启动脚本不存在: {START}"}
    p = subprocess.run(["bash", str(START)], capture_output=True, text=True, timeout=120)
    time.sleep(3)
    data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    kept = [c for c in data.get("settings", {}).get("customProviders", [])
            if c.get("id") == PROVIDER_ID]
    return {
        "ok": bool(kept),
        "stdout": (p.stdout or "").strip()[-400:],
        "stderr": (p.stderr or "").strip()[-400:],
        "persisted_provider": kept[0] if kept else None,
    }


def verify(timeout_probe: bool = True) -> dict:
    long_cn = (
        "请把下面这段小说拆成分镜，输出 JSON："
        '{"title": "...", "shots": [{"shot_id": "S01", "shot_size": "近景", "emotion": "紧张"}]}。'
        "小说：老宅的灯又灭了。林岚摸着墙往前走，指尖碰到一层潮湿的灰。"
        "她记得小时候这面墙上挂着一张全家福，父亲站在最右边，脸被闪光灯照得发白。"
        "身后传来木地板被压出的轻响，一下，两下，停在她背后三步远的地方。"
        "她没有回头，只是把手电筒往上举，光柱里浮起的灰尘像一场很慢的雪。"
    )
    out: dict = {
        "base_url": BASE_URL,
        "model": MODEL,
        "models_visible": relay_models(),
    }
    try:
        r = chat(long_cn)
        content = r["content"]
        parsed = json.loads(content)
        out["llm_call"] = {
            "ok": True,
            "elapsed_s": r["elapsed_s"],
            "usage": r["usage"],
            "json_ok": True,
            "keys": list(parsed)[:8],
            "chars": len(content),
            "cn_ok": any("\u4e00" <= ch <= "\u9fff" for ch in content),
        }
    except Exception as e:
        out["llm_call"] = {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}
        return out

    # 结构化输出的最小结构校验
    shots = parsed.get("shots") if isinstance(parsed, dict) else None
    out["structure_ok"] = bool(isinstance(shots, list) and shots)
    out["sample_shot"] = shots[0] if out["structure_ok"] else None

    if timeout_probe:
        try:
            chat("hi", timeout=0.001)
            out["timeout_probe"] = {"ok": False, "note": "1ms 超时竟然成功，错误处理可疑"}
        except Exception as e:
            out["timeout_probe"] = {"ok": True, "error": type(e).__name__}
    return out


def main() -> None:
    result: dict = {"configured": write_provider()}
    result["restart"] = restart_toonflow()
    result["relay"] = verify()
    relay = result["relay"]
    result["verdict"] = bool(
        result["configured"].get("ok")
        and result["restart"].get("ok")
        and relay.get("llm_call", {}).get("ok")
        and relay.get("structure_ok")
    )
    out = Path("artifacts/toonflow_relay_evidence.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2)[:3000])
    print(f"\n证据：{out}")


if __name__ == "__main__":
    main()
