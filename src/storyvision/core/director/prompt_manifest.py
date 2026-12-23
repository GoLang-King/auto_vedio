"""Transport provenance, not a claim of native per-frame model controls."""
from __future__ import annotations

import hashlib
import json
from fractions import Fraction
from pathlib import Path
from typing import Any


def _summarize(value: Any) -> Any:
    if isinstance(value, str) and value.startswith("data:") and "," in value:
        header, _, _ = value.partition(",")
        return {"inline_media_type": header[5:].split(";", 1)[0],
                "wire_sha256": hashlib.sha256(value.encode("utf-8")).hexdigest(),
                "wire_bytes": len(value.encode("utf-8"))}
    if isinstance(value, dict):
        return {key: _summarize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_summarize(item) for item in value]
    return value


def for_tela_http(*, shot_id: str, payload: dict[str, Any], model_version: str | None) -> dict:
    return {
        "schema_version": 1,
        "shot_id": shot_id,
        "transport": "tela_http",
        "service_version_reported": model_version,
        "control_granularity": "shot",
        "local_frame_interval": {"start": 0, "stop_exclusive": int(payload["frames"]),
                                 "fps_numerator": 24, "fps_denominator": 1},
        "request": _summarize(payload),
        "status": "prepared",
    }


def context_at_frame(manifest: dict, frame_index: int) -> dict:
    interval = manifest["local_frame_interval"]
    if not isinstance(frame_index, int) or not interval["start"] <= frame_index < interval["stop_exclusive"]:
        raise IndexError("Frame index outside this submitted shot")
    seconds = Fraction(frame_index * interval["fps_denominator"], interval["fps_numerator"])
    return {"frame_index": frame_index,
            "shot_local_time": {"numerator": seconds.numerator, "denominator": seconds.denominator},
            "shot_id": manifest["shot_id"],
            "control_granularity": manifest["control_granularity"],
            "request": manifest["request"]}


def write(path: Path, manifest: dict) -> None:
    pending = path.with_suffix(".part")
    pending.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pending.replace(path)
