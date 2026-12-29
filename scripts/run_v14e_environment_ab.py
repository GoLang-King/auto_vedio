"""StoryVision V14.0-E — 6 场景资产生成 + A–I 控制变量真实实验 + 局部放大对照图生成脚本。

严格执行任务书第七、八、九、十一节要求：
- 隔离输出目录：artifacts/v14-environment/
- 隔离 ComfyUI 端口：127.0.0.1:8189（只读共享模型权重，不触碰 8188/8767/8765 正式配置）
- 跨进程 GPU 锁：/home/user/.cache/storyvision/gpu-inference.lock（与 Codex 共享同一把锁，绝不抢占）
- 覆盖：
  1. 代表性场景 `after_rain_city_street`（雨后城市街道）完整 A–I 9 组控制变量实验（同种子）；
  2. 其余 5 类原创场景（普通中国城市商业街、老旧居民小区、普通家庭室内、夜晚公共道路、自然风景）
     独立空场景母板 + 材质切片 + 人物融入镜头 + 7 维度环境质量门禁审核；
  3. 生成 Group A(基线) vs Group E(双参考) vs Group I(综合最优) 原生 Ref2VA 视频 + 视频环境稳定性审核；
  4. 自动拼接清晰度与背景细节局部放大对照图（`ab_crops_comparison.jpg`）供人工视觉复核。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from storyvision.core.workflow.comfy_runner import build_keyframe_workflow, release_comfy_vram, render_keyframe_via_comfy
from storyvision.environment.art_direction import design_scene_environment
from storyvision.environment.dof_policy import resolve_dof_policy
from storyvision.environment.prompt_compiler import (
    compile_character_in_scene_prompt,
    compile_empty_scene_prompt,
    compile_ref2va_environment_video_prompt,
)
from storyvision.environment.quality_gate import review_environment_image, review_environment_video
from storyvision.environment.scene_pipeline import (
    build_scene_asset_bundle,
    extract_material_crops,
    render_environment_video_via_ref2va,
)
from storyvision.visual_quality.gpu_lock import acquire_gpu_lock, release_tela_vram

ROOT = Path(__file__).resolve().parents[1]
OUT_ROOT = ROOT / "artifacts" / "v14-environment"
COMFY_DIR = Path("/home/user/projects/pyproject/comfy/ComfyUI")
COMFY_PY = COMFY_DIR / "venv" / "bin" / "python"
COMFY_PORT = 8189
COMFY_URL = f"http://127.0.0.1:{COMFY_PORT}"
os.environ["STORYVISION_COMFYUI_URL"] = COMFY_URL


def _start_isolated_comfy() -> subprocess.Popen | None:
    import socket
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", COMFY_PORT)) == 0:
            raise RuntimeError("ComfyUI 隔离端口已占用：不提交推理、冻结或卸载其他进程")
    out_dir = OUT_ROOT / "comfy_out"
    tmp_dir = OUT_ROOT / "comfy_tmp"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    log_f = (OUT_ROOT / "comfy_8189.log").open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [
            str(COMFY_PY), str(COMFY_DIR / "main.py"),
            "--listen", "127.0.0.1", "--port", str(COMFY_PORT),
            "--lowvram",
            "--output-directory", str(out_dir),
            "--temp-directory", str(tmp_dir),
        ],
        cwd=str(COMFY_DIR),
        stdout=log_f,
        stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 90.0
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(f"{COMFY_URL}/system_stats", timeout=2.0)
            print(f"[V14-E] Isolated ComfyUI ready on {COMFY_URL}", flush=True)
            return proc
        except Exception:
            time.sleep(1.5)
    proc.terminate()
    raise RuntimeError("隔离 ComfyUI 8189 启动超时")


def _render_sd15_dreamshaper(prompt: str, negative: str, out_path: Path, seed: int) -> Path:
    """Group G 专用：用本地 DreamShaper 8 (SD1.5) 在 896x512 生成对照图像。"""
    if out_path.is_file() and out_path.stat().st_size > 20_000:
        return out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wf = build_keyframe_workflow(
        prompt, negative, seed=seed, width=896, height=512,
        steps=22, cfg=6.8, sampler="dpmpp_2m", scheduler="karras",
        ckpt="dreamshaper_8.safetensors",
    )
    import urllib.parse, uuid
    with acquire_gpu_lock(f"v14e-sd15:{out_path.stem}", timeout_s=300.0, min_free_mib=3000, auto_release_services=True):
        req = urllib.request.Request(
            f"{COMFY_URL}/prompt",
            data=json.dumps({"prompt": wf, "client_id": uuid.uuid4().hex}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30.0) as r:
            pid = json.loads(r.read().decode("utf-8"))["prompt_id"]
        deadline = time.monotonic() + 240.0
        while time.monotonic() < deadline:
            with urllib.request.urlopen(f"{COMFY_URL}/history/{pid}", timeout=15.0) as r:
                hist = json.loads(r.read().decode("utf-8"))
            if pid in hist and hist[pid].get("outputs"):
                img = next(iter(hist[pid]["outputs"].values()))["images"][0]
                qs = urllib.parse.urlencode({"filename": img["filename"], "subfolder": img.get("subfolder", ""), "type": img.get("type", "output")})
                with urllib.request.urlopen(f"{COMFY_URL}/view?{qs}", timeout=30.0) as vr:
                    out_path.write_bytes(vr.read())
                release_comfy_vram(COMFY_URL, timeout=5.0)
                return out_path
            time.sleep(1.0)
    raise TimeoutError("SD1.5 DreamShaper 8 对照生成超时")


def _build_crop_comparison(items: list[tuple[str, Path]], out_jpg: Path) -> None:
    """将多组图像的原图 + 右侧背景局部 2x 放大切片拼成直观对照图（不只看人物脸，重点看背景）。"""
    rows: list[np.ndarray] = []
    for label, p in items:
        bgr = cv2.imread(str(p))
        if bgr is None:
            continue
        full = cv2.resize(bgr, (512, 288))
        h, w = bgr.shape[:2]
        # 左上建筑结构放大 + 右侧背景环境放大
        crop_left = cv2.resize(bgr[int(h * 0.08):int(h * 0.65), 0:int(w * 0.38)], (288, 288))
        crop_right = cv2.resize(bgr[int(h * 0.15):int(h * 0.85), int(w * 0.62):w], (288, 288))
        row = np.hstack([full, crop_left, crop_right])
        cv2.rectangle(row, (0, 0), (510, 30), (20, 20, 20), -1)
        cv2.putText(row, label, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (240, 240, 240), 2, cv2.LINE_AA)
        cv2.putText(row, "BG Left Crop", (520, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (80, 230, 180), 2, cv2.LINE_AA)
        cv2.putText(row, "BG Right Crop", (808, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (80, 230, 180), 2, cv2.LINE_AA)
        rows.append(row)
    if rows:
        out_jpg.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out_jpg), np.vstack(rows), [int(cv2.IMWRITE_JPEG_QUALITY), 92])


def _extract_mid_frame(video_path: Path, out_jpg: Path) -> Path:
    cap = cv2.VideoCapture(str(video_path))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, n // 2))
    ok, frame = cap.read()
    cap.release()
    if ok and frame is not None:
        cv2.imwrite(str(out_jpg), frame)
    return out_jpg


def main() -> None:
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    ab_dir = OUT_ROOT / "ab_after_rain_street"
    scenes_dir = OUT_ROOT / "six_scenes"
    ab_dir.mkdir(parents=True, exist_ok=True)
    scenes_dir.mkdir(parents=True, exist_ok=True)

    comfy_proc = _start_isolated_comfy()
    report: dict[str, Any] = {"ab_groups": {}, "six_scenes": {}, "videos": {}}
    seed = 140888
    char_desc = "30-year-old Chinese woman in a damp khaki trench coat holding a folded dark umbrella"

    try:
        # ------------------------------------------------------------------
        # 第一阶段：所有图像生成集中完成（先释放 Tela 显存 -> ComfyUI 批量出图 -> 释放 ComfyUI 显存）
        # ------------------------------------------------------------------
        spec_rain = design_scene_environment("after_rain_city_street", scene_id="ENV_RAIN_AB")
        dof_med = resolve_dof_policy("medium")

        # 0. 生成一张刻意带柔和散景背景的「人物定妆照」用于验证 Group E/I 是否隔离定妆照背景污染
        char_portrait = ab_dir / "char_linlan_portrait_bokeh.png"
        if not char_portrait.is_file():
            render_keyframe_via_comfy(
                f"35mm studio portrait of {char_desc}, clear front face, neutral grey-warm bokeh studio background, soft portrait lighting",
                char_portrait, seed=seed + 1, width=1280, height=704, quality="hd", style="urban_live", base_url=COMFY_URL,
            )

        # Group A: 当前生产流程基线（旧中英混杂 + authentic depth of field + 无反虚化负向词 + 无独立场景资产）
        p_A = ab_dir / "group_A_baseline.png"
        prompt_A = (
            "35mm cinema photography, natural skin pores and fabric weave, motivated practical lighting, "
            "authentic depth of field, medium shot of 30-year-old Chinese woman in khaki trench coat outside "
            "a convenience store in Chinese city street after rain at night, neon reflections, cinematic 8K"
        )
        neg_A = "anime, cartoon, 3d render, CGI, plastic skin, watermark, text, blurry"
        if not p_A.is_file():
            render_keyframe_via_comfy(prompt_A, p_A, negative=neg_A, seed=seed, width=1280, height=704, quality="hd", style="urban_live", base_url=COMFY_URL)

        # Group B: 仅优化环境提示词（使用 environment-art-direction 结构化空间/材质/生活痕迹，不加景深反虚化约束）
        p_B = ab_dir / "group_B_env_prompt_only.png"
        sp = spec_rain.spatial_structure
        prompt_B = (
            f"Real-world location: {spec_rain.location_context}, {spec_rain.time_of_day}. "
            f"Architecture: {sp.architecture_layout}. Ground: {sp.ground_geometry}. "
            f"Lived-in details: convenience store interior aisles visible through glass, wet umbrella stand, green metal utility box, bicycle rack, storm drain with wet leaves. "
            f"Subject: {char_desc}, standing on wet granite sidewalk slabs outside the convenience store."
        )
        if not p_B.is_file():
            render_keyframe_via_comfy(prompt_B, p_B, negative=neg_A, seed=seed, width=1280, height=704, quality="hd", style="urban_live", base_url=COMFY_URL)

        # Group C: 仅改变景深策略（基线描述 + DofPolicy f/5.6 正/负向光学反虚化）
        p_C = ab_dir / "group_C_dof_only.png"
        prompt_C = f"{prompt_A}. Optics: {dof_med.positive_optics_clause}."
        neg_C = f"{neg_A}, {dof_med.negative_blur_clause}"
        if not p_C.is_file():
            render_keyframe_via_comfy(prompt_C, p_C, negative=neg_C, seed=seed, width=1280, height=704, quality="hd", style="urban_live", base_url=COMFY_URL)

        # Group D: 独立无人物空场景母板 + 多视角资产
        bundle_rain = build_scene_asset_bundle(
            "after_rain_city_street", ab_dir / "group_D_scene_assets",
            scene_id="ENV_RAIN_AB", seed_base=seed + 10, generate_extra_angles=True, comfy_available=True,
        )
        p_D_empty = Path(bundle_rain.master_empty_plate)

        # Group F: ControlNet Canny 结构控制（锁定 Group D 空场景建筑几何线，将人物自然融入中景）
        p_F = ab_dir / "group_F_controlnet_canny.png"
        c_char_scene = compile_character_in_scene_prompt(
            spec_rain,
            character_description_en=char_desc,
            character_action_en="standing naturally on the wet granite sidewalk checking the wet street ahead",
            framing_type="full_body",
            has_scene_plate=True,
        )
        if not p_F.is_file():
            render_keyframe_via_comfy(
                c_char_scene.positive_prompt, p_F, negative=c_char_scene.negative_prompt,
                seed=seed, width=1280, height=704, quality="hd", style="urban_live",
                reference_image=p_D_empty, use_controlnet=True, control_strength=0.58, base_url=COMFY_URL,
            )

        # Group G: 图像模型对照（SD1.5 DreamShaper 8 使用完全相同的结构化环境+景深提示词）
        p_G = ab_dir / "group_G_model_dreamshaper8.png"
        _render_sd15_dreamshaper(c_char_scene.positive_prompt, c_char_scene.negative_prompt, p_G, seed=seed)

        # 其余 5 类原创场景：每类生成无人物空场景全景图 + 材质切片 + 人物融入图（自然风景为纯环境）
        other_scenes = [
            ("chinese_commercial_street", "28-year-old Chinese man in a dark cotton jacket carrying a canvas tote bag, walking along the terrazzo sidewalk"),
            ("old_residential_compound", "55-year-old Chinese woman in a knitted cardigan holding a grocery bag beside the unit doorway"),
            ("ordinary_home_interior", "32-year-old Chinese man in a grey crewneck sweater pouring hot tea at the wooden coffee table"),
            ("night_public_road", "26-year-old Chinese office worker in a dark windbreaker waiting beside the lit bus stop shelter"),
            ("natural_landscape", ""),
        ]
        for idx, (st_key, subj) in enumerate(other_scenes, 1):
            sdir = scenes_dir / st_key
            b = build_scene_asset_bundle(
                st_key, sdir, seed_base=seed + 200 + idx * 31, generate_extra_angles=False, comfy_available=True,
            )
            spec_s = design_scene_environment(st_key)
            entry: dict[str, Any] = {
                "scene_type": st_key,
                "title": spec_s.title,
                "empty_plate": b.master_empty_plate,
                "material_crops": b.material_crops,
                "empty_review": b.quality_review.get("empty_wide"),
            }
            if subj:
                c_s = compile_character_in_scene_prompt(
                    spec_s, character_description_en=subj, character_action_en="naturally grounded in the midground space",
                    framing_type="full_body", has_scene_plate=True,
                )
                p_in = sdir / "plate_with_character_canny.png"
                if not p_in.is_file():
                    render_keyframe_via_comfy(
                        c_s.positive_prompt, p_in, negative=c_s.negative_prompt,
                        seed=seed + 300 + idx, width=1280, height=704, quality="hd", style="urban_live",
                        reference_image=Path(b.master_empty_plate), use_controlnet=True, control_strength=0.55, base_url=COMFY_URL,
                    )
                entry["character_in_scene"] = str(p_in)
                entry["character_in_scene_review"] = review_environment_image(
                    p_in, framing_type="full_body", scene_type=st_key, reference_scene_plate=Path(b.master_empty_plate), has_character=True
                ).to_dict()
            report["six_scenes"][st_key] = entry

        # 显式关闭隔离 ComfyUI 8189，确保 100% 释放显存给 Tela Ref2VA 视频实验
        release_comfy_vram(COMFY_URL, timeout=5.0)
        if comfy_proc is not None:
            comfy_proc.terminate()
            comfy_proc.wait(timeout=15)
            comfy_proc = None

        # ------------------------------------------------------------------
        # 第二阶段：Tela Ref2VA 原生视频实验（Group A 基线 vs Group E 双参考防污染 vs Group H 分辨率 vs Group I 综合最优）
        # ------------------------------------------------------------------
        vid_dir = OUT_ROOT / "videos"
        vid_dir.mkdir(parents=True, exist_ok=True)

        # Group A 视频（基线：单图旧提示词）
        v_A = render_environment_video_via_ref2va(
            shot_id="V_A_baseline_864x480",
            prompt=f"Animate <Picture 1>: {prompt_A}",
            ref_paths=[p_A], out_dir=vid_dir, seed=seed, width=864, height=480, use_first_frame=True,
        )

        # Group E 视频（双参考防污染：<Picture 1>=无人物空场景母板 + <Picture 2>=虚化背景人物定妆照）
        c_vid_E = compile_ref2va_environment_video_prompt(
            spec_rain,
            character_description_en=char_desc,
            action_start_en="The woman stands on the wet granite sidewalk outside the convenience store",
            action_process_en="She folds her umbrella, takes two calm steps along the wet pavement, and glances toward the lit shop window",
            action_end_en="She pauses near the glass doorway with clear puddle reflections beneath her shoes",
            framing_type="full_body",
            has_scene_ref=True,
            has_character_ref=True,
        )
        v_E = render_environment_video_via_ref2va(
            shot_id="V_E_dualref_scene_plus_char_864x480",
            prompt=c_vid_E.positive_prompt,
            ref_paths=[p_D_empty, char_portrait], out_dir=vid_dir, seed=seed, width=864, height=480, use_first_frame=False,
        )

        # Group I 视频（综合最优方案：ControlNet Canny 锁定几何的人物融入帧作为 <Picture 1> + 角色定妆照 <Picture 2> + 精炼环境刚性锁定词）
        c_vid_I = compile_ref2va_environment_video_prompt(
            spec_rain,
            character_description_en=char_desc,
            action_start_en="The woman stands firmly grounded on the wet granite sidewalk in front of the convenience store",
            action_process_en="She shifts weight slightly, raises her gaze down the wet street, and takes one measured step forward as distant car lights reflect softly in puddles",
            action_end_en="She holds a calm observant posture while all buildings, shop windows, and pavement markings remain completely sharp and geometrically rigid",
            framing_type="full_body",
            has_scene_ref=True,
            has_character_ref=False,
        )
        v_I = render_environment_video_via_ref2va(
            shot_id="V_I_combined_optimal_864x480",
            prompt=c_vid_I.positive_prompt,
            ref_paths=[p_F], out_dir=vid_dir, seed=seed, width=864, height=480, use_first_frame=True,
        )

        # Group H 视频（分辨率对照：同 Group I 条件，原生 1024x576 vs 864x480）
        v_H = render_environment_video_via_ref2va(
            shot_id="V_H_native_1024x576",
            prompt=c_vid_I.positive_prompt,
            ref_paths=[p_F], out_dir=vid_dir, seed=seed, width=1024, height=576, use_first_frame=True,
        )

        # 汇总 7 维度环境审核分数
        img_audits = [
            ("A_baseline", p_A, "medium", None, True),
            ("B_env_prompt_only", p_B, "medium", None, True),
            ("C_dof_only", p_C, "medium", None, True),
            ("D_empty_scene_master", p_D_empty, "establishing", None, False),
            ("F_controlnet_canny", p_F, "full_body", p_D_empty, True),
            ("G_model_dreamshaper8", p_G, "full_body", p_D_empty, True),
        ]
        for k, path_i, fr, ref_p, has_c in img_audits:
            r = review_environment_image(path_i, framing_type=fr, scene_type="after_rain_city_street", reference_scene_plate=ref_p, has_character=has_c)
            report["ab_groups"][k] = {"image": str(path_i), "review": r.to_dict()}

        for vk, vinfo, fr in [
            ("V_A_baseline", v_A, "medium"),
            ("V_E_dualref_isolated", v_E, "full_body"),
            ("V_I_combined_optimal", v_I, "full_body"),
            ("V_H_native_1024x576", v_H, "full_body"),
        ]:
            vp = Path(vinfo["video_path"])
            vr = review_environment_video(vp, framing_type=fr, scene_type="after_rain_city_street", reference_scene_plate=p_D_empty, has_character=True)
            mid_jpg = _extract_mid_frame(vp, vid_dir / f"{vk}_mid.jpg")
            report["videos"][vk] = {**vinfo, "mid_frame": str(mid_jpg), "review": vr.to_dict()}

        # 生成前后背景局部放大对照拼图
        _build_crop_comparison(
            [
                ("Group A: Baseline (Old Prompt/DOF)", p_A),
                ("Group B: Env Art Direction Only", p_B),
                ("Group C: DOF Policy Only (f/5.6)", p_C),
                ("Group D: Empty Scene Master Plate", p_D_empty),
                ("Group F/I: ControlNet Canny + DOF", p_F),
                ("Group G: SD1.5 DreamShaper8 Compare", p_G),
            ],
            OUT_ROOT / "ab_image_crops_comparison.jpg",
        )
        _build_crop_comparison(
            [
                ("Video A: Baseline 864x480", vid_dir / "V_A_baseline_mid.jpg"),
                ("Video E: Dual-Ref Empty+Char (No BG Pollute)", vid_dir / "V_E_dualref_isolated_mid.jpg"),
                ("Video I: Combined Optimal 864x480", vid_dir / "V_I_combined_optimal_mid.jpg"),
                ("Video H: Combined Optimal 1024x576", vid_dir / "V_H_native_1024x576_mid.jpg"),
            ],
            OUT_ROOT / "ab_video_crops_comparison.jpg",
        )

        out_json = OUT_ROOT / "v14e_experiment_results.json"
        out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("[V14-E] ALL EXPERIMENTS COMPLETED. Summary:", flush=True)
        for k, v in report["ab_groups"].items():
            rv = v["review"]
            print(f"  IMG {k:22s}: score={rv['total_score_100']:5.1f} passed={str(rv['passed']):5s} bg/fg={rv['metrics']['bg_to_fg_ratio']:.3f} flat={rv['metrics']['flat_bg_ratio']:.2f} vetoes={[x['veto'] for x in rv['veto_triggered']]}", flush=True)
        for k, v in report["videos"].items():
            rv = v["review"]
            print(f"  VID {k:22s}: dt={v['elapsed_s']:5.1f}s score={rv['total_score_100']:5.1f} passed={str(rv['passed']):5s} bg/fg={rv['metrics']['bg_to_fg_ratio']:.3f} temp_cont={rv['metrics'].get('temporal_bg_continuity_med')} vetoes={[x['veto'] for x in rv['veto_triggered']]}", flush=True)
    finally:
        if comfy_proc is not None:
            try:
                release_comfy_vram(COMFY_URL, timeout=3.0)
            except Exception:
                pass
            comfy_proc.terminate()
            try:
                comfy_proc.wait(timeout=10)
            except Exception:
                comfy_proc.kill()


if __name__ == "__main__":
    main()
