"""StoryVision V14.0-E — 独立环境质量验收系统（7 维度 100 分 + 9 项一票否决 + 缺陷定位）。

严格执行任务书第九节要求：
- 7 维度加权评分：
  1. spatial_structure (20): 建筑/透视直线结构、前景/中景/远景清晰度分布
  2. material_realism (15): 真实表面中高频微纹理（剔除高噪点伪细节，避免纯靠纹理熵/锐度误判）
  3. detail_validity (15): 非平滑色块占比 + 局部空间结构聚集度（区分有效物体细节与散乱噪点）
  4. lighting_physics (15): 曝光动态范围、明暗层次、无过曝死白/死黑、自然阴影过渡
  5. subject_environment_integration (15): 主体与背景色温/亮度协调度 + 底部接触阴影存在性
  6. temporal_env_stability (10): 视频背景区域跨帧结构稳定性与非预期扭曲检测
  7. cross_shot_continuity (10): 跨镜头同场景参考图结构/色调/透视连续性
- 一票否决项（触发即强制 passed=False 并给出具体缺陷区域与返工指令）：
  - unexpected_background_blur（非预期大面积背景模糊/色块）
  - architectural_structure_collapse（建筑/空间结构严重缺失）
  - severe_background_warping（视频背景严重扭曲/抖动）
  - lighting_conflict（人物与背景光照色温/亮度明显冲突）
  - missing_contact_shadow（人物底部接触阴影严重缺失/悬浮风险）
  - cross_shot_scene_break（跨镜头同场景发生不可解释的结构剧变）
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

from storyvision.environment.dof_policy import resolve_dof_policy
from storyvision.environment.models import EnvironmentReviewReport

DIMENSION_WEIGHTS: dict[str, float] = {
    "spatial_structure": 20.0,
    "material_realism": 15.0,
    "detail_validity": 15.0,
    "lighting_physics": 15.0,
    "subject_environment_integration": 15.0,
    "temporal_env_stability": 10.0,
    "cross_shot_continuity": 10.0,
}


def _grid_block_stats(bgr: np.ndarray) -> dict[str, Any]:
    """将画面切分为 4x4 网格，分别分析背景区域（外圈 12 格）与中心主体区域（内圈 4 格）。"""
    small = cv2.resize(bgr, (640, 360), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    h, w = gray.shape

    # 降噪后计算中频结构梯度（避免把高频雪花噪点误判为真实细节！）
    smooth = cv2.GaussianBlur(gray, (3, 3), 0.8)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
    grad_mag = np.hypot(gx, gy)

    # 噪点估计：原图与高斯平滑图残差 vs 结构梯度的比值
    noise_residual = float(np.mean(np.abs(gray.astype(np.float32) - smooth.astype(np.float32))))
    struct_signal = float(np.mean(grad_mag)) + 1e-5
    noise_to_signal = round(noise_residual / struct_signal, 4)

    # Hough 直线检测（衡量建筑/道路/门窗真实几何结构，而非糊团）
    edges = cv2.Canny(smooth, 45, 130)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=42, minLineLength=26, maxLineGap=8)
    line_count = 0 if lines is None else int(len(lines))
    vert_horiz_lines = 0
    if lines is not None:
        for ln in lines.reshape(-1, 4):
            dx = abs(int(ln[2]) - int(ln[0]))
            dy = abs(int(ln[3]) - int(ln[1]))
            if dx > dy * 3 or dy > dx * 3:
                vert_horiz_lines += 1

    bh, bw = h // 4, w // 4
    bg_grads: list[float] = []
    fg_grads: list[float] = []
    bg_laps: list[float] = []
    fg_laps: list[float] = []
    flat_bg_blocks = 0
    soft_bg_blocks = 0
    defect_regions: list[dict[str, Any]] = []

    for r in range(4):
        for c in range(4):
            patch_g = grad_mag[r * bh : (r + 1) * bh, c * bw : (c + 1) * bw]
            patch_gray = gray[r * bh : (r + 1) * bh, c * bw : (c + 1) * bw]
            patch_clean = cv2.medianBlur(patch_gray, 3)
            lap_v = float(cv2.Laplacian(patch_clean, cv2.CV_64F).var())
            g_mean = float(np.mean(patch_g))
            l_std = float(np.std(patch_gray))
            is_center = (r in (1, 2) and c in (1, 2))
            if is_center:
                fg_grads.append(g_mean)
                fg_laps.append(lap_v)
            else:
                bg_grads.append(g_mean)
                bg_laps.append(lap_v)
                is_bright_sky = (r == 0 and float(np.mean(patch_gray)) > 155.0)
                if not is_bright_sky and lap_v < 45.0:
                    soft_bg_blocks += 1
                if not is_bright_sky and ((g_mean < 11.5 and l_std < 28.0) or lap_v < 30.0):
                    flat_bg_blocks += 1
                    defect_regions.append({
                        "grid": f"row{r}_col{c}",
                        "bbox_norm": [round(c * 0.25, 2), round(r * 0.25, 2), 0.25, 0.25],
                        "issue": "blurred_or_flat_background_blob",
                        "grad_mean": round(g_mean, 2),
                        "hf_lap_var": round(lap_v, 1),
                    })

    bg_grad_med = float(np.median(bg_grads)) if bg_grads else 0.0
    fg_grad_med = float(np.median(fg_grads)) if fg_grads else 1.0
    bg_lap_med = float(np.median(bg_laps)) if bg_laps else 0.0
    fg_lap_med = float(np.median(fg_laps)) if fg_laps else 1.0
    bg_to_fg_ratio = round(bg_lap_med / max(8.0, fg_lap_med), 4)
    flat_bg_ratio = round(max(flat_bg_blocks, soft_bg_blocks) / max(1, len(bg_grads)), 4)

    # 主体与背景色温/亮度融合度（比较中心与外圈 LAB a/b 色度偏移及亮度差）
    center_lab = lab[bh : 3 * bh, bw : 3 * bw]
    border_mask = np.ones((h, w), dtype=bool)
    border_mask[bh : 3 * bh, bw : 3 * bw] = False
    border_lab = lab[border_mask]
    ab_diff = float(
        np.hypot(
            np.mean(center_lab[:, :, 1]) - np.mean(border_lab[:, 1]),
            np.mean(center_lab[:, :, 2]) - np.mean(border_lab[:, 2]),
        )
    )
    l_diff = abs(float(np.mean(center_lab[:, :, 0]) - np.mean(border_lab[:, 0])))

    # 底部接触阴影存在性（画面下方 25% 地面区域是否存在合理暗部梯度，排除完全均匀无阴影平面）
    ground_strip = gray[int(h * 0.72) :, :]
    ground_p10 = float(np.percentile(ground_strip, 10))
    ground_p60 = float(np.percentile(ground_strip, 60))
    ground_shadow_contrast = round(ground_p60 - ground_p10, 2)

    # 动态范围与曝光合理性
    p05, p95 = float(np.percentile(gray, 5)), float(np.percentile(gray, 95))
    clipped_white = float(np.mean(gray > 250))
    clipped_black = float(np.mean(gray < 4))

    return {
        "bg_grad_med": round(bg_grad_med, 2),
        "fg_grad_med": round(fg_grad_med, 2),
        "bg_to_fg_ratio": bg_to_fg_ratio,
        "flat_bg_ratio": flat_bg_ratio,
        "noise_to_signal": noise_to_signal,
        "hough_line_count": line_count,
        "arch_ortho_lines": vert_horiz_lines,
        "subject_bg_ab_diff": round(ab_diff, 2),
        "subject_bg_l_diff": round(l_diff, 2),
        "ground_shadow_contrast": ground_shadow_contrast,
        "dynamic_range_p95_p05": round(p95 - p05, 1),
        "clipped_white_ratio": round(clipped_white, 4),
        "clipped_black_ratio": round(clipped_black, 4),
        "defect_regions": defect_regions,
    }


def _scene_structural_continuity(bgr_a: np.ndarray, bgr_b: np.ndarray) -> float:
    """结合外圈背景区域梯度余弦 + ORB 匹配评估跨镜头同场景连续性。"""
    sa = cv2.resize(bgr_a, (320, 180))
    sb = cv2.resize(bgr_b, (320, 180))
    ga = cv2.cvtColor(sa, cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(sb, cv2.COLOR_BGR2GRAY)

    # 重点比较背景外圈，避免人物移动干扰场景连续性评分
    mask = np.ones_like(ga, dtype=np.uint8) * 255
    mask[45:145, 95:225] = 0

    gxa, gya = cv2.Sobel(ga, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(ga, cv2.CV_32F, 0, 1, ksize=3)
    gxb, gyb = cv2.Sobel(gb, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(gb, cv2.CV_32F, 0, 1, ksize=3)
    ma = np.hypot(gxa, gya)[mask > 0]
    mb = np.hypot(gxb, gyb)[mask > 0]
    grad_cos = float(np.dot(ma, mb) / (np.linalg.norm(ma) * np.linalg.norm(mb) + 1e-6))

    orb = cv2.ORB_create(nfeatures=250)
    kp1, des1 = orb.detectAndCompute(ga, mask)
    kp2, des2 = orb.detectAndCompute(gb, mask)
    orb_sim = 0.0
    if des1 is not None and des2 is not None and len(kp1) >= 6 and len(kp2) >= 6:
        matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(des1, des2)
        good = [m for m in matches if m.distance < 52]
        orb_sim = min(1.0, len(good) / max(10.0, min(len(kp1), len(kp2)) * 0.25))

    return round(0.55 * grad_cos + 0.45 * orb_sim, 4)


def review_environment_image(
    image_path: Path,
    *,
    framing_type: str = "medium",
    scene_type: str = "chinese_commercial_street",
    reference_scene_plate: Path | None = None,
    has_character: bool = True,
) -> EnvironmentReviewReport:
    """对单张场景图或人物+场景关键帧执行 7 维度环境质量审核。"""
    image_path = Path(image_path)
    bgr = cv2.imread(str(image_path))
    if bgr is None:
        raise FileNotFoundError(f"无法读取待审图像: {image_path}")

    return _review_environment_bgr(
        bgr, image_path, framing_type=framing_type, scene_type=scene_type,
        reference_scene_plate=reference_scene_plate, has_character=has_character,
    )


def _review_environment_bgr(
    bgr: np.ndarray, media_path: Path, *, framing_type: str, scene_type: str,
    reference_scene_plate: Path | None, has_character: bool,
) -> EnvironmentReviewReport:
    dof = resolve_dof_policy(framing_type)
    st = _grid_block_stats(bgr)
    is_nature = (scene_type == "natural_landscape")

    # 跨镜头参考一致性
    ref_cont: float | None = None
    if reference_scene_plate and Path(reference_scene_plate).is_file():
        ref_bgr = cv2.imread(str(reference_scene_plate))
        if ref_bgr is not None:
            ref_cont = _scene_structural_continuity(bgr, ref_bgr)

    # 7 维度评分（满分按权重）
    # 1. 空间结构合理性 (20)
    line_factor = 1.0 if is_nature else min(1.0, (st["hough_line_count"] / 35.0) * 0.65 + (st["arch_ortho_lines"] / 14.0) * 0.35)
    bg_ratio_factor = min(1.0, st["bg_to_fg_ratio"] / max(0.20, dof.min_bg_to_fg_sharpness_ratio))
    s_spatial = round(20.0 * (0.50 * bg_ratio_factor + 0.50 * line_factor), 2)

    # 2. 材质真实感 (15)：有效中频梯度减去噪点惩罚（防止满屏噪点骗高分）
    noise_penalty = max(0.0, (st["noise_to_signal"] - 0.30) * 1.8)
    tex_strength = min(1.0, st["bg_grad_med"] / 36.0)
    s_material = round(15.0 * max(0.15, tex_strength - noise_penalty), 2)

    # 3. 环境细节有效性 (15)：低色块占比 + 空间分布均衡
    blob_ok = max(0.0, 1.0 - max(0.0, st["flat_bg_ratio"] - 0.12) * 1.8)
    s_detail = round(15.0 * max(0.1, blob_ok), 2)

    # 4. 光影物理合理性 (15)
    dr_ok = min(1.0, st["dynamic_range_p95_p05"] / 150.0)
    clip_pen = min(0.6, (st["clipped_white_ratio"] + st["clipped_black_ratio"]) * 2.5)
    s_lighting = round(15.0 * max(0.2, dr_ok - clip_pen), 2)

    # 5. 人物与环境融合 (15)
    if has_character:
        color_harmony = max(0.0, 1.0 - max(0.0, st["subject_bg_ab_diff"] - 14.0) / 30.0)
        shadow_ok = min(1.0, st["ground_shadow_contrast"] / 28.0)
        s_integ = round(15.0 * (0.55 * color_harmony + 0.45 * shadow_ok), 2)
    else:
        s_integ = 15.0

    # 6. 跨帧环境稳定性 (10)：静态图默认给基线 8.0（视频阶段由真实光流覆盖）
    s_temporal = 8.0

    # 7. 跨镜头场景连续性 (10)
    s_cont = round(10.0 * min(1.0, (ref_cont / 0.45) if ref_cont is not None else 0.8), 2)

    # 一票否决检查
    vetoes: list[dict[str, Any]] = []
    suggestions: list[str] = []

    if (not dof.allow_shallow_bokeh) and (
        st["bg_to_fg_ratio"] < dof.min_bg_to_fg_sharpness_ratio * 0.72
        or st["flat_bg_ratio"] > dof.max_flat_blob_ratio
    ):
        vetoes.append({
            "veto": "unexpected_background_blur",
            "detail": (
                f"非预期背景虚化/色块：bg/fg={st['bg_to_fg_ratio']} (要求>={round(dof.min_bg_to_fg_sharpness_ratio*0.72, 2)}), "
                f"flat_bg_ratio={st['flat_bg_ratio']} (上限 {dof.max_flat_blob_ratio})"
            ),
        })
        suggestions.append(f"收小光圈至 {dof.aperture_fstop}，在正向词强化建筑/地面结构，负向词加入 heavy bokeh, blurred background")

    if (not is_nature) and st["hough_line_count"] < 10 and (not dof.allow_shallow_bokeh):
        vetoes.append({
            "veto": "architectural_structure_collapse",
            "detail": f"建筑/空间几何直线结构严重缺失（仅检测到 {st['hough_line_count']} 条有效结构线）",
        })
        suggestions.append("先生成无人物空场景全景资产并绑定 ControlNet Canny / Ref2VA <Picture 1> 锁定建筑几何")

    if has_character and st["subject_bg_ab_diff"] > 28.0 and st["subject_bg_l_diff"] > 45.0:
        vetoes.append({
            "veto": "lighting_conflict",
            "detail": f"人物与背景色温/光照明显冲突（LAB_ab差={st['subject_bg_ab_diff']}, 亮度差={st['subject_bg_l_diff']}）",
        })
        suggestions.append("统一人物与环境主光色温，禁止定妆照棚拍光污染正式镜头")

    if has_character and framing_type in ("full_body", "establishing") and st["ground_shadow_contrast"] < 8.0:
        vetoes.append({
            "veto": "missing_contact_shadow",
            "detail": f"人物地面接触阴影严重缺失（ground_shadow_contrast={st['ground_shadow_contrast']}）",
        })
        suggestions.append("在环境提示词中强化 ground contact shadow beneath shoes and curb edges")

    if ref_cont is not None and ref_cont < 0.16:
        vetoes.append({
            "veto": "cross_shot_scene_break",
            "detail": f"与同场景参考图结构连续性断裂（score={ref_cont} < 0.16）",
        })
        suggestions.append("确保同场景多镜头复用同一张空场景母板作为 <Picture 1> 参考条件")

    dim_scores = {
        "spatial_structure": s_spatial,
        "material_realism": s_material,
        "detail_validity": s_detail,
        "lighting_physics": s_lighting,
        "subject_environment_integration": s_integ,
        "temporal_env_stability": s_temporal,
        "cross_shot_continuity": s_cont,
    }
    total_score = round(sum(dim_scores.values()), 2)
    passed = (len(vetoes) == 0) and (total_score >= 68.0)

    return EnvironmentReviewReport(
        media_path=str(media_path),
        media_type="image",
        framing_type=dof.framing_type,
        passed=passed,
        total_score_100=total_score,
        dimension_scores=dim_scores,
        veto_triggered=vetoes,
        metrics={**st, "cross_shot_ref_continuity": ref_cont, "diagnostic_only": True,
                 "region_method": "fixed_grid_not_subject_segmentation"},
        defect_regions=st["defect_regions"],
        rework_suggestions=suggestions,
    )


def review_environment_video(
    video_path: Path,
    *,
    framing_type: str = "medium",
    scene_type: str = "chinese_commercial_street",
    reference_scene_plate: Path | None = None,
    has_character: bool = True,
    allow_zoom: bool = False,
    sample_count: int = 12,
) -> EnvironmentReviewReport:
    """对生成视频执行完整 7 维度环境质量 + 跨帧背景扭曲/稳定性审查。"""
    video_path = Path(video_path)
    if not 2 <= sample_count <= 120:
        raise ValueError("sample_count must be between 2 and 120")
    if not video_path.is_file():
        raise FileNotFoundError(f"无法读取待审视频: {video_path}")

    cap = cv2.VideoCapture(str(video_path))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    step = max(1, total_frames // max(2, sample_count))
    frames: list[np.ndarray] = []
    idx = 0
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        if idx % step == 0:
            frames.append(frame)
        idx += 1
    cap.release()
    if not frames:
        raise RuntimeError(f"视频无法解码任何帧: {video_path}")

    # 用中段代表帧做静态 7 维基础评估
    base_rep = _review_environment_bgr(
        frames[len(frames) // 2], video_path,
        framing_type=framing_type, scene_type=scene_type,
        reference_scene_plate=reference_scene_plate, has_character=has_character,
    )

    # 真实跨帧背景稳定性与扭曲检测（外圈背景区域相邻帧结构漂移 + 光流散度）+ 主体动态检测
    bg_cont_scores: list[float] = []
    bg_flow_stds: list[float] = []
    subj_flow_means: list[float] = []
    temporal_deltas: list[float] = []
    for fa, fb in zip(frames, frames[1:]):
        bg_cont_scores.append(_scene_structural_continuity(fa, fb))
        ga = cv2.cvtColor(cv2.resize(fa, (320, 180)), cv2.COLOR_BGR2GRAY)
        gb = cv2.cvtColor(cv2.resize(fb, (320, 180)), cv2.COLOR_BGR2GRAY)
        temporal_deltas.append(float(np.percentile(cv2.absdiff(ga, gb), 99)))
        flow = cv2.calcOpticalFlowFarneback(ga, gb, None, 0.5, 2, 11, 2, 5, 1.1, 0)
        mag = np.hypot(flow[..., 0], flow[..., 1])
        mask = np.ones((180, 320), dtype=bool)
        mask[45:145, 95:225] = False
        bg_flow_stds.append(float(np.std(mag[mask])))
        subj_flow_means.append(float(np.mean(mag[~mask])))

    med_bg_cont = round(float(np.median(bg_cont_scores)), 4) if bg_cont_scores else 0.0
    med_bg_warp_std = round(float(np.median(bg_flow_stds)), 4) if bg_flow_stds else 0.0
    med_subj_flow = round(float(np.median(subj_flow_means)), 4) if subj_flow_means else 0.0

    # 检测非预期推镜/景别漂移（使用 YuNet 测量视频前段与后段主脸宽度变化比例）
    face_scale_ratio: float | None = None
    if has_character and len(frames) >= 4:
        try:
            from storyvision.visual_quality.identity_sface import SFaceIdentityEvaluator, models_available
            if models_available():
                ev = SFaceIdentityEvaluator()
                early_w = [
                    r.bbox[2] for f in frames[:3]
                    if (r := ev.extract_primary_face(f)).detected and r.bbox
                ]
                late_w = [
                    r.bbox[2] for f in frames[-3:]
                    if (r := ev.extract_primary_face(f)).detected and r.bbox
                ]
                if early_w and late_w and float(np.median(early_w)) > 12.0:
                    face_scale_ratio = round(float(np.median(late_w)) / float(np.median(early_w)), 3)
        except Exception:
            face_scale_ratio = None

    # 用真实跨帧稳定性替换静态图默认值
    s_temporal = round(10.0 * min(1.0, max(0.1, (med_bg_cont / 0.55) * max(0.3, 1.0 - max(0.0, med_bg_warp_std - 1.5) * 0.2))), 2)
    base_rep.dimension_scores["temporal_env_stability"] = s_temporal
    base_rep.total_score_100 = round(sum(base_rep.dimension_scores.values()), 2)
    base_rep.media_path = str(video_path)
    base_rep.media_type = "video"
    base_rep.metrics["temporal_bg_continuity_med"] = med_bg_cont
    base_rep.metrics["temporal_bg_warp_flow_std"] = med_bg_warp_std
    base_rep.metrics["subject_motion_flow_med"] = med_subj_flow
    base_rep.metrics["face_scale_drift_ratio"] = face_scale_ratio

    max_delta = max(temporal_deltas, default=0.0)
    base_rep.metrics["max_adjacent_frame_gray_delta_p99"] = max_delta
    if max_delta <= 1.0:
        base_rep.veto_triggered.append({
            "veto": "static_or_no_measurable_motion",
            "detail": "抽样画面没有可靠运动；背景高相似度不能用作视频合格证据",
        })
        base_rep.rework_suggestions.append("核对完整原生视频、角色动作和摄影机轨迹；不得用静帧代替。")

    if med_bg_cont < 0.25 or med_bg_warp_std > 4.2:
        base_rep.veto_triggered.append({
            "veto": "severe_background_warping",
            "detail": f"视频背景跨帧严重扭曲/漂移（bg_cont={med_bg_cont}, bg_warp_std={med_bg_warp_std}）",
        })
        base_rep.rework_suggestions.append("锁定 <Picture 1> 空场景母板并降低镜头大幅度摇移，避免背景建筑在扩散中变形")

    if has_character and med_subj_flow < 0.14:
        base_rep.veto_triggered.append({
            "veto": "stiff_static_motion",
            "detail": f"主体动态过低，近似静态贴图微动（subject_motion_flow={med_subj_flow} < 0.14）",
        })
        base_rep.rework_suggestions.append("增加明确的三段式物理动作（迈步/转身/手部道具交互）与三分法非对称构图，避免正面站桩")

    if (not allow_zoom) and face_scale_ratio is not None and (face_scale_ratio > 1.38 or face_scale_ratio < 0.72):
        base_rep.veto_triggered.append({
            "veto": "unintended_scale_zoom_drift",
            "detail": f"固定机位镜头发生非预期推拉/景别漂移（首尾人脸宽度比={face_scale_ratio}x，允许区间 0.72-1.38）",
        })
        base_rep.rework_suggestions.append("锁定固定焦距与人物画面占比，正向词显式声明 constant subject scale，负向词加入 unintended zoom-in, camera push-in drift")

    base_rep.passed = (len(base_rep.veto_triggered) == 0) and (base_rep.total_score_100 >= 68.0)
    return base_rep
