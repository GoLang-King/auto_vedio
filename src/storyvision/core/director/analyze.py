"""导演分析：小说章节 → StoryBible（结构化，非自然语言）。

单一 LLM 调用产出全量结构化数据；失败时把校验错误喂回模型重试。
"""

from __future__ import annotations

import json
import re
import difflib
from typing import Any, Callable

from pydantic import ValidationError

from storyvision.core.director.bible import StoryBible

DIRECTOR_SYSTEM = """你是资深影视导演兼分镜师。对给定小说片段做完整结构化分析，只输出 JSON。

输出结构（严格遵守，不要多余字段）：
{
 "title": "本章标题", "logline": "一句话概括", "style": "全片视觉风格（英文，如 cinematic film still, 35mm, muted teal shadows）",
 "look":{"palette":"English, limited palette","lighting":"English, lighting rules","optics":"English, lens and composition","texture":"English, texture"},
 "characters": [{"id":"C1","name":"姓名","age":"年龄","gender":"男/女","appearance":"外貌，写具体到能画出来","costume":"服装材质颜色款式","hair":"发型","personality":"性格","voice":"声音特质（低沉/清亮/沙哑）","forbidden":["禁止变化的视觉特征"],"relations":[{"to":"C2","type":"关系"}]}],
 "scenes": [{"id":"S1","name":"场景名","time":"时间","lighting":"光线","description":"空间细节：墙体/地板/家具/光源位置/色调","palette":"主色调"}],
 "timeline": [{"order":1,"event":"事件","emotion":"情绪","scene_id":"S1"}],
 "shots": [{"shot_id":"S01","scene_id":"S1","characters":["C1"],"shot_size":"远/全/中/近/特写","camera_angle":"平视/俯拍/仰拍/过肩","camera_movement":"固定/推/拉/摇/移/跟","source_text":"原文摘录，逐字复制","visual":"画面内容中文描述","action":"首帧状态→动作→尾帧状态","emotion":"情绪基调","lighting":"本镜光线","duration":3.0,"transition":"cut/fade/dissolve","image_prompt":"英文文生图提示词","video_prompt":"英文动作概要","motion":{"initial":"start state in English","event":"one visible physical change in English","result":"end state in English","camera":"one explicit camera move or locked tripod","atmosphere":"subtle physical secondary motion in English"},"narration":"旁白（无则空串）","dialogue":[{"speaker":"C1","line":"台词"}],"audio":"环境音描述","continuity":"与前后镜连续性约束"}]
}

硬性要求：
1. 镜头数量按素材长度与目标时长决定：默认 120 字以内 5-6 个，120-450 字 6-8 个，450-1200 字 8-10 个，1200 字以上 10-12 个；若用户指定了长片目标时长（如 120–600 秒），按每镜 4–5.5 秒合理增加镜头数（单批最多 16 镜，长片分幕最高可达 60 镜），严禁把 10 镜硬拉成 12 秒/镜导致大段空白！必须覆盖全文开头、发展、转折、高潮与结局
2. 景别必须明显变化：至少出现 4 种不同景别（远景/全景/中景/近景/特写中至少 4 种）；相邻两个镜头的景别不得相同；至少包含 1 个远景或全景、1 个近景/中近景、1 个特写
3. 机位角度至少 3 种（平视/仰拍/俯拍/过肩/侧面/主观等），运镜方式至少 2 种（固定/推/拉/摇/移/跟），禁止所有镜头都是平视+固定机位
4. image_prompt 必须英文，含角色外观关键特征（发色/发型/服装）与构图、光线、胶片质感；不同镜头的构图、光影与人物姿态必须写出可执行差异，不能把同一张中景换词重复
5. motion 用英文，事件必须对应原文，角色/物体动作与运镜写在不同字段；重要动作优先固定机位。保持统一光线和材质，无冲突时用固定机位。
6. duration 必须保持在黄金区间 2.5–5.5s（特写 2.5-3.5s，对话/动作 3.5-5.5s，单镜不超过 6.0s），整组镜头至少使用 3 种不同时长，避免全部等长
7. 以 cut 为主；只有时间跨度或情绪转折才用 fade 或 crossfade。反应与细节可短，关键事件给足时间，避免平均分配；画面表现的动作不逐句复述。
8. 【关键】音画饱满规则：除极少数 1 个刻意留白的纯氛围过渡镜外，几乎每一镜都必须配有完整、自然流畅的中文 narration（旁白）或 dialogue（对白），字数与本镜时长匹配（约 3.8–4.5 字/秒，即 4 秒镜头配 15–19 字，5 秒镜头配 18–24 字）；严禁大段留白或只写 3–5 个字撑起长镜头；已有 dialogue 的镜头通常留空 narration，禁止旁白复述本镜台词
9. 每镜最多 1 句 dialogue，台词多于一句时拆成多个镜头
10. 每个镜头都从小说原文复制一段 source_text，不改标点；跨镜重复出现的道具要锁定形状、材质、颜色、尺寸和持有位置，不可凭空替换；写明场景中门窗、光源和固定陈设的方位基准；只输出 JSON，不要 markdown 围栏"""


