#!/usr/bin/env python3
"""通过真实 StoryVision Web API 提交并完成一次视频生成任务（工作台调用链验收）。

用法: .venv/bin/python deploy/web_e2e_acceptance.py [--mode prompt] [--prompt ...]
写入 deploy/logs/web_e2e_evidence.json 与 deploy/logs/web_e2e.log。
"""
from __future__ import annotations
import json, sys, time, urllib.request, urllib.error
from pathlib import Path

BASE = "http://127.0.0.1:8767"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LOG = []
EVIDENCE = {}


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.append(line)


def api(path, method="GET", data=None, timeout=30):
    body = None
    headers = {}
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            raw = r.read()
            ctype = r.headers.get("content-type", "")
            if "json" in ctype:
                return r.status, json.loads(raw.decode())
            return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode())
        except Exception:
            return e.code, raw.decode("utf-8", "replace")


def watch_studio(tid, targets, phase_label, max_wait=600, sample_gpu=True):
    t0 = time.time()
    samples = []
    last = ""
    while time.time() - t0 < max_wait:
        code, d = api(f"/api/studio/{tid}")
        if code != 200:
            raise RuntimeError(f"GET studio {tid} -> {code} {d}")
        st = d.get("status")
        err = d.get("error")
        key = f"{st}|{d.get('phase')}|{err or ''}"
        if key != last:
            log(f"{phase_label}: status={st} phase={d.get('phase')} error={err or ''}")
            last = key
        if sample_gpu:
            _, inf = api("/api/inference/status")
            g = (inf.get("gpu") or {}).get("gpus") or []
            if g:
                samples.append({
                    "t": round(time.time() - t0, 2), "status": st,
                    "gpu_util": g[0].get("utilization_pct"), "vram_used_mb": g[0].get("memory_used_mb"),
                    "vram_total_mb": g[0].get("memory_total_mb"),
                    "compute_apps": [(a.get("process_name"), a.get("used_gpu_memory_mb"))
                                     for a in ((inf.get("gpu") or {}).get("compute_apps") or [])],
                    "tela_vram_free_mb": (inf.get("tela_service") or {}).get("vram_free_mb"),
                    "active_jobs": (inf.get("tasks") or {}).get("active"),
                })
        if st in targets:
            if err:
                raise RuntimeError(f"{phase_label} 失败: {err}")
            return d, samples
        if st in {"draft_failed"} or (err and st not in {"running", "planning"}):
            raise RuntimeError(f"{phase_label} 失败: status={st} error={err}")
        time.sleep(2.0)
    raise RuntimeError(f"{phase_label} 超过 {max_wait}s 未到达 {targets}")


