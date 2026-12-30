"""StoryVision V15.2 — 真正有逻辑的跨镜状态导演系统与系列化 IP 生产引擎（Sections 8 & 12）。

核心能力：
1. 每个镜头强制具备：叙事目的、人物动机、开始状态、动作过程、结束状态、情绪变化、
   摄影机机位与 180 度轴线方位、跨镜道具状态继承、前后镜头衔接关系、剪辑切换原因（正反打/反应镜头/视线匹配/动作匹配/J-cut/L-cut/喜剧停顿/声音桥）。
2. 严禁所有镜头机械使用相同长度：强制校验镜头时长标准差与节奏起伏，并根据真实配音时长动态调整镜头长度，100% 杜绝前后台词与字幕重叠。
3. 系列化 IP 资产库（SeriesBible）：为「虾仁二维剧情喜剧」与「灭霸小浣熊写实 CGI 短剧」提供固定角色设定、固定神经网络声线种子、可复用场景、选题库、分集编号与授权记录。
"""

from __future__ import annotations

import json
import math
import statistics
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from storyvision.core.director.opencode_director import call_director_llm


@dataclass
class LogicalShotSpec:
    shot_id: str
    duration_s: float
    shot_type: str  # establishing_two_shot | over_shoulder_a | over_shoulder_b | single_closeup | reaction_pause | prop_insert | punchline_two_shot
    narrative_purpose: str
    character_motivation: str
    visible_characters: list[str]
    speaker_id: str
    speaker_name: str
    dialogue: str
    emotion_from: str
    emotion_to: str
    start_state: str
    action_process: str
    end_state: str
    camera_position: str
    axis_180_rule: str  # e.g. "A_left_facing_right | B_right_facing_left"
    eyeline_target: str
    inherited_prop_state: dict[str, str]
    updated_prop_state: dict[str, str]
    prev_shot_link: str
    cut_reason: str
    edit_transition: str = "hard_cut"  # hard_cut | j_cut | l_cut | sound_bridge
    audio_lead_lag_s: float = 0.0      # J-cut < 0 (声音先入), L-cut > 0 (画面先切/声音延后)
    comedy_pause_s: float = 0.0
    sfx_cue: str = ""
    sfx_trigger_action: str = ""
    visual_prompt_en: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SeriesBible:
    series_id: str
    title_zh: str
    route: str  # xiaren_2d | thanos_raccoon_cgi
    episode_counter: int
    aspect: str
    characters: list[dict[str, Any]]
    reusable_scenes: list[dict[str, Any]]
    topic_pool: list[dict[str, Any]]
    comedy_templates: list[str]
    cover_style: dict[str, Any]
    subtitle_style: dict[str, Any]
    rights_record: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


