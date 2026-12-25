"""StoryVision V12.0 P1 — 三部原始参考视频全维度深度反向分析脚本。

真实读取用户指定的三部原始参考视频：
1. 66fc24bf09425a3cdc188dcd8009b082_raw.mp4 (89.65s, 1280x720, 30fps)
2. ad479c0cee1bff5b1d4998f24fa1d140_raw.mp4 (49.43s, 1288x720, 30fps)
3. b766dc1ca6d6fc14a26d1d16f1423ba2_raw.mp4 (338.78s, 1280x720, 30fps)

执行：
- 0.1s 精度反向分镜 + 前后帧视觉切点分类（hard_cut / transition / fast_motion）
- 逐镜头光学/色彩/构图/光流运镜分析（OpenCV Farneback Optical Flow + HSV/Luma/Edge）
- 完整音轨分析（FFmpeg silencedetect + volumedetect 动态范围/静默占比）
- 生成高清 4x4 关键帧联系表（contact_sheet.jpg）
- 调用本地 8899 导演大模型（qwen4-35b-a3b）生成结构化影视创作规律与原创复用模板
- 交付：JSON + CSV 分镜表 + Markdown 专业分析报告 + 可复用原创创作模板
"""

from __future__ import annotations

import csv
import json
import math
import re
import subprocess
import urllib.request
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from storyvision.core.director.local_storyboard import analyze as reverse_analyze

REF_DIR = Path("/home/user/文档/xwechat_files/wxid_or4m5c75wnok22_0bf9/msg/video/2026-12")
OUT_DOCS = Path("/home/user/projects/pyproject/auto_vedio/docs/v12.0/references")
OUT_ART = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v12.0/references")

REFS = [
    ("ref1_urban_realistic", "66fc24bf09425a3cdc188dcd8009b082_raw.mp4", "都市写实真人参考标杆"),
    ("ref2_handdrawn_anime", "ad479c0cee1bff5b1d4998f24fa1d140_raw.mp4", "二维手绘动画参考标杆"),
    ("ref3_arthouse_cinema", "b766dc1ca6d6fc14a26d1d16f1423ba2_raw.mp4", "真人文艺电影参考标杆"),
]


def ffprobe_meta(path: Path) -> dict[str, Any]:
    out = subprocess.check_output([
        "ffprobe", "-v", "error",
        "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate,channels,bit_rate,color_space,color_primaries,color_transfer:format=duration,size,bit_rate",
        "-of", "json", str(path),
    ], text=True)
    return json.loads(out)


def analyze_audio_track(path: Path) -> dict[str, Any]:
    """用 FFmpeg 真实提取音量包络、峰值/均方根音量及静默段占比。"""
    p_vol = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120,
    )
    mean_m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", p_vol.stderr)
    max_m = re.search(r"max_volume:\s*([-\d.]+)\s*dB", p_vol.stderr)

    p_sil = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path), "-af", "silencedetect=noise=-35dB:d=0.4", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120,
    )
    sil_durs = [float(x) for x in re.findall(r"silence_duration:\s*([\d.]+)", p_sil.stderr)]
    total_sil = round(sum(sil_durs), 2)
    return {
        "mean_volume_db": float(mean_m.group(1)) if mean_m else None,
        "max_volume_db": float(max_m.group(1)) if max_m else None,
        "dynamic_headroom_db": round(float(max_m.group(1)) - float(mean_m.group(1)), 2) if (mean_m and max_m) else None,
        "silence_segments_count": len(sil_durs),
        "total_silence_s": total_sil,
    }


