"""Import the portable storyboard JSON produced by Toonflow, without its database."""
from __future__ import annotations

from storyvision.core.director.analyze import _enforce_director_rules
from storyvision.core.director.bible import Character, Scene, Shot, StoryBible

_SIZES = {"wide": "全景", "medium": "中景", "close-up": "近景", "closeup": "近景",
          "extreme close-up": "特写", "long": "远景"}


def import_storyboard(data: dict, source: str, *, title: str = "") -> StoryBible:
    result = StoryBible(
        title=title or data.get("title", ""),
        style=data.get("style", ""),
        characters=[Character(id=row["id"], name=row["name"],
                              appearance=row.get("description", ""))
                    for row in data.get("characters", [])],
        scenes=[Scene(id=row["id"], name=row["name"],
                      description=row.get("description", ""))
                for row in data.get("scenes", [])],
    )
    for row in data["shots"]:
        excerpt = row.get("source_text", "").strip()
        if not excerpt or excerpt not in source:
            raise ValueError(f"Toonflow 镜头 {row.get('id')} 原文引用无法定位，请对照小说修订 JSON")
        size = row.get("shot_size", "medium")
        result.shots.append(Shot(
            shot_id=row["id"], scene_id=row.get("scene_id", ""),
            characters=row.get("character_ids", []),
            shot_size=_SIZES.get(size.lower(), size),
            source_text=excerpt,
            image_prompt=row["image_prompt"], video_prompt=row.get("motion_prompt", ""),
            visual=row.get("image_prompt", ""), action=row.get("motion_prompt", ""),
            duration=row.get("duration_s", 3),
            narration=row.get("narration", ""),
        ))
    _enforce_director_rules(result)
    return result