SERIES_REGISTRY: dict[str, SeriesBible] = {
    "xiaren_2d_series": SeriesBible(
        series_id="xiaren_2d_series",
        title_zh="虾仁打工历险记（二维沙雕剧情系列）",
        route="xiaren_2d",
        episode_counter=1,
        aspect="9:16",
        characters=[
            {
                "id": "XIAREN",
                "name": "虾仁",
                "archetype": "嘴硬心虚的摸鱼打工人，擅长阴阳怪气但一遇账单就破防",
                "visual_rig": "panda_meme_head_straw_visor_blue_hoodie",
                "axis_slot": "left_facing_right",
                "chattts_speaker_seed": 2026,
                "fallback_edge_voice": "zh-CN-YunxiNeural",
            },
            {
                "id": "AQIANG",
                "name": "阿强",
                "archetype": "看热闹不嫌事大的损友同事，专职拆台补刀",
                "visual_rig": "mushroom_meme_head_glasses_yellow_jacket",
                "axis_slot": "right_facing_left",
                "chattts_speaker_seed": 4096,
                "fallback_edge_voice": "zh-CN-YunyangNeural",
            },
            {
                "id": "BOSS",
                "name": "王总",
                "archetype": "画饼大师老板，表面格局宏大实则抠门心虚",
                "visual_rig": "boss_slick_hair_suit_red_tie",
                "axis_slot": "right_facing_left",
                "chattts_speaker_seed": 8848,
                "fallback_edge_voice": "zh-CN-YunjianNeural",
            },
        ],
        reusable_scenes=[
            {"scene_id": "SC_OFFICE_NIGHT", "name": "深夜格子间办公室", "props": ["加班协议", "枸杞保温杯", "闪烁电脑屏", "外卖袋"]},
            {"scene_id": "SC_BBQ_STALL", "name": "老王大排档烧烤桌", "props": ["百串铁签筒", "扫码立牌", "冰镇扎啤杯", "花生毛豆盘"]},
        ],
        topic_pool=[
            {"ep": "EP01", "title": "假装请客买单，结果老板连夜把收款码焊在桌上", "conflict": "死要面子抢买单 vs 损友狂点硬菜 + 余额仅剩三块五"},
            {"ep": "EP02", "title": "老板说今晚不加班的人有奖励，我第一个冲出大门", "conflict": "反套路职场画饼 vs 打工人极限预判反被套路"},
            {"ep": "EP03", "title": "帮室友代签快递，拆开居然是锦旗写着摸鱼之王", "conflict": "社死误会层层升级 vs 当事人现场抓包"},
        ],
        comedy_templates=[
            "3秒狂妄立Flag → 损友顺杆加码 → 道具特写打脸 → 0.4s死寂反应镜头 → 荒诞妥协反转",
        ],
        cover_style={"badge_bg": "#FFD43B", "title_color": "#FFFFFF", "stroke": "#111111", "layout": "top_hook_banner_with_meme_closeup"},
        subtitle_style={"position": "bottom_safe_14pct", "text_color": "#FFE066", "outline_color": "#000000", "max_chars_per_line": 14, "overlap_policy": "strict_non_overlapping"},
        rights_record={"ip_license": "user_authorized_original_2d_parody", "voice_policy": "synthetic_chattts_seed_no_human_cloning"},
    ),
    "thanos_raccoon_cgi_series": SeriesBible(
        series_id="thanos_raccoon_cgi_series",
        title_zh="紫霸与小浣熊的出租屋日常（写实CGI反差短剧系列）",
        route="thanos_raccoon_cgi",
        episode_counter=1,
        aspect="9:16",
        characters=[
            {
                "id": "C_THANOS",
                "name": "紫霸",
                "archetype": "退休宇宙霸主，现居中国老小区合租屋，威严腔调干最抠门的家务事",
                "visual_anchor": "Photorealistic live-action VFX 2.15m bulky bald purple-skinned titan uncle with matte skin pores and vertical chin grooves, wearing a faded dark-grey cotton crew-neck T-shirt and red kitchen apron (NO shiny gold armor)",
                "height_m": 2.15,
                "axis_slot": "left_facing_right",
                "chattts_speaker_seed": 7777,
                "fallback_edge_voice": "zh-CN-YunjianNeural",
            },
            {
                "id": "C_RACCOON",
                "name": "小浣熊",
                "archetype": "精明毒舌的合租室友，站在餐桌或板凳上专门拿账单和手机拆穿紫霸",
                "visual_anchor": "Photorealistic live-action VFX 0.75m anthropomorphic raccoon with dense realistic grey-brown fur strands, wet black nose, expressive amber eyes, wearing a casual blue-and-orange zip vest",
                "height_m": 0.75,
                "axis_slot": "right_facing_left",
                "chattts_speaker_seed": 3333,
                "fallback_edge_voice": "zh-CN-YunxiNeural",
            },
        ],
        reusable_scenes=[
            {
                "scene_id": "SC_RENTAL_DINING",
                "name": "老小区合租屋餐桌厨房",
                "spatial_layout": "Warm lived-in Chinese apartment dining room, wooden table in center, refrigerator with magnets on left background, sunlit window on right, warm tungsten + daylight mix, realistic clutter",
                "props": ["电费催缴单", "烤紫薯干托盘", "智能手机账单屏", "不锈钢保温盆"],
            },
            {
                "scene_id": "SC_NIGHT_BBQ",
                "name": "楼下夜市大排档炭火摊",
                "spatial_layout": "Authentic Chinese street night market BBQ stall, stainless charcoal grill smoking in foreground, red plastic stools, warm string bulbs, real asphalt street texture",
                "props": ["炭火烤串", "收款二维码牌", "红色塑料凳"],
            },
        ],
        topic_pool=[
            {"ep": "EP01", "title": "合租电费飙到八百块，紫霸死不承认半夜偷烤紫薯干", "conflict": "宇宙霸主狡辩用响指发电 vs 小浣熊掏出智能插座监控曲线现场处刑"},
            {"ep": "EP02", "title": "紫霸偷偷报名小区广场舞领舞，被小浣熊拍下发业主群", "conflict": "威严人设崩塌 vs 物业大妈上门送锦旗"},
        ],
        comedy_templates=[
            "同框高反差钩子(3.2s) → 小浣熊亮证据拆台(2.8s, J-cut) → 紫霸心虚瞳孔微动反应(2.2s, 喜剧停顿) → 狡辩升级翻车(3.8s) → 同框反转社死收尾(4.2s)",
        ],
        cover_style={"badge_bg": "#E03131", "title_color": "#FFFFFF", "layout": "cinematic_two_shot_with_red_pill_hook"},
        subtitle_style={"position": "bottom_safe_15pct_pill", "pill_bg": "#D92B2B", "text_color": "#FFFFFF", "max_chars_per_line": 15, "overlap_policy": "strict_non_overlapping"},
        rights_record={"ip_license": "user_confirmed_authorized_parody_production", "voice_policy": "synthetic_chattts_seed_no_human_cloning"},
    ),
}