def analyze_shot_visuals(cap: cv2.VideoCapture, fps: float, start_s: float, end_s: float, save_mid_path: Path) -> dict[str, Any]:
    """抽取镜头前/中/后三帧，真实计算亮度、暗部、色温、饱和度、边缘密度与光流运镜类型。"""
    dur = max(0.1, end_s - start_s)
    t_samples = [start_s + dur * 0.2, start_s + dur * 0.5, start_s + dur * 0.8]
    frames = []
    for t in t_samples:
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(round(t * fps))))
        ok, img = cap.read()
        if ok and img is not None:
            frames.append(img)
    if not frames:
        return {"error": "frame_read_failed"}

    mid = frames[len(frames) // 2]
    save_mid_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(save_mid_path), mid, [int(cv2.IMWRITE_JPEG_QUALITY), 88])

    small = cv2.resize(mid, (320, 180))
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    luma = gray.astype(np.float32) / 255.0
    b_mean, g_mean, r_mean = [float(small[:, :, c].mean()) for c in (0, 1, 2)]
    edges = cv2.Canny(gray, 80, 180)
    edge_density = float((edges > 0).mean())
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    # 光流估计运镜幅度与方向
    flow_mag = 0.0
    cam_motion = "static_or_subtle"
    if len(frames) >= 2:
        g0 = cv2.cvtColor(cv2.resize(frames[0], (240, 135)), cv2.COLOR_BGR2GRAY)
        g1 = cv2.cvtColor(cv2.resize(frames[-1], (240, 135)), cv2.COLOR_BGR2GRAY)
        flow = cv2.calcOpticalFlowFarneback(g0, g1, None, 0.5, 3, 15, 3, 5, 1.2, 0)
        dx = float(np.median(flow[..., 0]))
        dy = float(np.median(flow[..., 1]))
        mag = float(np.mean(np.hypot(flow[..., 0], flow[..., 1])))
        flow_mag = round(mag, 3)
        if mag < 1.2:
            cam_motion = "static_tripod"
        elif abs(dx) > abs(dy) * 1.5 and abs(dx) > 1.0:
            cam_motion = "pan_right" if dx < 0 else "pan_left"
        elif abs(dy) > abs(dx) * 1.5 and abs(dy) > 1.0:
            cam_motion = "tilt_down" if dy < 0 else "tilt_up"
        else:
            cam_motion = "dolly_or_handheld_tracking"

    warmth = round((r_mean - b_mean) / 255.0, 4)
    return {
        "mid_frame": str(save_mid_path),
        "mean_luma": round(float(luma.mean()), 4),
        "shadow_ratio": round(float((luma < 0.22).mean()), 4),
        "highlight_ratio": round(float((luma > 0.82).mean()), 4),
        "saturation_mean": round(float(hsv[:, :, 1].mean() / 255.0), 4),
        "warmth_rb": warmth,
        "color_tone": "warm_cinematic" if warmth > 0.04 else ("cool_muted" if warmth < -0.04 else "neutral_natural"),
        "edge_density": round(edge_density, 4),
        "sharpness_laplacian": round(lap_var, 1),
        "optical_flow_mag": flow_mag,
        "camera_motion_est": cam_motion,
    }


def make_contact_sheet(frame_paths: list[Path], out_path: Path, cols: int = 4, max_tiles: int = 16) -> str | None:
    valid = [p for p in frame_paths if p.is_file()]
    if not valid:
        return None
    if len(valid) > max_tiles:
        step = len(valid) / max_tiles
        valid = [valid[int(i * step)] for i in range(max_tiles)]
    tw, th = 320, 180
    rows = math.ceil(len(valid) / cols)
    canvas = np.zeros((rows * th, cols * tw, 3), dtype=np.uint8)
    for idx, p in enumerate(valid):
        img = cv2.imread(str(p))
        if img is None:
            continue
        tile = cv2.resize(img, (tw, th))
        cv2.putText(tile, p.stem, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 240, 180), 1, cv2.LINE_AA)
        r, c = divmod(idx, cols)
        canvas[r * th:(r + 1) * th, c * tw:(c + 1) * tw] = tile
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    return str(out_path)


