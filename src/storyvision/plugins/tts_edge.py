"""TTS 后端：edge-tts（免费在线，中文多音色）。

角色 voice 映射到固定音色，保证同一角色跨镜头音色一致。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import time
from uuid import uuid4
from pathlib import Path

from storyvision.core.file_lock import lock_fd
from storyvision.plugins import registry

# 中文音色池：按性别/年龄/气质分配，同一角色固定一个
ZH_VOICES = {
    "female_young": "zh-CN-XiaoxiaoNeural",
    "female_mature": "zh-CN-XiaoyiNeural",
    "female_soft": "zh-CN-liaoning-XiaobeiNeural",
    "male_young": "zh-CN-YunxiNeural",
    "male_mature": "zh-CN-YunjianNeural",
    "male_deep": "zh-CN-YunyangNeural",
    # 旁白用专业播报音色，暗黑题材比活泼的 Yunxia 更合适
    "narrator": "zh-CN-YunyangNeural",
}

# 通用回退：男/女/旁白
DEFAULT_VOICE = "narrator"


def pick_voice(voice_hint: str = "", gender_hint: str = "") -> str:
    """按中文描述挑音色。

    优先级：明确性别 > 声音特质关键词 > 兜底旁白。
    性别判断放最前，避免"中低音、尾音略硬"这类描述被误判成男声。
    """
    h = f"{voice_hint or ''} {gender_hint or ''}"
    is_female = bool(re.search(r"女|她|姑娘|少女|姐|母|妻|姨|婶", h))
    is_male = bool(re.search(r"男|他|少年|父|叔|伯|兄|爷", h))

    if is_female and not is_male:
        if re.search(r"低|沉|沙|哑|成熟|年长", h):
            return ZH_VOICES["female_mature"]
        return ZH_VOICES["female_young"]
    if is_male and not is_female:
        if re.search(r"低沉|浑厚|磁性|沙哑|老|成熟", h):
            return ZH_VOICES["male_mature"]
        return ZH_VOICES["male_young"]
    # 性别不明 → 声音特质
    if re.search(r"低沉|浑厚|磁性|沙哑|男", h):
        return ZH_VOICES["male_mature"]
    if re.search(r"清亮|温柔|柔|女", h):
        return ZH_VOICES["female_young"]
    return ZH_VOICES[DEFAULT_VOICE]


@registry.register("tts_backend", "edge")
class EdgeTTSBackend:
    name = "edge"

    def __init__(self, rate: str = "+0%", volume: str = "+0%", pitch: str = "+0Hz"):
        self.rate = rate
        self.volume = volume
        self.pitch = pitch

    def health(self) -> bool:
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            return False
        return True

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        voice: str = "",
        voice_hint: str = "",
        gender_hint: str = "",
    ) -> dict:
        """合成一段语音到 out_path（mp3），返回元信息。"""
        out_path.parent.mkdir(parents=True, exist_ok=True)
        voice = voice or pick_voice(voice_hint, gender_hint)
        with out_path.with_suffix(".tts.lock").open("a") as lock:
            lock_fd(lock.fileno())
            return self._synthesize(text, out_path, voice)

    def cache_request(self, text: str, voice: str) -> dict:
        return {"text": text, "voice": voice, "rate": self.rate, "volume": self.volume, "pitch": self.pitch}

    def _synthesize(self, text: str, out_path: Path, voice: str) -> dict:
        request = self.cache_request(text, voice)
        metadata = out_path.with_suffix(".tts.json")
        if out_path.exists() and metadata.exists():
            try:
                cached = json.loads(metadata.read_text("utf-8"))
                digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
                if cached.get("request") == request and cached.get("sha256") == digest and out_path.stat().st_size > 2000:
                    return {"path": str(out_path), "cached": True, "voice": voice}
            except (OSError, ValueError):
                pass
        t0 = time.monotonic()
        temporary = out_path.with_name(f".{out_path.stem}-{uuid4().hex}.mp3")
        try:
            import edge_tts

            async def _run() -> None:
                comm = edge_tts.Communicate(
                    text, voice, rate=self.rate, volume=self.volume, pitch=self.pitch,
                )
                await comm.save(str(temporary))

            asyncio.run(_run())
        except Exception as e:  # 网络/服务不可用 → 明确报错，不静默
            temporary.unlink(missing_ok=True)
            return {"path": None, "error": f"{type(e).__name__}: {e}", "voice": voice}

        if not temporary.exists() or temporary.stat().st_size < 1000:
            temporary.unlink(missing_ok=True)
            return {"path": None, "error": "产物为空", "voice": voice}
        duration = probe_duration(temporary)
        if duration <= 0:
            temporary.unlink(missing_ok=True)
            return {"path": None, "error": "语音产物无法解码", "voice": voice}
        temporary.replace(out_path)
        data = {"request": request, "sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(), "duration_s": duration}
        pending = metadata.with_suffix(".part")
        pending.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        pending.replace(metadata)
        return {
            "path": str(out_path),
            "voice": voice,
            "elapsed_s": round(time.monotonic() - t0, 2),
            "duration_s": duration,
        }


def probe_duration(path: str | Path) -> float:
    """ffprobe 取时长，失败返回 0。"""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        return float(r.stdout.strip() or 0)
    except Exception:
        return 0.0