def _target_shots(text: str) -> int:
    length = len((text or "").strip())
    if length >= 1200:
        return 12
    if length >= 450:
        return 9
    if length >= 120:
        return 7
    return 5


def _coverage_segments(text: str, count: int) -> list[dict[str, Any]]:
    """Split the story into contiguous char ranges for full-arc coverage."""
    length = len(text or "")
    if length == 0:
        return []
    count = max(1, count)
    bounds = [0]
    for index in range(1, count):
        raw = round(length * index / count)
        left, right = max(0, raw - 180), min(length, raw + 180)
        window = text[left:right]
        newlines = [left + pos for pos, ch in enumerate(window) if ch == "\n"]
        if newlines:
            snapped = min(newlines, key=lambda pos: abs(pos - raw))
            candidate = snapped + 1
        else:
            candidate = raw
        if candidate <= bounds[-1] + 30 or candidate >= length - 20:
            candidate = raw
        if candidate <= bounds[-1]:
            candidate = bounds[-1] + 1
        bounds.append(min(candidate, length))
    bounds.append(length)
    segments: list[dict[str, Any]] = []
    for index in range(len(bounds) - 1):
        start, end = bounds[index], bounds[index + 1]
        if end <= start:
            continue
        preview = re.sub(r"\s+", " ", text[start:end]).strip()[:64]
        segments.append({"index": index + 1, "start": start, "end": end, "preview": preview})
    return segments


def _coverage_brief(text: str, target: int, *, max_shots: int = 12) -> tuple[list[dict[str, Any]], str]:
    segments = _coverage_segments(text, target)
    chapters = [line.strip() for line in (text or "").splitlines()
                if re.match(r"^\s*(?:第\s*[0-9零一二三四五六七八九十百千万两〇]+[章节卷回部集篇]|《.+》)", line.strip())]
    lines = [
        f"【全文覆盖任务】原文共 {len(text)} 字；目标镜头数 {target} 个（至少 {max(4, target - 2)} 个，最多 {max_shots} 个）。",
        "请把全文按情节推进拆成连续镜头，必须覆盖开头、发展、转折和结局；下面每一段至少安排一个镜头的 source_text 落在该段范围内：",
    ]
    if chapters:
        lines.append("章节锚点：" + " / ".join(chapters[:16]))
    for seg in segments:
        lines.append(f"[段{seg['index']}] 字 {seg['start']}-{seg['end']}：{seg['preview']}")
    lines.append(
        "景别、机位角度、运镜、时长的变化要求见系统规则；不要把所有镜头都写成中景平视固定机位。"
    )
    return segments, "\n".join(lines)


def _size_bucket(value: str) -> str:
    text = (value or "").strip().lower()
    if "中近" in text or "中全" in text:
        return "近景" if "中近" in text else "中景"
    if "medium close" in text or "中近" in text:
        return "近景"
    if any(token in text for token in ("大特写", "特写", "extreme close", "close-up", "closeup", "close shot")):
        return "特写"
    if "近景" in text or "close" in text:
        return "近景"
    if any(token in text for token in ("远景", "大远景", "wide", "long shot", "establishing")):
        return "远景"
    if any(token in text for token in ("全景", "full shot", "full")):
        return "全景"
    if any(token in text for token in ("中景", "medium")):
        return "中景"
    if "特写" in text:
        return "特写"
    return text or "未知"


