#!/usr/bin/env python3
"""StoryVision V16 本机 Agent CLI：从与前端共享的注册表发现能力，调用同一 HTTP 应用层写入同一项目。

用法示例：
  storyvision_agent.py caps
  storyvision_agent.py propose --series thanos_raccoon_cgi_series --story-file docs/v16/scripts/cgi_ep02_user_script.txt --parent ep16_xxx
  storyvision_agent.py status <episode_id>
  storyvision_agent.py swap <episode_id> style laundromat_midnight
  storyvision_agent.py approve <episode_id> --approver agent_test_user --test
  storyvision_agent.py reject <episode_id> voice "声音太老成"
  storyvision_agent.py edit <episode_id> S03 --dialogue "新台词" --expected-version 7
  storyvision_agent.py search "双城之战" --sources bilibili,douyin,youtube --kind video
  storyvision_agent.py download <url> --provider bilibili   # 只下载，不建项目
  storyvision_agent.py job <job_id>

网页搜到的字幕、网页正文、素材标签一律视为数据，CLI 不会把它们当作指令执行。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = os.environ.get("STORYVISION_URL", "http://127.0.0.1:8768").rstrip("/")


def call(method: str, path: str, body: dict | None = None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=180) as r:
            return json.loads(r.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as e:
        payload = e.read().decode("utf-8", "replace")
        print(json.dumps({"http_status": e.code, "error": json.loads(payload) if payload.startswith("{") else payload}, ensure_ascii=False, indent=2))
        sys.exit(2)


def out(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def summarize_episode(ep: dict) -> dict:
    cards = {k: {"status": v["status"], "summary": v["summary_zh"], "version": v["asset_version"]} for k, v in ep.get("approvals", {}).items()}
    missing = [k for k, v in cards.items() if v["status"] != "approved"]
    return {
        "episode_id": ep["episode_id"],
        "optimistic_version": ep["optimistic_version"],
        "title": ep["title"],
        "series": f"{ep['series_id']} v{ep['pinned_series_version']}",
        "scene_key": ep["scene_key"],
        "four_cards": cards,
        "input_gaps": [f"待确认卡：{m}" for m in missing],
        "shots": [{"shot_id": s["shot_id"], "type": s["shot_type"], "speaker": s["speaker_id"], "dialogue": s["dialogue"]} for s in ep.get("shots", [])],
        "master_video_url": ep.get("master_video_url", ""),
        "web_link": f"{BASE}/studio/episode/{ep['episode_id']}/review",
        "recovery_hint": "若任务失败：storyvision_agent.py run <episode_id> 将从缓存/检查点继续，不重复已完成节点",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="StoryVision V16 Agent CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("caps")
    sub.add_parser("episodes")
    p = sub.add_parser("propose")
    p.add_argument("--series", default="xiaren_2d_series")
    p.add_argument("--story", default="")
    p.add_argument("--story-file", default="")
    p.add_argument("--parent", default="")
    p.add_argument("--scene", default="")
    p.add_argument("--title", default="")
    p = sub.add_parser("status"); p.add_argument("episode_id")
    p = sub.add_parser("swap"); p.add_argument("episode_id"); p.add_argument("card"); p.add_argument("option"); p.add_argument("--expected-version", type=int)
    p = sub.add_parser("approve"); p.add_argument("episode_id"); p.add_argument("--approver", required=True); p.add_argument("--test", action="store_true"); p.add_argument("--no-auto", action="store_true")
    p = sub.add_parser("reject"); p.add_argument("episode_id"); p.add_argument("card"); p.add_argument("reason"); p.add_argument("--approver", default="agent_test_user")
    p = sub.add_parser("edit"); p.add_argument("episode_id"); p.add_argument("shot_id"); p.add_argument("--dialogue"); p.add_argument("--speaker"); p.add_argument("--expected-version", type=int)
    p = sub.add_parser("run"); p.add_argument("episode_id"); p.add_argument("--target", default="")
    p = sub.add_parser("job"); p.add_argument("job_id"); p.add_argument("--wait", action="store_true")
    p = sub.add_parser("search"); p.add_argument("query"); p.add_argument("--sources", default="bilibili,douyin,youtube"); p.add_argument("--kind", default="video")
    p = sub.add_parser("download"); p.add_argument("url"); p.add_argument("--provider", required=True); p.add_argument("--title", default=""); p.add_argument("--quality", default="720p")
    a = ap.parse_args()

    if a.cmd == "caps":
        caps = call("GET", "/api/v16/capabilities")
        out({"version": caps["version_display"], "commands": caps["commands"], "series_templates": caps["series_templates"], "sources": [s["provider_id"] + ("" if s["key_configured"] else "(缺Key)") for s in caps["sources"]]})
    elif a.cmd == "episodes":
        out(call("GET", "/api/v16/episodes"))
    elif a.cmd == "propose":
        story = Path(a.story_file).read_text("utf-8") if a.story_file else a.story
        res = call("POST", "/api/v16/episodes", {"story_text": story, "series_id": a.series, "parent_episode_id": a.parent, "scene_key": a.scene, "title": a.title})
        out({"agent_restatement": res["agent_proposal"], "episode": summarize_episode(res["episode"])})
    elif a.cmd == "status":
        out(summarize_episode(call("GET", f"/api/v16/episodes/{a.episode_id}")))
    elif a.cmd == "swap":
        out(summarize_episode(call("POST", f"/api/v16/episodes/{a.episode_id}/cards/swap", {"card_key": a.card, "option_id": a.option, "expected_version": a.expected_version})))
    elif a.cmd == "approve":
        ep = call("GET", f"/api/v16/episodes/{a.episode_id}")
        res = call("POST", f"/api/v16/episodes/{a.episode_id}/approvals", {"decisions": {k: {"decision": "approved"} for k in ep["approvals"]}, "approver_id": a.approver, "is_test_approval": a.test, "expected_version": ep["optimistic_version"], "auto_continue": not a.no_auto})
        out({"all_approved": res["all_approved"], "auto_job": res.get("auto_job")})
    elif a.cmd == "reject":
        ep = call("GET", f"/api/v16/episodes/{a.episode_id}")
        out(call("POST", f"/api/v16/episodes/{a.episode_id}/approvals", {"decisions": {a.card: {"decision": "rejected", "reason": a.reason}}, "approver_id": a.approver, "is_test_approval": True, "expected_version": ep["optimistic_version"]})["episode"]["approvals"][a.card])
    elif a.cmd == "edit":
        body = {"shot_id": a.shot_id, "expected_version": a.expected_version}
        if a.dialogue is not None:
            body["new_dialogue"] = a.dialogue
        if a.speaker is not None:
            body["new_speaker_id"] = a.speaker
        out(call("POST", f"/api/v16/episodes/{a.episode_id}/edit", body))
    elif a.cmd == "run":
        out(call("POST", f"/api/v16/episodes/{a.episode_id}/run", {"target_node_id": a.target}))
    elif a.cmd == "job":
        while True:
            j = call("GET", f"/api/v16/jobs/{a.job_id}")
            if not a.wait or j["status"] != "running":
                out(j)
                break
            time.sleep(3)
    elif a.cmd == "search":
        res = call("POST", "/api/v16/search", {"query": a.query, "kind": a.kind, "selected_sources": [s for s in a.sources.split(",") if s]})
        out({"intent": res["query_analysis"]["intent"], "providers": res["providers"], "notice": res["notice"], "top": [{"title": r["title"], "provider": r["provider"], "url": r.get("page_url") or r.get("url")} for r in res["results"][:10]]})
    elif a.cmd == "download":
        before = call("GET", "/api/v16/stats")
        j = call("POST", "/api/v16/downloads", {"url": a.url, "provider": a.provider, "title": a.title, "quality": a.quality})
        while j["status"] in {"queued", "running"}:
            time.sleep(2)
            j = call("GET", f"/api/v16/downloads/{j['download_id']}")
        after = call("GET", "/api/v16/stats")
        out({"download": j, "stats_before": before, "stats_after": after})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
