"""V16 引擎冒烟：应用层直接跑一集 2D（与网页共用同一应用层），用于调试，不作为验收证据。"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from storyvision.v16.application import V16StudioApplication

root = Path(__file__).resolve().parents[1]
state = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "artifacts/v16/smoke_state"
app = V16StudioApplication(root, state)
story = (root / "docs/v16/scripts/xiaren_ep01_user_script.txt").read_text("utf-8")
t0 = time.time()
prop = app.create_episode_proposal(story_text=story, series_id="xiaren_2d_series")
ep_id = prop["episode"]["episode_id"]
print("EP", ep_id, {k: v["status"] for k, v in prop["episode"]["approvals"].items()})
ep = app.get_episode(ep_id)
r = app.decide_approvals(ep_id, decisions={k: {"decision": "approved"} for k in ep.approvals}, approver_id="smoke_test_user", is_test_approval=True, expected_version=ep.optimistic_version)
print("approved", r["all_approved"])
ep = app.plan_causal_storyboard(ep_id)
for s in ep.shots:
    print(s.shot_id, s.shot_type, s.speaker_id, s.dialogue, json.dumps(s.prop_states, ensure_ascii=False)[:120])
res = app.run_episode_pipeline(ep_id)
print("RUN", res["run"]["status"], res["run"]["error_text"][:400])
print("executed", res["run"]["executed_nodes"])
ep = app.get_episode(ep_id)
print("MASTER", ep.master_video_path, round(time.time() - t0, 1), "s", ep.telemetry)