def _source_positions(story: str, shots: list[Any]) -> list[int]:
    positions: list[int] = []
    cursor = 0
    for shot in shots:
        source = (getattr(shot, "source_text", "") or "").strip()
        if not source:
            continue
        pos = story.find(source, cursor)
        if pos < 0:
            pos = story.find(source)
        if pos >= 0:
            positions.append(pos)
            cursor = max(cursor, pos)
    return positions


def _repair_source_text(shot: Any, text: str) -> None:
    """Snap a paraphrased/ellipsized source_text back to an exact original span.

    Small models occasionally compress two sentences with "……" even when told
    not to.  Retrying the entire 12-shot JSON for one mechanical quote mismatch
    is expensive and often loses other valid fields; instead we anchor the
    quoted chunks in the original and use the exact contiguous text between
    them.  If no reliable anchor exists the original value is kept so strict
    validation still rejects fabricated quotes.
    """
    source = (shot.source_text or "").strip()
    if not source or source in text:
        if source:
            shot.source_text = source
        return
    parts = [part.strip() for part in re.split(r"(?:……|…|\.\.\.|——|--)", source) if len(part.strip()) >= 2]
    if len(parts) >= 2:
        hits: list[tuple[int, int]] = []
        for part in parts:
            found = text.find(part)
            if found < 0:
                hits = []
                break
            hits.append((found, found + len(part)))
        if len(hits) == len(parts):
            start, end = min(p[0] for p in hits), max(p[1] for p in hits)
            if 2 <= end - start <= max(280, len(source) * 5):
                shot.source_text = text[start:end]
                return
    matcher = difflib.SequenceMatcher(None, source, text, autojunk=False)
    match = matcher.find_longest_match(0, len(source), 0, len(text))
    if match.size >= max(6, int(len(source) * 0.42)):
        left = match.b
        while left > 0 and match.b - left < 10 and text[left - 1] not in "。！？\n":
            left -= 1
        right = match.b + match.size
        while right < len(text) and right - (match.b + match.size) < 10 and text[right] not in "。！？\n":
            right += 1
        candidate = text[left:right].strip()
        if candidate and candidate in text:
            shot.source_text = candidate
            return
    shot.source_text = source


def _quality_issues(bible: StoryBible, text: str, target: int) -> list[str]:
    """Return concrete reasons the storyboard is too thin, repetitive or incomplete."""
    issues: list[str] = []
    shots = bible.shots
    length = len((text or "").strip())
    minimum = max(4, target - 2)
    if len(shots) < minimum:
        issues.append(f"镜头数 {len(shots)} 过少，需要约 {target} 个（至少 {minimum} 个）并覆盖全文")

    buckets = [_size_bucket(shot.shot_size) for shot in shots]
    need_sizes = 3 if length < 300 else 4
    if len(set(buckets)) < need_sizes:
        issues.append(
            "景别太单调：只有 " + "、".join(sorted(set(buckets))) + f"，至少需要 {need_sizes} 种不同景别"
        )
    repeats = [f"{shots[i].shot_id}→{shots[i + 1].shot_id}" for i in range(len(buckets) - 1)
               if buckets[i] and buckets[i] == buckets[i + 1]]
    if repeats:
        issues.append("相邻镜头景别重复：" + "、".join(repeats[:4]) + "；相邻镜头必须换景别")

    angles = {str(shot.camera_angle or "").strip().lower() for shot in shots if str(shot.camera_angle or "").strip()}
    if length >= 300 and len(angles) < 3:
        issues.append("机位角度太单一（" + "、".join(sorted(angles)) + "），至少需要 3 种角度")
    movements = {str(shot.camera_movement or "").strip().lower() for shot in shots
                 if str(shot.camera_movement or "").strip()}
    if len(movements) < 2 and len(shots) >= 4:
        issues.append("运镜方式太单一，至少需要 2 种运镜（固定/推/拉/摇/移/跟）")
    durations = [round(float(shot.duration or 0), 1) for shot in shots]
    if len(shots) >= 4 and (len(set(durations)) < 2 or (max(durations) - min(durations)) < 0.6):
        issues.append("镜头时长几乎全等，请按信息量安排不同时长")

    segments = _coverage_segments(text, target)
    positions = _source_positions(text, shots)
    if segments and positions:
        covered = {
            seg["index"] for seg in segments
            if any(seg["start"] <= pos < seg["end"] for pos in positions)
        }
        # First and last segments are mandatory; the middle must cover at
        # least 60% of the arc rather than every equal-sized slice (a 12-shot
        # edit naturally spends more time on key turns than on transitions).
        required = max(1, int(len(segments) * 0.60))
        missing = [seg["index"] for seg in segments if seg["index"] not in covered]
        if 1 not in covered or len(segments) not in covered:
            issues.append("没有覆盖故事的开头与结尾：每个镜头的 source_text 必须取自原文，且首镜落在开头、末镜落在结尾")
        elif len(covered) < required:
            issues.append(
                f"故事覆盖不完整：{len(segments)} 段中只覆盖 {len(covered)} 段，缺少第 "
                + "、".join(str(x) for x in missing[:8]) + " 段；请补足中段情节"
            )
    return issues