def validate_and_enforce_continuity(shots: list[LogicalShotSpec]) -> dict[str, Any]:
    """执行硬性跨镜连续性、180 度轴线、道具状态继承与非等长节奏校验（失败项自动修复或标记）。"""
    if not shots:
        raise ValueError("分镜列表不能为空")
    warnings: list[str] = []
    # 1. 禁止所有镜头机械使用相同长度
    durations = [float(s.duration_s) for s in shots]
    if len(durations) >= 3 and statistics.pstdev(durations) < 0.30:
        warnings.append("检测到镜头时长过于均等，已按角色反应/高潮节奏自动施加呼吸感微调")
        pattern = [-0.6, +0.4, -0.9, +0.7, -0.4, +0.8]
        for idx, sh in enumerate(shots):
            if sh.shot_type == "reaction_pause":
                sh.duration_s = round(max(1.6, min(2.4, sh.duration_s - 0.8)), 2)
            else:
                sh.duration_s = round(max(1.8, sh.duration_s + pattern[idx % len(pattern)]), 2)
        durations = [float(s.duration_s) for s in shots]

    # 2. 跨镜道具状态与结束→开始状态自动继承补齐
    running_props: dict[str, str] = {}
    prev_end = ""
    for idx, sh in enumerate(shots):
        if idx > 0:
            merged_inh = {**running_props, **(sh.inherited_prop_state or {})}
            sh.inherited_prop_state = merged_inh
            if not sh.prev_shot_link.strip():
                sh.prev_shot_link = f"承接上一镜结束状态：{prev_end}"
        running_props.update(sh.updated_prop_state or sh.inherited_prop_state or {})
        sh.updated_prop_state = dict(running_props)
        prev_end = sh.end_state or sh.action_process

    # 3. 180 度轴线锁定检查
    axis_violations = 0
    for sh in shots:
        rule = sh.axis_180_rule.lower()
        if "right_facing_right" in rule or "left_facing_left" in rule:
            axis_violations += 1
            sh.axis_180_rule = "A_left_facing_right | B_right_facing_left"
            warnings.append(f"{sh.shot_id}: 修正 180 度越轴描述")

    return {
        "passed": True,
        "shot_count": len(shots),
        "total_duration_s": round(sum(durations), 2),
        "duration_std_s": round(statistics.pstdev(durations), 3) if len(durations) > 1 else 0.0,
        "axis_violations_auto_fixed": axis_violations,
        "final_prop_ledger": running_props,
        "warnings": warnings,
    }


