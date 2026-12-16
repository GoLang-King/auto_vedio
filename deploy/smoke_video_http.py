import json, sys, time
from pathlib import Path
sys.path.insert(0, "/home/user/projects/pyproject/auto_vedio/src")
from storyvision.plugins import autoload_plugins
from storyvision.plugins.video_tela import TelaBackend
from storyvision.core.backends.base import RenderRequest
from storyvision.core.shot_manager.shot import ShotCard

autoload_plugins()
card = ShotCard(shot_id="T01", plot_basis="test", framing="中景", action="A white paper boat drifts slowly across calm dark water; soft window light moves across the frame.", duration_s=3.0, is_narration=False, narration="")
b = TelaBackend(mode="http", api_url="http://127.0.0.1:8765", dwd_adapter="pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors", steps=2)
print("health:", b.health(), flush=True)
req = RenderRequest(shot=card, first_frame=Path("/home/user/projects/pyproject/auto_vedio/deploy/logs/test_image/api_test.png"), last_frame=None,
                    size="custom", aspect="9:16", duration_s=3.0,
                    extra={"out_dir": "/home/user/projects/pyproject/auto_vedio/deploy/logs/test_video", "custom_wh": [480, 864],
                           "seed": 1234, "require_dwd": True, "audio_mode": "none", "timeout_s": 900})
t0 = time.time()
r = b.render(req)
print(json.dumps({"elapsed_s": r.elapsed_s, "output": str(r.output) if r.output else None, "error": r.error, "meta": r.meta}, ensure_ascii=False, indent=2), flush=True)
print("wall_s:", round(time.time()-t0, 2), flush=True)
