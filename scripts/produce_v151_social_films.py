"""StoryVision V15.1 — 6 部 9:16 自媒体真实成片批量生产与草稿入库脚本。

先产 2 部试拍样片（1 部虾仁 2D + 1 部灭霸小浣熊 CGI），验证无误后再产其余 4 部；
每部成片同步注册到正式工作台历史项目（artifacts/web/<pid>）与 AI ToEarn 仅草稿箱。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from storyvision.v15.cgi_comedy_director import (
    generate_comedy_script_with_director,
    register_workbench_project,
    render_cgi_comedy_episode,
)
from storyvision.v15.social_drafts import create_social_draft
from storyvision.v15.xiaren_2d_animator import XiarenBeat, render_xiaren_2d_episode

OUT_ROOT = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v15.1/social_films")


XIAREN_EPISODES = [
    {
        "episode_id": "xiaren_ep01_overtime",
        "title": "老板画的大饼把我噎着了",
        "platform": "douyin",
        "hashtags": ["沙雕动画", "打工人日常", "搞笑动画", "虾仁风"],
        "caption": "周五下午五点五十九分，千万别和老板对视！",
        "seed": 15101,
        "beats": [
            XiarenBeat("B01", 0.0, 3.6, "office", "BOSS", "王老板", "小虾啊，下班前开个三分钟短会，绝不耽误你约会！", "excited", "medium", "comedy_pop"),
            XiarenBeat("B02", 3.6, 3.8, "office", "XIAREN", "虾仁", "老板，您上次说三分钟，天都黑得像我的人生了。", "sarcastic", "medium", "comedy_boing"),
            XiarenBeat("B03", 7.4, 4.0, "office", "BOSS", "王老板", "年轻人要有格局！明年公司上市，我给你配两台顶配电脑！", "excited", "zoom_punch", "comedy_whoosh"),
            XiarenBeat("B04", 11.4, 4.0, "office", "XIAREN", "虾仁", "两台电脑？一台用来加班，另一台用来看您画大饼吗？", "angry", "shake", "comedy_boom"),
            XiarenBeat("B05", 15.4, 3.8, "office", "BOSS", "王老板", "咳咳……其实今天主要是请你帮我拿一下楼下外卖。", "guilty", "medium", "comedy_scratch"),
            XiarenBeat("B06", 19.2, 4.2, "office", "XIAREN", "虾仁", "早说嘛！跑腿费三十，微信还是支付宝？", "sarcastic", "zoom_punch", "comedy_rimshot"),
        ],
    },
    {
        "episode_id": "xiaren_ep02_bbq_bill",
        "title": "抢着买单结果余额不足",
        "platform": "xiaohongshu",
        "hashtags": ["搞笑动画", "塑料兄弟情", "夜宵烧烤", "沙雕日常"],
        "caption": "吃饭抢买单的最高境界：演技要足，手机要卡！",
        "seed": 15102,
        "beats": [
            XiarenBeat("B01", 0.0, 3.6, "bbq_night", "XIAREN", "虾仁", "老板结账！今天谁跟我抢买单，我就跟谁急眼！", "excited", "zoom_punch", "comedy_pop"),
            XiarenBeat("B02", 3.6, 3.8, "bbq_night", "AQIANG", "阿强", "那我就不客气了，毕竟这顿光羊肉串就点了一百根。", "sarcastic", "medium", "comedy_boing"),
            XiarenBeat("B03", 7.4, 3.8, "bbq_night", "XIAREN", "虾仁", "什么？！一百根？！你背着我把整只羊点上桌了？", "surprised", "shake", "comedy_boom"),
            XiarenBeat("B04", 11.2, 4.0, "bbq_night", "AQIANG", "阿强", "哎呀别装了，快扫码吧，老板都盯着你看了。", "impatient", "medium", "comedy_whoosh"),
            XiarenBeat("B05", 15.2, 4.0, "bbq_night", "XIAREN", "虾仁", "完了……余额还差八十八，阿强你能先借我九十吗？", "guilty", "medium", "comedy_scratch"),
            XiarenBeat("B06", 19.2, 4.2, "bbq_night", "AQIANG", "阿强", "巧了，我手机刚才也自动关机了，咱俩留下来刷盘子吧！", "aggrieved", "zoom_punch", "comedy_rimshot"),
        ],
    },
    {
        "episode_id": "xiaren_ep03_subway_seat",
        "title": "地铁让座引发的社死连锁反应",
        "platform": "douyin",
        "hashtags": ["社死瞬间", "地铁搞笑", "沙雕动画", "打工人"],
        "caption": "好心让个座，结果全车厢都在看我表演。",
        "seed": 15103,
        "beats": [
            XiarenBeat("B01", 0.0, 3.6, "subway", "XIAREN", "虾仁", "阿强快看，对面大哥站得晃来晃去，我给他让个座吧！", "calm", "medium", "comedy_pop"),
            XiarenBeat("B02", 3.6, 3.8, "subway", "AQIANG", "阿强", "你确定他不是在跟着耳机里的重金属摇滚点头吗？", "sarcastic", "medium", "comedy_boing"),
            XiarenBeat("B03", 7.4, 3.8, "subway", "XIAREN", "虾仁", "啊？！我都已经站起来大喊您请坐了！", "surprised", "shake", "comedy_boom"),
            XiarenBeat("B04", 11.2, 4.0, "subway", "AQIANG", "阿强", "现在全车厢都在鼓掌，大哥以为你要下一站下车呢。", "excited", "medium", "comedy_whoosh"),
            XiarenBeat("B05", 15.2, 3.8, "subway", "XIAREN", "虾仁", "我还有十二站才到家啊！现在坐回去是不是太丢人了？", "aggrieved", "medium", "comedy_scratch"),
            XiarenBeat("B06", 19.0, 4.2, "subway", "AQIANG", "阿强", "别纠结了，下一站门一开，你假装潇洒下车再换下一班吧！", "sarcastic", "zoom_punch", "comedy_rimshot"),
        ],
    },
]


CGI_EPISODES = [
    {
        "episode_id": "cgi_ep01_thanos_bbq",
        "title": "灭霸夜市摆摊：无限手套夹炭火",
        "theme": "灭霸在夜市开烧烤摊，拿无限手套夹炭火，小浣熊疯狂吐槽拆台",
        "hint": "中国热闹夜市烧烤摊，炭火升烟，紫霸戴红围裙一本正经烤串，小浣熊蹲在塑料凳上疯狂挑刺",
        "scene_type": "chinese_commercial_street",
        "platform": "douyin",
        "seed": 15201,
        "fallback_shots": [
            {"shot_id": "S01", "duration_s": 4.0, "speaker_id": "C_THANOS", "speaker_name": "紫霸", "dialogue": "区区炭火，本霸主戴上无限手套徒手翻面！", "emotion": "excited", "sfx": "sizzle_bbq", "video_prompt": "Massive purple alien titan uncle in faded red apron grilling skewers over glowing charcoal at a bustling Chinese night street food stall, using golden gauntlet tongs, rising smoke, warm tungsten lights"},
            {"shot_id": "S02", "duration_s": 4.0, "speaker_id": "C_RACCOON", "speaker_name": "小浣熊", "dialogue": "大哥你手套镶的塑料钻都烤化了，顾客要退单了！", "emotion": "sarcastic", "sfx": "comedy_boing", "video_prompt": "Mischievous photorealistic talking raccoon in orange utility vest perched on a red plastic stool pointing at smoking skewers at Chinese night market BBQ stall, expressive mocking face"},
            {"shot_id": "S03", "duration_s": 4.0, "speaker_id": "C_THANOS", "speaker_name": "紫霸", "dialogue": "胡说！这叫焦香风味，全宇宙排三小时队都吃不到！", "emotion": "angry", "sfx": "comedy_boom", "video_prompt": "Massive purple alien titan uncle frowning proudly holding up slightly charred lamb skewers under bright night market lightbulbs, authentic urban street background"},
            {"shot_id": "S04", "duration_s": 4.0, "speaker_id": "C_RACCOON", "speaker_name": "小浣熊", "dialogue": "那怎么隔壁大妈卖淀粉肠都排到路口了，咱这儿零单？", "emotion": "sarcastic", "sfx": "comedy_whoosh", "video_prompt": "Photorealistic raccoon leaning across wooden street table gesturing toward busy Chinese street crowd behind them, witty raised eyebrow expression"},
            {"shot_id": "S05", "duration_s": 4.0, "speaker_id": "C_THANOS", "speaker_name": "紫霸", "dialogue": "咳咳……其实最后一串羊肉，刚才我自己试毒全吃光了。", "emotion": "guilty", "sfx": "comedy_rimshot", "video_prompt": "Massive purple alien titan uncle awkwardly hiding empty wooden skewer sticks behind his red apron at night market stall, sheepish guilty expression"},
        ],
    },
    {
        "episode_id": "cgi_ep02_thanos_parking",
        "title": "飞船违停被贴条，小浣熊疯狂拱火",
        "theme": "灭霸把宇宙飞船停在老小区消防通道被贴条，小浣熊在旁边疯狂拱火",
        "hint": "中国老旧小区门口红砖墙与电动自行车旁，紫霸拿着罚单懵圈，小浣熊幸灾乐祸",
        "scene_type": "old_residential_compound",
        "platform": "xiaohongshu",
        "seed": 15202,
        "fallback_shots": [
            {"shot_id": "S01", "duration_s": 4.0, "speaker_id": "C_THANOS", "speaker_name": "紫霸", "dialogue": "我就进去买两斤饺子，谁把我的飞船贴罚单了？！", "emotion": "surprised", "sfx": "comedy_boom", "video_prompt": "Massive purple alien titan uncle standing by weathered Chinese residential compound brick gate holding a yellow parking ticket, shocked expression, parked electric scooters around"},
            {"shot_id": "S02", "duration_s": 4.0, "speaker_id": "C_RACCOON", "speaker_name": "小浣熊", "dialogue": "保安大爷说了，管你征服几个星系，堵消防通道一律锁轮！", "emotion": "sarcastic", "sfx": "comedy_boing", "video_prompt": "Photorealistic raccoon in orange vest sitting on concrete bollard outside Chinese residential compound laughing mischievously, natural afternoon sunlight"},
            {"shot_id": "S03", "duration_s": 4.0, "speaker_id": "C_THANOS", "speaker_name": "紫霸", "dialogue": "我打个响指就能让罚单消失！信不信？", "emotion": "angry", "sfx": "comedy_whoosh", "video_prompt": "Massive purple alien titan uncle raising his big purple hand dramatically to snap fingers in front of Chinese apartment courtyard trees and brick walls"},
            {"shot_id": "S04", "duration_s": 4.0, "speaker_id": "C_RACCOON", "speaker_name": "小浣熊", "dialogue": "别响指了，大爷已经拿手机拍视频发业主群了，三百户都在看！", "emotion": "excited", "sfx": "comedy_pop", "video_prompt": "Photorealistic raccoon holding up a smartphone gesturing excitedly toward apartment windows in Chinese neighborhood street"},
            {"shot_id": "S05", "duration_s": 4.0, "speaker_id": "C_THANOS", "speaker_name": "紫霸", "dialogue": "快走快走，我扫码交二百块，千万别让物业扣我飞船！", "emotion": "guilty", "sfx": "comedy_rimshot", "video_prompt": "Massive purple alien titan uncle hurriedly pulling out a phone to scan QR code looking embarrassed by residential gate, realistic daylight"},
        ],
    },
    {
        "episode_id": "cgi_ep03_thanos_market",
        "title": "灭霸菜市场买排骨砍价两块钱",
        "theme": "灭霸去中国早市买排骨为了两块钱和摊主极限拉扯，小浣熊嫌丢人",
        "hint": "中国热闹早市蔬菜摊与生鲜摊，紫霸拎着红塑料袋认真挑菜，小浣熊捂脸崩溃",
        "scene_type": "chinese_commercial_street",
        "platform": "douyin",
        "seed": 15203,
        "fallback_shots": [
            {"shot_id": "S01", "duration_s": 4.0, "speaker_id": "C_THANOS", "speaker_name": "紫霸", "dialogue": "老板，这排骨抹个零吧，宇宙和平都靠我省着花呢！", "emotion": "calm", "sfx": "comedy_pop", "video_prompt": "Massive purple alien titan uncle carrying a red plastic grocery bag bargaining seriously at a bustling Chinese morning wet market stall with fresh vegetables and hanging price signs"},
            {"shot_id": "S02", "duration_s": 4.0, "speaker_id": "C_RACCOON", "speaker_name": "小浣熊", "dialogue": "你一个宇宙大反派，为了两块钱跟大姨唠了二十分钟，我脸都丢尽了！", "emotion": "impatient", "sfx": "comedy_boing", "video_prompt": "Photorealistic raccoon in orange vest facepalming exasperatedly beside crates of vegetables in a lively Chinese morning street market"},
            {"shot_id": "S03", "duration_s": 4.0, "speaker_id": "C_THANOS", "speaker_name": "紫霸", "dialogue": "你懂什么！省下两块钱就能多买一把香菜，这是宇宙的平衡！", "emotion": "angry", "sfx": "comedy_whoosh", "video_prompt": "Massive purple alien titan uncle holding up a fresh bunch of green cilantro triumphantly in bustling Chinese wet market morning light"},
            {"shot_id": "S04", "duration_s": 4.0, "speaker_id": "C_RACCOON", "speaker_name": "小浣熊", "dialogue": "平衡个鬼啊，你刚多花十五块买了三斤发芽土豆！", "emotion": "surprised", "sfx": "comedy_boom", "video_prompt": "Photorealistic raccoon poking into a red plastic bag full of potatoes with wide shocked eyes at Chinese market stall"},
            {"shot_id": "S05", "duration_s": 4.0, "speaker_id": "C_THANOS", "speaker_name": "紫霸", "dialogue": "嘘……大姨说那是新品种黄金薯，回去咱俩吃一周土豆丝！", "emotion": "guilty", "sfx": "comedy_rimshot", "video_prompt": "Massive purple alien titan uncle shushing sheepishly while clutching heavy plastic grocery bags walking down busy Chinese morning market alley"},
        ],
    },
]


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    summary: list[dict] = []

    xiaren_list = [] if mode == "cgi_only" else (XIAREN_EPISODES[:1] if mode == "pilot" else XIAREN_EPISODES)
    cgi_list = CGI_EPISODES[:1] if mode == "pilot" else CGI_EPISODES

    for ep in xiaren_list:
        out_dir = OUT_ROOT / ep["episode_id"]
        print(f"[2D] Rendering {ep['episode_id']} ({ep['title']})...", flush=True)
        res = render_xiaren_2d_episode(
            episode_id=ep["episode_id"],
            title=ep["title"],
            beats=ep["beats"],
            out_dir=out_dir,
            music_seed=ep["seed"],
        )
        reg = register_workbench_project(
            project_id=ep["episode_id"],
            title=ep["title"],
            workbench="novel",
            video_path=Path(res["video_path"]),
            shots_spec=[
                {"shot_id": b.beat_id, "duration_s": b.duration_s, "dialogue": f"{b.speaker_name}：{b.text}", "video_prompt": b.text}
                for b in ep["beats"]
            ],
        )
        draft = create_social_draft(
            project_id=ep["episode_id"],
            platform=ep["platform"],
            video_path=Path(res["video_path"]),
            cover_path=Path(res["cover_path"]),
            title=ep["title"],
            caption=ep["caption"],
            hashtags=ep["hashtags"],
        )
        summary.append({"episode": res, "workbench_project": reg, "draft": draft})
        print(f"[2D DONE] {res['video_path']} ({res['duration_s']}s)", flush=True)

    for ep in cgi_list:
        out_dir = OUT_ROOT / ep["episode_id"]
        print(f"[CGI] Directing & Rendering {ep['episode_id']} ({ep['title']})...", flush=True)
        try:
            script = generate_comedy_script_with_director(ep["theme"], ep["hint"])
            shots = script["shots"][:5]
            title = script.get("title") or ep["title"]
            caption = script.get("hook_caption") or ep["theme"]
            hashtags = script.get("hashtags") or ["灭霸小浣熊", "AI喜剧短片", "写实CGI", "搞笑反差"]
            director_meta = script.get("director_meta", {})
            print(f"  Director LLM OK: {director_meta.get('provider')}:{director_meta.get('model')} ({director_meta.get('elapsed_s')}s)", flush=True)
        except Exception as exc:
            print(f"  Director LLM fallback to curated script: {exc}", flush=True)
            shots = ep["fallback_shots"]
            title = ep["title"]
            caption = ep["theme"]
            hashtags = ["灭霸小浣熊", "AI喜剧短片", "写实CGI", "搞笑反差"]
            director_meta = {"fallback": True}

        res = render_cgi_comedy_episode(
            episode_id=ep["episode_id"],
            title=title,
            shots=shots,
            scene_type=ep["scene_type"],
            out_dir=out_dir,
            base_seed=ep["seed"],
        )
        res["director_meta"] = director_meta
        reg = register_workbench_project(
            project_id=ep["episode_id"],
            title=title,
            workbench="production",
            video_path=Path(res["video_path"]),
            shots_spec=res["shots"],
        )
        draft = create_social_draft(
            project_id=ep["episode_id"],
            platform=ep["platform"],
            video_path=Path(res["video_path"]),
            cover_path=Path(res["cover_path"]),
            title=title,
            caption=caption,
            hashtags=hashtags,
        )
        summary.append({"episode": res, "workbench_project": reg, "draft": draft})
        print(f"[CGI DONE] {res['video_path']} ({res['duration_s']}s)", flush=True)

    manifest_p = OUT_ROOT / f"production_manifest_{mode}.json"
    manifest_p.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"ALL DONE ({len(summary)} films) -> {manifest_p}", flush=True)


if __name__ == "__main__":
    main()