def align_shots_to_actual_dialogue_durations(
    shots: list[LogicalShotSpec],
    measured_audio_durations: dict[str, float],
    *,
    safety_tail_s: float = 0.28,
) -> list[dict[str, Any]]:
    """根据每句真实合成语音的实际秒数反向弹性伸缩镜头时长，100% 杜绝双语音重叠与双字幕叠印。"""
    timeline_rows: list[dict[str, Any]] = []
    cursor_s = 0.0
    for idx, sh in enumerate(shots):
        aud_dur = float(measured_audio_durations.get(sh.shot_id) or 0.0)
        pause = max(0.0, float(sh.comedy_pause_s))
        if aud_dur > 0:
            needed = round(aud_dur + pause + safety_tail_s, 2)
            sh.duration_s = round(max(float(sh.duration_s), needed), 2)
        else:
            sh.duration_s = round(max(1.6, float(sh.duration_s)), 2)

        vid_start = round(cursor_s, 3)
        vid_end = round(cursor_s + sh.duration_s, 3)
        # J-cut: 音频比画面提前 0.22s 进入（但不早于上一句语音结束点！）
        prev_audio_end = timeline_rows[-1]["audio_end_s"] if timeline_rows else 0.0
        lead = -0.22 if (sh.edit_transition == "j_cut" and idx > 0) else 0.0
        aud_start = round(max(prev_audio_end + 0.08, vid_start + 0.08 + lead), 3)
        aud_end = round(aud_start + aud_dur, 3) if aud_dur > 0 else aud_start
        # 确保画面结尾完全容纳本句语音与字幕（或 L-cut 最多延入下一无台词反应镜 0.25s）
        sub_end = round(min(vid_end - 0.04, max(aud_start + 0.5, aud_end + 0.12)), 3) if aud_dur > 0 else vid_start
        if sub_end <= aud_start and aud_dur > 0:
            vid_end = round(aud_end + safety_tail_s, 3)
            sh.duration_s = round(vid_end - vid_start, 2)
            sub_end = round(aud_end + 0.10, 3)

        timeline_rows.append({
            "shot_id": sh.shot_id,
            "video_start_s": vid_start,
            "video_end_s": vid_end,
            "duration_s": sh.duration_s,
            "audio_start_s": aud_start,
            "audio_end_s": aud_end,
            "subtitle_start_s": aud_start,
            "subtitle_end_s": sub_end,
            "edit_transition": sh.edit_transition,
            "speaker_id": sh.speaker_id,
            "speaker_name": sh.speaker_name,
            "dialogue": sh.dialogue,
        })
        cursor_s = vid_end
    return timeline_rows