def main():
    prompt = ("A single continuous cinematic shot: a white paper boat drifts slowly across calm dark water "
              "while soft window light sweeps over its folded paper hull; subtle camera push-in, 35mm film still, no people, no text.")
    if "--prompt" in sys.argv:
        prompt = sys.argv[sys.argv.index("--prompt") + 1]

    code, plan_resp = api("/api/studio", "POST", {
        "mode": "prompt", "prompt": prompt, "title": "Web API 验收：纸船与窗光",
        "profile": "480p", "quality": "standard", "style_route": "auto",
    })
    log(f"POST /api/studio -> {code} {plan_resp}")
    if code != 202:
        raise RuntimeError(f"create studio failed: {code} {plan_resp}")
    tid = plan_resp["task_id"]
    EVIDENCE["web_task_id"] = tid
    EVIDENCE["prompt"] = prompt

    detail, _ = watch_studio(tid, {"prompts"}, "plan", max_wait=120, sample_gpu=False)
    EVIDENCE["plan"] = {"requested_model": detail.get("plan", {}).get("requested_model"),
                        "shots": [s.get("shot_id") for s in detail.get("plan", {}).get("bible", {}).get("shots", [])]}

    code, r = api(f"/api/studio/{tid}/stage", "POST", {"stage": "keyframes", "prompts": {}})
    log(f"POST keyframes stage -> {code} {r}")
    kf_detail, kf_samples = watch_studio(tid, {"frames"}, "keyframes", max_wait=300)
    EVIDENCE["keyframes"] = {"assets": kf_detail.get("assets", {}).get("keyframes"),
                             "warnings": kf_detail.get("warnings"),
                             "peak_gpu_util": max((s["gpu_util"] or 0) for s in kf_samples) if kf_samples else None,
                             "peak_vram_used_mb": max((s["vram_used_mb"] or 0) for s in kf_samples) if kf_samples else None}
    log(f"keyframes done: assets={EVIDENCE['keyframes']['assets']} warnings={EVIDENCE['keyframes']['warnings']}")

    code, r = api(f"/api/studio/{tid}/stage", "POST", {"stage": "clips", "prompts": {}})
    log(f"POST clips stage -> {code} {r}")
    clips_detail, clip_samples = watch_studio(tid, {"clips"}, "clips", max_wait=420)
    clip_sources = clips_detail.get("clips") or {}
    active_jobs = []
    for s in clip_samples:
        for j in (s.get("active_jobs") or []):
            if j.get("id") and j.get("id") not in [x.get("id") for x in active_jobs]:
                active_jobs.append(j)
    EVIDENCE["clips"] = {
        "assets": clips_detail.get("assets", {}).get("clips"),
        "clip_sources": clip_sources,
        "warnings": clips_detail.get("warnings"),
        "observed_tela_jobs": active_jobs,
        "peak_gpu_util": max((s["gpu_util"] or 0) for s in clip_samples) if clip_samples else None,
        "peak_vram_used_mb": max((s["vram_used_mb"] or 0) for s in clip_samples) if clip_samples else None,
        "samples_n": len(clip_samples),
    }
    Path("deploy/logs/web_e2e_gpu_samples.json").write_text(json.dumps({
        "keyframes": kf_samples, "clips": clip_samples}, ensure_ascii=False, indent=2), "utf-8")
    log(f"clips done: assets={EVIDENCE['clips']['assets']} sources={json.dumps(clip_sources, ensure_ascii=False)}")
    log(f"GPU during clips: peak_util={EVIDENCE['clips']['peak_gpu_util']}% peak_vram={EVIDENCE['clips']['peak_vram_used_mb']}MiB/8188 "
        f"compute_apps={sorted({str(a) for s in clip_samples for a in s['compute_apps']})}")

    code, r = api(f"/api/studio/{tid}/stage", "POST", {"stage": "export", "prompts": {}})
    log(f"POST export stage -> {code} {r}")
    exp_detail, _ = watch_studio(tid, {"done", "qc_failed"}, "export", max_wait=300, sample_gpu=False)
    report = exp_detail.get("report") or {}
    final = report.get("final")
    EVIDENCE["export"] = {"status": exp_detail.get("status"), "report_final": final,
                          "qc": report.get("qc"), "warnings": exp_detail.get("warnings") or report.get("errors")}
    if final:
        rel = "final/" + Path(final).name
        code, blob = api(f"/api/tasks/{tid}/file/{rel}")
        EVIDENCE["export"]["final_http_code"] = code
        EVIDENCE["export"]["final_bytes"] = len(blob) if isinstance(blob, (bytes, bytearray)) else None
        log(f"final via web file API -> HTTP {code}, {EVIDENCE['export']['final_bytes']} bytes, local={final}")
    log(f"export done: status={exp_detail.get('status')} qc={report.get('qc')} final={final} warnings={exp_detail.get('warnings')}")

    EVIDENCE["studio_detail"] = exp_detail
    out = Path("deploy/logs/web_e2e_evidence.json")
    out.write_text(json.dumps(EVIDENCE, ensure_ascii=False, indent=2), "utf-8")
    Path("deploy/logs/web_e2e.log").write_text("\n".join(LOG) + "\n", "utf-8")
    print("EVIDENCE_WRITTEN", out, flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"FATAL: {e}")
        Path("deploy/logs/web_e2e.log").write_text("\n".join(LOG) + "\n", "utf-8")
        raise