def synthesize_director_template(ref_id: str, label: str, summary: dict[str, Any]) -> dict[str, Any]:
    """调用本地 8899 导演大模型（qwen4-35b-a3b）根据真实量化统计总结原创影视创作模板。"""
    prompt = (
        f"你是电影级 AI 导演与摄影指导。以下是参考视频《{label}》({ref_id}) 的真实量化反向分镜统计（含时长、镜头数、平均镜长、运镜分布、亮度/暗部/色温/饱和度、边缘密度与音轨静默统计）。\n"
        f"请严格返回纯 JSON 对象，包含键：\n"
        f"- visual_grammar: 镜头语言、景别切换规律与构图原则\n"
        f"- lighting_and_color: 曝光、暗部保护、色温与电影质感规范\n"
        f"- motion_and_pacing: 运镜风格、动作节奏与剪辑呼吸感\n"
        f"- audio_and_silence: 声音设计、对白/环境音/静默运用规律\n"
        f"- likely_tech_pipeline_verified_vs_inferred: 明确区分可验证媒体事实与制作技术推测\n"
        f"- reusable_original_template: 包含 target_shot_duration_range_s, recommended_camera_mix, style_positive_rules, style_negative_rules, pacing_curve（用于指导原创作品，严禁复刻原片内容）\n\n"
        f"真实统计数据：\n{json.dumps(summary, ensure_ascii=False)[:3000]}"
    )
    body = json.dumps({
        "model": "qwen4-35b-a3b",
        "messages": [
            {"role": "system", "content": "你是专业电影导演、摄影指导与剪辑师。输出严谨、可执行的纯 JSON。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.25,
        "response_format": {"type": "json_object"},
    }).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:8899/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        content = str(d["choices"][0]["message"]["content"]).strip()
        if content.startswith("```"):
            content = content.strip("`")
            if content.lower().startswith("json"):
                content = content[4:].strip()
        parsed = json.loads(content)
        parsed["_llm_mode"] = "qwen4-35b-a3b_live"
        return parsed
    except Exception as exc:
        return {
            "_llm_mode": f"fallback:{str(exc)[:120]}",
            "visual_grammar": f"基于 {summary['shot_count']} 镜头实测节奏（均长 {summary['avg_shot_s']}s）组织起承转合。",
            "lighting_and_color": f"平均亮度 {summary['mean_luma']}，暗部占比 {summary['mean_shadow_ratio']}，色温倾向 {summary['dominant_tone']}。",
            "motion_and_pacing": f"主导运镜分布：{summary['camera_motion_counts']}",
            "audio_and_silence": f"均方根音量 {summary['audio'].get('mean_volume_db')} dB，静默段 {summary['audio'].get('silence_segments_count')} 处。",
            "reusable_original_template": {
                "target_shot_duration_range_s": [round(max(1.5, summary["avg_shot_s"] * 0.6), 1), round(summary["avg_shot_s"] * 1.4, 1)],
                "recommended_camera_mix": summary["camera_motion_counts"],
            },
        }


def main() -> None:
    OUT_DOCS.mkdir(parents=True, exist_ok=True)
    OUT_ART.mkdir(parents=True, exist_ok=True)
    all_templates: dict[str, Any] = {}

    for ref_id, filename, label in REFS:
        video = REF_DIR / filename
        if not video.is_file():
            raise FileNotFoundError(f"缺少参考视频: {video}")
        print(f"=== Analyzing {ref_id} ({filename}) ===", flush=True)
        meta = ffprobe_meta(video)
        audio = analyze_audio_track(video)
        sb_dir = OUT_ART / ref_id / "storyboard"
        sb = reverse_analyze(video, sb_dir, level="medium", max_frames=48, cleanup_review_frames=False)
        shots_plan = (sb.get("generation_conditions") or {}).get("director_shots") or []

        cap = cv2.VideoCapture(str(video))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        shot_records: list[dict[str, Any]] = []
        frame_paths: list[Path] = []
        cam_counter: Counter[str] = Counter()
        tone_counter: Counter[str] = Counter()

        for s in shots_plan:
            sid = s["shot_id"]
            mid_img = OUT_ART / ref_id / "keyframes" / f"{sid}.jpg"
            vis = analyze_shot_visuals(cap, fps, float(s["start_s"]), float(s["end_s"]), mid_img)
            if "mid_frame" in vis:
                frame_paths.append(mid_img)
                cam_counter[vis["camera_motion_est"]] += 1
                tone_counter[vis["color_tone"]] += 1
            shot_records.append({**s, **vis})
        cap.release()

        contact_path = OUT_DOCS / f"{ref_id}_contact_sheet.jpg"
        make_contact_sheet(frame_paths, contact_path)

        lumas = [r["mean_luma"] for r in shot_records if "mean_luma" in r]
        shadows = [r["shadow_ratio"] for r in shot_records if "shadow_ratio" in r]
        sats = [r["saturation_mean"] for r in shot_records if "saturation_mean" in r]
        edges = [r["edge_density"] for r in shot_records if "edge_density" in r]
        flows = [r["optical_flow_mag"] for r in shot_records if "optical_flow_mag" in r]
        dur_total = float(meta["format"]["duration"])
        cut_types = Counter(
            (c.get("visual_classification") or {}).get("cut_type", "unknown")
            for c in sb.get("candidates", [])
        )

        summary = {
            "ref_id": ref_id,
            "source_file": filename,
            "label": label,
            "duration_s": round(dur_total, 2),
            "resolution": f"{meta['streams'][1]['width'] if meta['streams'][0]['codec_type']=='audio' else meta['streams'][0]['width']}x{meta['streams'][1]['height'] if meta['streams'][0]['codec_type']=='audio' else meta['streams'][0]['height']}",
            "fps": round(fps, 2),
            "candidate_cuts_total": len(sb.get("candidates", [])),
            "cut_classification_counts": dict(cut_types),
            "shot_count": len(shot_records),
            "avg_shot_s": round(dur_total / max(1, len(shot_records)), 2),
            "mean_luma": round(float(np.mean(lumas)), 4) if lumas else 0.0,
            "mean_shadow_ratio": round(float(np.mean(shadows)), 4) if shadows else 0.0,
            "mean_saturation": round(float(np.mean(sats)), 4) if sats else 0.0,
            "mean_edge_density": round(float(np.mean(edges)), 4) if edges else 0.0,
            "mean_optical_flow": round(float(np.mean(flows)), 3) if flows else 0.0,
            "camera_motion_counts": dict(cam_counter),
            "dominant_tone": tone_counter.most_common(1)[0][0] if tone_counter else "neutral",
            "audio": audio,
        }

        director_insights = synthesize_director_template(ref_id, label, summary)
        full_doc = {
            "summary": summary,
            "ffprobe": meta,
            "contact_sheet": str(contact_path),
            "director_insights": director_insights,
            "shots": shot_records,
        }
        (OUT_DOCS / f"{ref_id}_analysis.json").write_text(json.dumps(full_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # 写入 CSV 分镜表
        csv_path = OUT_DOCS / f"{ref_id}_storyboard.csv"
        fieldnames = ["shot_id", "start_s", "end_s", "duration_s", "pacing_role", "camera_motion_est", "color_tone", "mean_luma", "shadow_ratio", "saturation_mean", "edge_density", "optical_flow_mag"]
        with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            for r in shot_records:
                w.writerow({k: r.get(k, "") for k in fieldnames})

        # 写入 Markdown 专业分析报告
        md = [
            f"# 参考视频深度反向分镜分析报告 — {label}（{ref_id}）\n",
            f"- **源文件**：`{filename}`",
            f"- **可验证媒体规格**：时长 `{summary['duration_s']}s` · 分辨率 `{summary['resolution']}` · 帧率 `{summary['fps']} fps`",
            f"- **切点检测与视觉分类**：候选切点 `{summary['candidate_cuts_total']}`（{summary['cut_classification_counts']}）→ 有效镜头 `{summary['shot_count']}` 个，平均镜长 `{summary['avg_shot_s']}s`",
            f"- **光学与色彩实测**：均亮度 `{summary['mean_luma']}` · 暗部占比 `{summary['mean_shadow_ratio']}` · 饱和度 `{summary['mean_saturation']}` · 边缘密度 `{summary['mean_edge_density']}` · 主导影调 `{summary['dominant_tone']}`",
            f"- **光流运镜分布**：平均光流幅度 `{summary['mean_optical_flow']}` · 分布 `{summary['camera_motion_counts']}`",
            f"- **音频轨实测**：均音量 `{audio.get('mean_volume_db')} dB` · 峰值 `{audio.get('max_volume_db')} dB` · 动态余量 `{audio.get('dynamic_headroom_db')} dB` · 静默段 `{audio.get('silence_segments_count')}` 处（累计 `{audio.get('total_silence_s')}s`）",
            f"- **关键帧联系表**：`{contact_path.name}`\n",
            "## 导演系统提取的原创创作规律与可复用模板\n",
            "```json",
            json.dumps(director_insights, ensure_ascii=False, indent=2),
            "```\n",
            "## 逐镜头量化分镜表（前 20 镜节选，完整表见同目录 CSV）\n",
            "| 镜头 | 起止(s) | 时长(s) | 节奏 | 运镜估计 | 影调 | 亮度 | 暗部占比 | 饱和度 | 光流 |",
            "|---|---:|---:|---|---|---|---:|---:|---:|---:|",
        ]
        for r in shot_records[:20]:
            md.append(
                f"| {r['shot_id']} | {r['start_s']}-{r['end_s']} | {r['duration_s']} | {r['pacing_role']} | {r.get('camera_motion_est','')} | {r.get('color_tone','')} | {r.get('mean_luma','')} | {r.get('shadow_ratio','')} | {r.get('saturation_mean','')} | {r.get('optical_flow_mag','')} |"
            )
        (OUT_DOCS / f"{ref_id}_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        all_templates[ref_id] = {"summary": summary, "template": director_insights}

    (OUT_DOCS / "reusable_templates.json").write_text(json.dumps(all_templates, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("ALL 3 REFERENCE VIDEOS ANALYZED SUCCESSFULLY!", flush=True)


if __name__ == "__main__":
    main()
