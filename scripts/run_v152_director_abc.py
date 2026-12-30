"""StoryVision V15.2 — Section 7 受控三路线导演对照实验（A: 本地 Qwen, B: OpenCode DeepSeek, C: Qwen视觉理解 + DeepSeek剧情推理）。"""

from __future__ import annotations

import base64
import json
import statistics
import time
import urllib.request
from pathlib import Path

from storyvision.core.director.opencode_director import call_director_llm

OUT_DIR = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v15.2/director_abc")


DIRECTOR_SCHEMA_PROMPT = """你是一位专业喜剧短视频导演。请围绕给定创作命题输出严格合法的单个 JSON 对象（不要使用 markdown 代码块，台词内部禁止出现英文双引号 "，请用中文单引号 ‘ ’）：
{
  "title": "片名（16字内）",
  "premise_conflict": "核心冲突一句话",
  "shots": [
    {
      "shot_id": "S01",
      "duration_s": 3.2,
      "shot_type": "establishing_two_shot | over_shoulder_a | over_shoulder_b | single_closeup | reaction_pause | prop_insert | punchline_two_shot",
      "narrative_purpose": "剧情推进目的（20字内）",
      "character_motivation": "角色动机（20字内）",
      "speaker_id": "C_THANOS 或 C_RACCOON 或 NONE",
      "dialogue": "自然口语中文台词（反应镜头为空字符串）",
      "emotion_from": "起始情绪",
      "emotion_to": "愤怒/嘲讽/心虚/委屈/惊讶/不耐烦/激动/平静",
      "start_state": "起始动作（18字内）",
      "action_process": "动作过程（25字内）",
      "end_state": "动作落点（18字内）",
      "axis_180_rule": "C_THANOS_left_facing_right | C_RACCOON_right_facing_left",
      "inherited_prop_state": {"bill": "...", "tray": "..."},
      "updated_prop_state": {"bill": "...", "tray": "..."},
      "cut_reason": "切镜原因（15字内）",
      "edit_transition": "hard_cut | j_cut | l_cut | sound_bridge",
      "comedy_pause_s": 0.0,
      "sfx_cue": "音效名",
      "visual_prompt_en": "Concise 25-word photorealistic VFX 9:16 prompt with Thanos 2.15m grey t-shirt red apron left, Raccoon 0.75m vest right"
    }
  ]
}
硬性约束：输出 6 个镜头（总长 20-26 秒）；严禁所有镜头相同 duration_s；下一镜 inherited_prop_state 必须继承上一镜 updated_prop_state；至少含 1 个 j_cut/l_cut、1 个 reaction_pause 与结尾反转。"""

USER_TASK = (
    "创作命题：《合租电费飙到八百八，紫霸死不承认半夜偷用烤箱烘紫薯干》。\n"
    "固定场景：中国老小区温馨合租屋餐桌（桌上有一张880元电费单、一个藏在紫霸身后的不锈钢托盘）。\n"
    "固定角色：C_THANOS（紫霸，2.15米魁梧紫皮大叔，灰T恤配红围裙，死要面子但心虚）；"
    "C_RACCOON（小浣熊，0.75米站在餐桌小板凳上，穿蓝橙马甲，拿着手机智能插座耗电曲线拆穿紫霸）。"
)