def _apply_visual_variety(bible: StoryBible) -> None:
    """Last-resort deterministic variety so a fallback plan is never a wall of medium shots."""
    shots = bible.shots
    if not shots:
        return
    size_cycle = ["全景", "近景", "中景", "特写", "远景", "中景", "近景", "全景", "特写", "中景", "近景", "远景"]
    buckets = [_size_bucket(shot.shot_size) for shot in shots]
    if len(set(buckets)) < 3:
        for index, shot in enumerate(shots):
            shot.shot_size = size_cycle[index % len(size_cycle)]
    else:
        for index in range(1, len(shots)):
            if buckets[index] and buckets[index] == buckets[index - 1]:
                alternatives = [s for s in ("近景", "中景", "全景", "特写") if s != _size_bucket(shots[index - 1].shot_size)]
                shots[index].shot_size = alternatives[index % len(alternatives)]
    angles_cycle = ["平视", "微俯", "仰拍", "侧面", "过肩"]
    if len({str(s.camera_angle) for s in shots}) < 2:
        for index, shot in enumerate(shots):
            shot.camera_angle = angles_cycle[index % len(angles_cycle)]
    if len({str(s.camera_movement) for s in shots}) < 2:
        move_cycle = ["固定", "缓推", "横移"]
        for index, shot in enumerate(shots):
            shot.camera_movement = move_cycle[index % len(move_cycle)]
    durations = [round(float(s.duration or 0), 1) for s in shots]
    if len(shots) >= 4 and (len(set(durations)) < 2 or (max(durations) - min(durations)) < 0.6):
        duration_cycle = [4.5, 3.0, 5.5, 3.5, 4.0, 5.0]
        for index, shot in enumerate(shots):
            shot.duration = duration_cycle[index % len(duration_cycle)]


class DirectorError(RuntimeError):
    pass


