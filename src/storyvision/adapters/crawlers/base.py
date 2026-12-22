"""Shared plumbing for the crawler adapters."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

import requests


class CrawlerError(Exception):
    """An error that should be shown to the user as-is."""

    def __init__(self, message: str, *, status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def repo_root() -> Path:
    # .../auto_vedio/src/storyvision/adapters/crawlers/base.py -> repo root
    return Path(__file__).resolve().parents[4]


def web_artifacts() -> Path:
    raw = os.environ.get("STORYVISION_WEB_DIR", "./artifacts/web")
    return Path(raw).resolve()


def crawler_root() -> Path:
    root = web_artifacts() / "_crawler"
    root.mkdir(parents=True, exist_ok=True)
    return root


def asset_dir(name: str) -> Path:
    path = crawler_root() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def clean_text(value: Any, limit: int = 4000) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def slug(value: str, *, fallback: str = "item", limit: int = 60) -> str:
    value = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", str(value or ""))
    value = re.sub(r"\s+", " ", value).strip(" ._-")
    return (value[:limit].strip() or fallback)


def external_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6"})
    return session


def local_session() -> requests.Session:
    """Session for 127.0.0.1 helpers: never route loopback through an HTTP proxy."""
    session = requests.Session()
    session.trust_env = False
    return session


def looks_like_url(text: str) -> bool:
    return bool(re.match(r"^https?://", (text or "").strip(), re.I))


_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"'“”‘’]+", re.I)
_URL_TRAILING = ".,;:!?)]}）】》〉」』，。；：！？、"


def extract_url(text: str) -> str:
    """Return the first http(s) URL in text, stripping prose punctuation.

    App share copy (Douyin/Bilibili) wraps the link in Chinese prose such as
    ``7.43 复制打开抖音，看看… https://v.douyin.com/xxx/ :9pm``.  Treat the
    embedded link as a link, not as search keywords.
    """
    match = _URL_IN_TEXT.search(text or "")
    if not match:
        return ""
    return match.group(0).rstrip(_URL_TRAILING)


def now() -> float:
    return time.time()


def atomic_write_json(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(__import__("json").dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)


def read_json(path: Path) -> dict | None:
    try:
        import json

        return json.loads(path.read_text("utf-8"))
    except Exception:
        return None