def extract_visual_reference_with_qwen() -> tuple[str, dict]:
    """路线 C 第一阶段：用本地模型提取已下载高赞标杆片的镜头语法与喜剧视觉特征摘要。"""
    sample_meta = Path("/home/user/projects/pyproject/auto_vedio/artifacts/web/_references")
    analyses = sorted(sample_meta.glob("*/analysis.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    measured_snippet = ""
    if analyses:
        d = json.loads(analyses[0].read_text("utf-8"))
        measured_snippet = json.dumps(
            {
                "source_video": d.get("source_video"),
                "duration": d.get("duration"),
                "cuts_count": len(d.get("cuts") or []),
                "color_profile": d.get("color") or d.get("visual"),
            },
            ensure_ascii=False,
        )[:900]
    prompt = (
        "请根据以下真实下载的抖音/B站高赞灭霸小浣熊标杆片实测特征，提炼 5 条可直接约束分镜的摄影、同框比例、表情反应与剪辑切换铁律（200字以内）：\n"
        f"{measured_snippet}\n"
        "补充人工抽帧观察：1.紫霸穿日常纯色T恤哑光皮肤毛孔，绝不穿塑料黄金甲；2.两人同框保持2.15m与0.75m真实身高差并发生肢体/道具互动；"
        "3.小浣熊特写挑眉坏笑后必切紫霸2秒无语/心虚微表情反应；4.字幕简短单句不挡脸。"
    )
    txt, meta = call_director_llm(
        "你是影视视觉拆解分析师，输出精炼可执行的分镜摄影约束。",
        prompt,
        profile_override="local_qwen",
        temperature=0.3,
        max_tokens=500,
        timeout_s=45.0,
    )
    return txt.strip(), meta


def evaluate_plan(plan: dict) -> dict:
    shots = plan.get("shots") or []
    if not shots:
        return {"valid": False, "shot_count": 0}
    durations = [float(s.get("duration_s") or 0) for s in shots]
    dur_std = round(statistics.pstdev(durations), 3) if len(durations) > 1 else 0.0
    prop_continuity_hits = 0
    for prev, cur in zip(shots, shots[1:]):
        u = prev.get("updated_prop_state") or {}
        inh = cur.get("inherited_prop_state") or {}
        if u and inh and set(u.keys()) & set(inh.keys()):
            prop_continuity_hits += 1
    has_jl_cut = any(s.get("edit_transition") in ("j_cut", "l_cut", "sound_bridge") for s in shots)
    has_reaction = any(s.get("shot_type") == "reaction_pause" or float(s.get("comedy_pause_s") or 0) >= 0.2 for s in shots)
    axis_consistent = all("left" in str(s.get("axis_180_rule", "")).lower() and "right" in str(s.get("axis_180_rule", "")).lower() for s in shots)
    return {
        "valid": len(shots) >= 5,
        "shot_count": len(shots),
        "total_duration_s": round(sum(durations), 2),
        "duration_std_s": dur_std,
        "non_uniform_rhythm": dur_std >= 0.35,
        "prop_state_links": f"{prop_continuity_hits}/{max(0, len(shots)-1)}",
        "has_j_or_l_cut": has_jl_cut,
        "has_reaction_pause": has_reaction,
        "axis_180_locked": axis_consistent,
    }


def parse_json_obj(raw: str) -> dict:
    s, e = raw.find("{"), raw.rfind("}")
    if s == -1 or e <= s:
        return {}
    return json.loads(raw[s : e + 1])


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    results = {}

    # A: Local Qwen
    print("[A] Testing Local Qwen (qwen4-35b-a3b)...", flush=True)
    try:
        raw_a, meta_a = call_director_llm(DIRECTOR_SCHEMA_PROMPT, USER_TASK, profile_override="local_qwen", temperature=0.45, max_tokens=4096, timeout_s=120.0, json_mode=True)
        (OUT_DIR / "raw_a.txt").write_text(raw_a, "utf-8")
        plan_a = parse_json_obj(raw_a)
        results["A_local_qwen"] = {"meta": meta_a, "metrics": evaluate_plan(plan_a), "plan": plan_a}
    except Exception as exc:
        results["A_local_qwen"] = {"error": str(exc)}

    # B: OpenCode DeepSeek
    print("[B] Testing OpenCode DeepSeek (deepseek-v4.1-flash)...", flush=True)
    try:
        raw_b, meta_b = call_director_llm(DIRECTOR_SCHEMA_PROMPT, USER_TASK, profile_override="opencode_deepseek_v41_flash", temperature=0.55, max_tokens=4096, timeout_s=120.0, json_mode=True)
        (OUT_DIR / "raw_b.txt").write_text(raw_b, "utf-8")
        plan_b = parse_json_obj(raw_b)
        results["B_opencode_deepseek"] = {"meta": meta_b, "metrics": evaluate_plan(plan_b), "plan": plan_b}
    except Exception as exc:
        results["B_opencode_deepseek"] = {"error": str(exc)}

    # C: Qwen Visual Understanding + DeepSeek Story/Comedy Reasoning
    print("[C] Testing Hybrid (Qwen Visual Digest -> DeepSeek Director)...", flush=True)
    try:
        vis_digest, vis_meta = extract_visual_reference_with_qwen()
        raw_c, meta_c = call_director_llm(
            DIRECTOR_SCHEMA_PROMPT,
            USER_TASK + "\n\n【标杆视觉与剪辑约束（由本地视觉分析模块提取）】：\n" + vis_digest,
            profile_override="opencode_deepseek_v41_flash",
            temperature=0.55,
            max_tokens=4096,
            timeout_s=120.0,
            json_mode=True,
        )
        (OUT_DIR / "raw_c.txt").write_text(raw_c, "utf-8")
        plan_c = parse_json_obj(raw_c)
        results["C_hybrid_qwen_vision_plus_deepseek"] = {
            "vision_stage_meta": vis_meta,
            "vision_digest": vis_digest,
            "director_stage_meta": meta_c,
            "metrics": evaluate_plan(plan_c),
            "plan": plan_c,
        }
    except Exception as exc:
        results["C_hybrid_qwen_vision_plus_deepseek"] = {"error": str(exc)}

    out_p = OUT_DIR / "director_abc_comparison.json"
    out_p.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", "utf-8")
    for k, v in results.items():
        print(k, "->", json.dumps(v.get("metrics") or {"error": v.get("error")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