def analyze_chapter(
    text: str,
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    max_retries: int = 1,
    usage_out: dict | None = None,
    config_path=None,
    before_call: Callable | None = None,
    after_call: Callable | None = None,
    director_context: dict | None = None,
    strict_source: bool = False,
    token_limit: int = 12288,
    target_shots_override: int | None = None,
    max_shots: int = 12,
    micro_scene: bool = False,
    design_props: bool = False,
    compact_shots: int | None = None,
) -> StoryBible:
    """章节文本 → StoryBible。`usage_out` 回填真实 token 用量（成本核算用）。"""
    from storyvision.core.models.llm import _chat, _extract_json, llm_settings

    settings = llm_settings(config_path, model=model, base_url=base_url, api_key=api_key)

    eff_max = max(12, min(180, int(max_shots or 12)))
    target = max(4, min(eff_max, int(target_shots_override))) if target_shots_override else _target_shots(text)
    _, coverage_brief = _coverage_brief(text, target, max_shots=eff_max)
    fixed = 1 if micro_scene else compact_shots
    if fixed == 1:
        target = eff_max = 1
        coverage_brief = (
            "只拍原文中一个可在数秒内完成的微场景：恰好一镜，逐字引用原文，"
            "只保留一个可见动作；不概括全章，不要求景别或机位变化。允许无对白、无旁白。"
        )
    if fixed and fixed > 1:
        target = eff_max = fixed
        coverage_brief = (
            f"在很短的时间内完成一个连续事件，不要改编完整章；恰好 {fixed} 镜。"
            "每镜只含一个清楚可见的动作或反应，来源必须逐字引用。"
            "若有对白只保留必要短句，优先用表演和环境声。"
        )
    system = DIRECTOR_SYSTEM
    if fixed:
        system = system.split("硬性要求：", 1)[0] + (
            f"恰好 {fixed} 镜，参考用户指定的视觉媒介；每镜只写一个可见动作。"
            "首帧和动态提示词分别用英文；音频可留空。"
        )
    if fixed == 1:
        system = system.replace("恰好 1 镜", "恰好一镜")
    if design_props:
        system += ('\n在 JSON 顶层新增 props 数组: [{"id":"P1","name":"原文关键道具名",'
                   '"specification":"English silhouette, material, scale, palette and distinctive features"}]。'
                   '每个镜头新增 props 数组，仅放实际可见道具的 ID；同一道具复用 ID。'
                   '只为原文中会承载可见动作或叙事的道具制作资产。没有关键道具时用空数组；'
                   '不要把背景家具或灯具凑入清单。')
    base_messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"小说片段：\n\n{text}"},
        {"role": "user", "content": coverage_brief},
    ]
    if director_context:
        base_messages.append(
            {"role": "user", "content": "制作要求和风格参考（只参考美术与镜头，不复制演员身份和剧情）："
             + json.dumps(director_context, ensure_ascii=False)})
    last_err: Exception | None = None
    best_bible: StoryBible | None = None
    best_issue_count = 1 << 30
    retry_temperatures = (0.4, 0.55, 0.7, 0.8, 0.9)
    for attempt in range(max_retries + 1):
        messages = [dict(m) for m in base_messages]
        if attempt and fixed:
            messages.append({"role": "user", "content": f"上次校验失败：{str(last_err)[:300]}。{coverage_brief}"})
        if attempt and not fixed:
            # Re-ask from the clean context instead of feeding the broken JSON back:
            # replaying a long malformed answer makes the small model copy its own
            # mistake (duplicate shot_id / empty image_prompt) verbatim.
            messages.append({
                "role": "user",
                "content": (
                    f"上一次输出未通过校验：{str(last_err)[:500]}。"
                    f"请重新输出一份完整合法 JSON：镜头约 {target} 个（至少 {max(4, target - 2)} 个、最多 12 个），"
                    "shot_id 唯一且依次为 S01、S02…；"
                    "每个镜头的 image_prompt、video_prompt 必须非空；"
                    "source_text 必须从小说的原文逐字连续复制一小段（不改写、不加省略号）；"
                    "必须覆盖全文开头、中段与结尾；至少 4 种景别、3 种机位角度、2 种运镜，"
                    "相邻镜头景别不重复，时长至少 3 种不同值。只输出 JSON。"
                ),
            })
        try:
            max_tokens = token_limit
            if before_call:
                before_call(messages, max_tokens, settings)
            usage: dict = {}
            temperature = retry_temperatures[min(attempt, len(retry_temperatures) - 1)]
            raw = _chat(messages, **settings, temperature=temperature, usage_out=usage,
                        max_tokens=max_tokens)
            if usage_out is not None:
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    usage_out[key] = int(usage_out.get(key) or 0) + int(usage.get(key) or 0)
                usage_out["model"] = usage.get("model") or settings.get("model")
            if after_call and usage:
                after_call(usage, settings)
            data = _extract_json(raw)
            if isinstance(data, dict):
                data = _normalize_shot_ids(data)
            bible = StoryBible.model_validate(data)
            _enforce_director_rules(bible, compact_shots=fixed)
            for shot in bible.shots:
                _repair_source_text(shot, text)
            if strict_source:
                if len(bible.shots) > eff_max:
                    raise ValueError(f"最多 {eff_max} 个镜头")
                for shot in bible.shots:
                    if not shot.source_text.strip() or shot.source_text not in text:
                        raise ValueError(f"{shot.shot_id} 的 source_text 并非小说逐字引用")
                issues = [] if fixed else _quality_issues(bible, text, target)
                if issues:
                    if len(issues) < best_issue_count:
                        best_bible = bible.model_copy(deep=True)
                        best_issue_count = len(issues)
                    raise ValueError("；".join(issues))
            return bible
        except (ValidationError, ValueError, KeyError, json.JSONDecodeError) as e:
            last_err = e
    if best_bible is not None:
        # The model produced a structurally valid storyboard but kept ignoring a
        # variety/coverage preference.  Returning a repaired plan is better than
        # failing the whole project; the prompt-level requirements still push for
        # the full target count and arc coverage on every retry.
        _apply_visual_variety(best_bible)
        return best_bible
    raise DirectorError(f"导演分析失败：{last_err}")