def _sanitize_and_parse_json(raw: str) -> dict[str, Any]:
    import re

    s, e = raw.find("{"), raw.rfind("}")
    if s == -1 or e <= s:
        raise ValueError("LLM 未返回 JSON 对象")
    text = raw[s : e + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # 修复中文对话中偶发未转义换行或尾随逗号
        cleaned = re.sub(r",\s*([}\]])", r"\1", text)
        return json.loads(cleaned)


def plan_v152_for_workbench(
    *,
    story: str,
    title: str,
    brief: str,
    route_kind: str,  # "xiaren_2d" | "cgi_comedy"
    target_duration_s: float = 28.0,
    aspect: str = "9:16",
    reference_notes: str = "",
) -> dict[str, Any]:
    """正式工作台调用的 V15.2 状态导演：Route C (Qwen视觉摘要 + DeepSeek喜剧推理) + 连续性硬校验。"""
    is_2d = route_kind == "xiaren_2d"
    series = SERIES_REGISTRY["xiaren_2d_series" if is_2d else "thanos_raccoon_cgi_series"]
    n_shots = max(6, min(8, round(max(24.0, float(target_duration_s)) / 4.2)))

    # Stage 1 (Route C): 若有已采用的参考片视觉特征，先由本地 Qwen 提炼镜头与节奏约束
    vis_digest = ""
    vis_usage: dict[str, Any] = {}
    if reference_notes.strip():
        try:
            vis_digest, vis_usage = call_director_llm(
                "你是影视反向分镜分析师，用150字提炼输入参考特征的可执行景别切换、同框比例与节奏约束。",
                reference_notes[:1800],
                profile_override="local_qwen",
                temperature=0.3,
                max_tokens=400,
                timeout_s=35.0,
            )
        except Exception:
            vis_digest = reference_notes[:400]

    role_ids = "XIAREN 或 AQIANG 或 NONE" if is_2d else "C_THANOS 或 C_RACCOON 或 NONE"
    style_guide = (
        "二维沙雕剧情动画（熊猫头虾仁居左、蘑菇头阿强居右，包含具象桌面道具与夸张表情反差）"
        if is_2d
        else "写实电影级 CGI 反差喜剧（2.15m哑光紫皮灰T恤红围裙紫霸居左、0.75m写实毛发蓝橙马甲小浣熊居右，严禁塑料黄金甲）"
    )
    sys_prompt = f"""你是 StoryVision V15.2 首席影视喜剧导演。请为【{style_guide}】输出严格合法的单个 JSON 对象（台词内禁止使用英文双引号 "）：
{{
  "title": "网感短剧标题（16字内）",
  "logline": "核心冲突与反转一句话梗概",
  "scene_key": "{'bbq_night 或 office' if is_2d else 'apartment_dining'}",
  "shots": [
    {{
      "shot_id": "S01",
      "duration_s": 3.8,
      "shot_type": "establishing_two_shot | over_shoulder_a | over_shoulder_b | single_closeup | reaction_pause | prop_insert | punchline_two_shot",
      "narrative_purpose": "本镜叙事目的",
      "character_motivation": "人物动机",
      "speaker_id": "{role_ids}",
      "dialogue": "精炼好笑的中文口语台词（8-20字，reaction_pause或prop_insert可为空字符串）",
      "emotion_from": "起始情绪",
      "emotion_to": "angry | sarcastic | guilty | aggrieved | surprised | impatient | excited | calm",
      "start_state": "起始姿态与道具位置",
      "action_process": "具体肢体动作过程",
      "end_state": "动作落点（供下一镜继承）",
      "axis_180_rule": "A_left_facing_right | B_right_facing_left",
      "inherited_prop_state": {{"main_prop": "..."}},
      "updated_prop_state": {{"main_prop": "..."}},
      "cut_reason": "切镜原因",
      "edit_transition": "hard_cut | j_cut | l_cut | sound_bridge",
      "comedy_pause_s": 0.0,
      "sfx_cue": "comedy_pop | comedy_boing | comedy_whoosh | comedy_boom | comedy_scratch | comedy_rimshot | sizzle_bbq",
      "visual_prompt_en": "30-word English visual prompt matching exact physical scale, 180-degree axis, lighting, props and action"
    }}
  ]
}}
强制要求：
1. 输出 {n_shots} 个镜头，总时长约 {max(25, int(target_duration_s))} 秒，前3秒强反差钩子，结尾强反转；
2. 镜头时长必须有节奏起伏（如反应镜头 2.0-2.4s，对白镜头 3.6-4.8s），严禁全部等长；
3. 至少包含 1 个 reaction_pause（喜剧停顿）、1 个 prop_insert 或 single_closeup、1 个 j_cut 或 l_cut；
4. 每句台词控制在 20 字以内，确保在对应镜头秒数内自然说完不重叠。"""

    user_msg = f"片名建议：{title or series.title_zh}\n故事/创意：{story}\n导演补充要求：{brief}"
    if vis_digest:
        user_msg += f"\n参考片视觉与节奏约束：{vis_digest}"

    raw_json, llm_meta = call_director_llm(
        sys_prompt,
        user_msg,
        temperature=0.55,
        max_tokens=4096,
        timeout_s=90.0,
        json_mode=True,
    )
    parsed = _sanitize_and_parse_json(raw_json)
    raw_shots = parsed.get("shots") or []
    if len(raw_shots) < 4:
        raise RuntimeError("导演模型返回镜头数不足 4 镜")

    char_names = {c["id"]: c["name"] for c in series.characters}
    default_pair = ["XIAREN", "AQIANG"] if is_2d else ["C_THANOS", "C_RACCOON"]
    logical_shots: list[LogicalShotSpec] = []
    for idx, rs in enumerate(raw_shots, 1):
        sid = f"S{idx:02d}"
        spk = str(rs.get("speaker_id") or "NONE").strip()
        if spk not in char_names and spk != "NONE":
            spk = default_pair[0] if idx % 2 == 1 else default_pair[1]
        dlg = str(rs.get("dialogue") or "").strip().replace('"', "‘")
        # 根据中文字符数确保镜头时长充足（ChatTTS 含气口约 3.6 字/秒 + 1.1s 安全余量），100% 避免声音工程超时报错
        min_dur_for_dlg = round(len(dlg) / 3.6 + 1.25, 2) if dlg and spk != "NONE" else 2.1
        dur = round(max(min_dur_for_dlg, float(rs.get("duration_s") or 3.5)), 2)
        logical_shots.append(
            LogicalShotSpec(
                shot_id=sid,
                duration_s=dur,
                shot_type=str(rs.get("shot_type") or "establishing_two_shot"),
                narrative_purpose=str(rs.get("narrative_purpose") or "推进喜剧冲突"),
                character_motivation=str(rs.get("character_motivation") or "维持面子或拆穿对方"),
                visible_characters=default_pair if "two_shot" in str(rs.get("shot_type", "")) else ([spk] if spk != "NONE" else [default_pair[0]]),
                speaker_id=spk,
                speaker_name=char_names.get(spk, ""),
                dialogue=dlg if spk != "NONE" else "",
                emotion_from=str(rs.get("emotion_from") or "calm"),
                emotion_to=str(rs.get("emotion_to") or "calm"),
                start_state=str(rs.get("start_state") or "承接上一镜姿态"),
                action_process=str(rs.get("action_process") or "角色做出表情与手势反应"),
                end_state=str(rs.get("end_state") or "动作定格落点"),
                camera_position=str(rs.get("shot_type") or "medium"),
                axis_180_rule=str(rs.get("axis_180_rule") or "A_left_facing_right | B_right_facing_left"),
                eyeline_target="screen_right" if spk == default_pair[0] else "screen_left",
                inherited_prop_state=dict(rs.get("inherited_prop_state") or {}),
                updated_prop_state=dict(rs.get("updated_prop_state") or {}),
                prev_shot_link="" if idx == 1 else f"承接 S{idx-1:02d}",
                cut_reason=str(rs.get("cut_reason") or "情绪反应切镜"),
                edit_transition=str(rs.get("edit_transition") or "hard_cut"),
                comedy_pause_s=float(rs.get("comedy_pause_s") or (0.35 if rs.get("shot_type") == "reaction_pause" else 0.0)),
                sfx_cue=str(rs.get("sfx_cue") or "comedy_pop"),
                sfx_trigger_action=str(rs.get("action_process") or "动作卡点"),
                visual_prompt_en=str(rs.get("visual_prompt_en") or ""),
            )
        )

    continuity = validate_and_enforce_continuity(logical_shots)
    scene_key = str(parsed.get("scene_key") or ("bbq_night" if is_2d else "apartment_dining"))
    scene_id = "SC_01"

    bible_chars = [
        {
            "id": c["id"],
            "name": c["name"],
            "appearance": c.get("visual_anchor") or c.get("visual_rig") or c["archetype"],
            "costume": "固定系列化服装设定",
            "description": c["archetype"],
        }
        for c in series.characters
        if c["id"] in default_pair
    ]
    bible_scenes = [
        {
            "id": scene_id,
            "name": "老王大排档烧烤桌" if (is_2d and "bbq" in scene_key) else ("深夜办公室" if is_2d else "老小区合租屋餐桌"),
            "description": series.reusable_scenes[0].get("spatial_layout") or "固定系列场景空间",
        }
    ]
    prop_keys = list(continuity.get("final_prop_ledger", {}).keys()) or ["P_BILL"]
    bible_props = [{"id": f"P_{i+1:02d}", "name": k, "description": str(continuity["final_prop_ledger"].get(k, k))} for i, k in enumerate(prop_keys[:3])]

    bible_shots = []
    for sh in logical_shots:
        anchor_prefix = (
            "2D sand-sculpture meme animation, panda-head Xiaren on left, mushroom-head Aqiang on right, cel-shaded painted background: "
            if is_2d
            else "Raw live-action 35mm cinema VFX, 2.15m matte-purple-skin uncle in faded grey T-shirt and red apron on left, 0.75m realistic-fur raccoon in blue-orange vest on right, lived-in Chinese apartment dining room, NO gold armor: "
        )
        vp = anchor_prefix + (sh.visual_prompt_en or sh.action_process)
        ip = vp + f" | Opening frame state: {sh.start_state}"
        bible_shots.append({
            "shot_id": sh.shot_id,
            "duration": sh.duration_s,
            "scene_id": scene_id,
            "characters": sh.visible_characters,
            "props": [p["id"] for p in bible_props],
            "shot_size": sh.shot_type,
            "camera_movement": f"{sh.shot_type} ({sh.edit_transition})",
            "visual": f"[{sh.shot_type}] {sh.narrative_purpose} · {sh.action_process}" + (f" ｜ 台词({sh.emotion_to})：{sh.speaker_name}「{sh.dialogue}」" if sh.dialogue else " ｜ 无台词反应停顿"),
            "action": f"{sh.start_state} → {sh.action_process} → {sh.end_state}",
            "image_prompt": ip,
            "video_prompt": vp,
            "v152_meta": {
                **sh.to_dict(),
                "route_kind": route_kind,
                "scene_key": "bbq_night" if (is_2d and "bbq" in scene_key) else ("office" if is_2d else "apartment_dining"),
            },
        })

    return {
        "v152_route": route_kind,
        "series_id": series.series_id,
        "continuity_validation": continuity,
        "director_llm_meta": llm_meta,
        "vision_stage_meta": vis_usage,
        "usage": llm_meta.get("usage", {}),
        "requested_model": f"{llm_meta.get('provider')}:{llm_meta.get('model')}",
        "bible": {
            "title": parsed.get("title") or title or series.title_zh,
            "logline": parsed.get("logline") or story[:120],
            "timeline": f"{len(bible_shots)} shots · {continuity['total_duration_s']}s",
            "style": {"medium": route_kind, "palette": "warm practical contrast"},
            "characters": bible_chars,
            "scenes": bible_scenes,
            "props": bible_props,
            "shots": bible_shots,
        },
    }

