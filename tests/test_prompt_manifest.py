from storyvision.core.director.prompt_manifest import for_tela_http, context_at_frame, write
import hashlib
import json
import pytest


def test_manifest_tracks_exact_prompt_and_order_not_native_frame_control(tmp_path):
    uri = "data:image/png;base64,secret_inline_bytes"
    req = {"prompt": "海浪从画面左边进入。", "frames": 124,
           "refs": [{"data": uri}, {"data": uri+"2", "prompt_only": True}], "seed": 9}
    m = for_tela_http(shot_id="S01", payload=req, model_version="0.5.21")
    target = tmp_path/"trace.json"
    write(target,m)
    m = json.loads(target.read_text())
    assert "secret_inline_bytes" not in target.read_text()
    assert m["request"]["refs"][0]["data"]["wire_sha256"] == hashlib.sha256(uri.encode()).hexdigest()
    assert m["request"]["refs"][1]["prompt_only"]
    assert context_at_frame(m,7)["shot_local_time"] == {"numerator":7,"denominator":24}
    assert context_at_frame(m,123)["request"]["prompt"] == req["prompt"]
    assert context_at_frame(m,5)["control_granularity"] == "shot"
    with pytest.raises(IndexError):
        context_at_frame(m,124)