def _normalize_shot_ids(data: dict) -> dict:
    """Renumber duplicate/blank shot ids sequentially, preserving order.

    A repeated ``S06`` or stray non-dict element is a mechanical slip that should
    not burn a retry; the semantic fields still go through the full validator.
    """
    shots = data.get("shots")
    if not isinstance(shots, list):
        return data
    shots = [s for s in shots if isinstance(s, dict)]
    data["shots"] = shots
    ids = [str(s.get("shot_id") or "").strip() for s in shots]
    if not ids or (len(set(ids)) == len(ids) and all(ids)):
        return data
    for index, shot in enumerate(shots, 1):
        shot["shot_id"] = f"S{index:02d}"
    return data


def compact_shot_count(seconds: float | None) -> int | None:
    return None if seconds is None or seconds > 18 else (1 if seconds <= 6 else 2 if seconds <= 12 else 3)


def _enforce_director_rules(bible: StoryBible, *, compact_shots: int | None = None) -> None:
    """结构完整性校验：不合格直接报错，不静默放行。"""
    if not bible.shots:
        raise ValueError("shots 为空")
    if compact_shots and len(bible.shots) != compact_shots:
        raise ValueError("短任务必须恰好一镜" if compact_shots == 1 else f"短任务必须恰好 {compact_shots} 镜")
    if not compact_shots and len(bible.shots) < 3:
        raise ValueError(f"镜头数 {len(bible.shots)} 过少（要求 >=3）")

    ids = [s.shot_id for s in bible.shots]
    if len(set(ids)) != len(ids):
        raise ValueError("shot_id 重复")

    sizes = {s.shot_size for s in bible.shots}
    if compact_shots != 1 and len(sizes) < 2:
        raise ValueError(f"景别缺少变化：只有 {sizes}")

    for s in bible.shots:
        if not s.image_prompt.strip():
            raise ValueError(f"{s.shot_id} 缺少 image_prompt")
        if s.duration <= 0 or s.duration > 12:
            raise ValueError(f"{s.shot_id} duration={s.duration} 不合理")

    # 场景引用必须存在
    scene_ids = {s.id for s in bible.scenes}
    if len(scene_ids) != len(bible.scenes):
        raise ValueError("场景 ID 重复")
    for s in bible.shots:
        if s.scene_id and s.scene_id not in scene_ids:
            raise ValueError(f"{s.shot_id} 引用不存在的场景 {s.scene_id}")

    # 角色引用必须存在
    char_ids = {c.id for c in bible.characters}
    if len(char_ids) != len(bible.characters):
        raise ValueError("角色 ID 重复")
    for s in bible.shots:
        for cid in s.characters:
            if cid not in char_ids:
                raise ValueError(f"{s.shot_id} 引用不存在的角色 {cid}")

    prop_ids = {p.id for p in bible.props}
    if len(prop_ids) != len(bible.props):
        raise ValueError("道具 ID 重复")
    for s in bible.shots:
        if len(set(s.props)) != len(s.props) or not set(s.props) <= prop_ids:
            raise ValueError(f"{s.shot_id} 道具依赖无效")
