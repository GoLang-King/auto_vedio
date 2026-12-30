"""StoryVision V16 Section 06 扩展性独立验证模块（零核心入侵）。

本模块仅通过 `StudioRegistry.register_source` 与 `StudioRegistry.register_series_default`
接入 1 个真实开放视频来源适配器 (`peertube_open_video` · SepiaSearch 公开 REST API)
和 1 条新系列模板 (`office_roast_2d_series` · 打工人反内卷二维反转剧)。

核心导演、DAG 调度器、主页面 (`EpisodeStudio.tsx` / `MediaFinder.tsx`) 与既有双系列
零修改、零新增专属条件分支。
"""

from __future__ import annotations

import urllib.parse
from pathlib import Path
from typing import Any

from storyvision.v16.domain import CharacterRigSpec, SeriesTemplate, VoiceCandidateSpec
from storyvision.v16.registry import SourceAdapterSpec, StudioRegistry
from storyvision.v16.sourcing_extraction import _http_get_json


def _search_peertube_sepiasearch(query: Any, kind: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_q = (
        str(query.get("raw_query") or (query.get("expanded_en") or [""])[0] or "")
        if isinstance(query, dict)
        else str(query or "")
    )
    q = urllib.parse.quote(raw_q.strip() or "short film")
    url = f"https://sepiasearch.org/api/v1/search/videos?search={q}&count={min(max(limit, 4), 20)}&nsfw=false&sort=-match"
    try:
        payload = _http_get_json(url, timeout=14.0, use_proxy=True)
    except Exception as exc:  # noqa: BLE001
        return [], {
            "provider_id": "peertube_open_video",
            "status": "error",
            "returned": 0,
            "reason": f"SepiaSearch 请求失败: {str(exc)[:180]}",
        }
    rows = payload.get("data") if isinstance(payload, dict) else []
    hits: list[dict[str, Any]] = []
    for idx, row in enumerate(rows or []):
        if not isinstance(row, dict):
            continue
        video_url = str(row.get("url") or row.get("embedUrl") or "").strip()
        if not video_url:
            continue
        thumb = str(row.get("thumbnailUrl") or row.get("previewPath") or "").strip()
        if thumb.startswith("/"):
            host = str((row.get("account") or {}).get("host") or "").strip()
            if host:
                thumb = f"https://{host}{thumb}"
        dur = int(row.get("duration") or 0)
        lic = str((row.get("licence") or {}).get("label") or "PeerTube Open License")
        hits.append({
            "id": f"pt_{row.get('uuid') or row.get('id') or idx}",
            "title": str(row.get("name") or "PeerTube 视频").strip(),
            "provider": "peertube_open_video",
            "source": "peertube_open_video",
            "source_label": "PeerTube 开放视频",
            "license": lic,
            "page_url": video_url,
            "reference_url": video_url,
            "url": video_url,
            "stream_url": "",
            "thumbnail": thumb,
            "cover": thumb,
            "kind": "video",
            "duration": f"{dur // 60}:{dur % 60:02d}" if dur > 0 else "",
            "creator": str((row.get("channel") or {}).get("displayName") or (row.get("account") or {}).get("displayName") or "PeerTube Creator"),
            "play": int(row.get("views") or 0),
            "digg_count": int(row.get("likes") or 0),
            "capabilities": {"preview": True, "direct_download": True, "extract": True},
        })
    return hits[:limit], {
        "provider_id": "peertube_open_video",
        "status": "ok" if hits else "empty",
        "returned": len(hits[:limit]),
        "reason": "" if hits else "PeerTube 未返回匹配公开视频",
    }


def _build_office_roast_series_template() -> SeriesTemplate:
    return SeriesTemplate(
        series_id="office_roast_2d_series",
        version=1,
        title_zh="打工人反内卷·二维反转短剧（扩展模板验证）",
        route_kind="xiaren_2d",
        render_backend="xiaren_2d_v16",
        description_zh="通过 StudioRegistry 插件目录零入侵注册的第三条喜剧系列模板，复用二维分层木偶与统一音画时钟。",
        default_scene_key="office",
        scene_presets={
            "office": {"label_zh": "深夜加班开放办公区", "lighting": "冷白荧光灯+电脑屏幕反光"},
            "convenience_store_rain": {"label_zh": "楼下 24H 便利店续命咖啡角", "lighting": "室内冷白+窗外雨夜霓虹"},
        },
        characters=[
            CharacterRigSpec(
                character_id="XIAREN",
                name="小博",
                species_or_type="2d_puppet",
                head_body_ratio="1:2.4",
                default_costume="office_shirt_tie",
                available_costumes=["office_shirt_tie", "blue_hoodie", "raincoat_yellow"],
                physical_height_m=1.74,
                locked_voice_id="xiaobo_qwen_dylan",
                voice_candidates=[
                    VoiceCandidateSpec(
                        candidate_id="xiaobo_qwen_dylan",
                        label_zh="吐槽打工人 Dylan (Qwen3-TTS 0.6B · Apache-2.0)",
                        engine="qwen3_tts_06b",
                        speaker_key="Dylan",
                        license_spdx="Apache-2.0",
                        publish_scope="commercial_publishable",
                        pitch_register="mid_bright",
                        cadence_note="语速轻快，讽刺停顿明显",
                    ),
                    VoiceCandidateSpec(
                        candidate_id="xiaobo_qwen_ryan",
                        label_zh="冷静打工人 Ryan (Qwen3-TTS 0.6B · Apache-2.0)",
                        engine="qwen3_tts_06b",
                        speaker_key="Ryan",
                        license_spdx="Apache-2.0",
                        publish_scope="commercial_publishable",
                        pitch_register="mid",
                        cadence_note="平直冷幽默",
                    ),
                ],
            ),
            CharacterRigSpec(
                character_id="BOSS",
                name="王总",
                species_or_type="2d_puppet",
                head_body_ratio="1:2.4",
                default_costume="boss_dark_suit",
                available_costumes=["boss_dark_suit", "yellow_jacket"],
                physical_height_m=1.78,
                locked_voice_id="wangzong_qwen_uncle_fu",
                voice_candidates=[
                    VoiceCandidateSpec(
                        candidate_id="wangzong_qwen_uncle_fu",
                        label_zh="画饼老板 Uncle_Fu (Qwen3-TTS 0.6B · Apache-2.0)",
                        engine="qwen3_tts_06b",
                        speaker_key="Uncle_Fu",
                        license_spdx="Apache-2.0",
                        publish_scope="commercial_publishable",
                        pitch_register="low_resonant",
                        cadence_note="腔调拿捏、画饼前拉长音",
                    ),
                ],
            ),
        ],
        spatial_map={"axis_180": "XIAREN_left_at_desk | BOSS_right_holding_mug"},
        prop_catalog={"paper_pickup_slip": {"kind": "paper_pickup_slip", "title": "加班调休单"}},
        camera_grammar={"required_shot_types": ["establishing_two_shot", "single_closeup", "reaction_pause", "punchline_two_shot"]},
        subtitle_rules={"style_mode": "yellow_outline", "text_color": "#FFE05C", "outline_color": "#0F172A", "safe_bottom_pct": 0.14, "max_chars_per_line": 16},
    )


def register_v16_extension(registry: StudioRegistry, root_dir: Path) -> None:
    _ = root_dir
    registry.register_source(
        SourceAdapterSpec(
            provider_id="peertube_open_video",
            label_zh="PeerTube 开放视频 (扩展源)",
            kinds=["video", "reference"],
            supports_keyword_search=True,
            supports_url_import=True,
            supports_direct_download=True,
            supports_asset_extraction=True,
            license_note="CC / 创作者公开许可（经 SepiaSearch 公开 API 检索）",
            search_fn=_search_peertube_sepiasearch,
        )
    )
    registry.register_series_default(_build_office_roast_series_template())
