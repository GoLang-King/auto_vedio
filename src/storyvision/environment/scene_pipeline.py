"""StoryVision V14.0-E — 独立场景资产生产管线与多视角环境连续性引擎。

完整链路：
场景规划 (environment-art-direction)
  → 无人物空场景全景图 (empty_wide)
  → 环境质量审核 (review_environment_image)
  → 多视角场景资产 (front_medium / reverse_angle / side_lateral，基于母板结构锚定)
  → 局部材质切片 (ground / facade / lived-in crops)
  → 人物定位与镜头合成 (ControlNet Canny / Ref2VA <Picture 1>=空场景 + <Picture 2>=人物)
  → 环境连续性与跨帧稳定性审核 (review_environment_video)

GPU 协调纪律：
- 严格复用全局跨进程文件锁 `/home/user/.cache/storyvision/gpu-inference.lock`；
- 绝不抢占或强制杀死 Codex 的推理进程；
- 所有实验产物严格写入独立输出目录 `artifacts/v14-environment/`。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cv2

from storyvision.core.backends.base import RenderRequest
from storyvision.core.workflow.comfy_runner import release_comfy_vram, render_keyframe_via_comfy
from storyvision.environment.art_direction import design_scene_environment
from storyvision.environment.models import SceneAssetBundle, SceneEnvironmentSpec
from storyvision.environment.prompt_compiler import (
    compile_character_in_scene_prompt,
    compile_empty_scene_prompt,
    compile_ref2va_environment_video_prompt,
)
from storyvision.environment.quality_gate import review_environment_image, review_environment_video
from storyvision.plugins.video_tela import TelaBackend
from storyvision.visual_quality.gpu_lock import acquire_gpu_lock, release_tela_vram


def extract_material_crops(image_path: Path, out_dir: Path) -> list[str]:
    """从高清空场景图中提取 3 张局部材质/结构放大切片（地面材质、建筑立面、生活细节区）用于质量审核与人工复核。"""
    bgr = cv2.imread(str(image_path))
    if bgr is None:
        return []
    h, w = bgr.shape[:2]
    out_dir.mkdir(parents=True, exist_ok=True)
    crops_spec = [
        ("crop_ground_material.png", (int(h * 0.62), h, int(w * 0.15), int(w * 0.65))),
        ("crop_architecture_facade.png", (int(h * 0.08), int(h * 0.58), int(w * 0.05), int(w * 0.52))),
        ("crop_lived_in_midground.png", (int(h * 0.25), int(h * 0.78), int(w * 0.48), int(w * 0.96))),
    ]
    paths: list[str] = []
    for fname, (y0, y1, x0, x1) in crops_spec:
        p = out_dir / fname
        cv2.imwrite(str(p), bgr[y0:y1, x0:x1])
        paths.append(str(p))
    return paths


def render_image_via_comfy_safe(
    *,
    prompt: str,
    negative: str,
    out_path: Path,
    seed: int,
    width: int = 1280,
    height: int = 704,
    reference_image: Path | None = None,
    use_controlnet: bool = False,
    control_strength: float = 0.52,
    denoise: float = 0.72,
    style: str = "urban_live",
) -> Path:
    """安全调用 ComfyUI SDXL 生成高清场景/关键帧（带断点复用与显存释放）。"""
    out_path = Path(out_path)
    if out_path.is_file() and out_path.stat().st_size > 30_000:
        return out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    return render_keyframe_via_comfy(
        prompt,
        out_path,
        negative=negative,
        seed=seed,
        width=width,
        height=height,
        quality="hd",
        style=style,
        reference_image=reference_image,
        denoise=denoise,
        use_controlnet=use_controlnet,
        control_strength=control_strength,
    )


def build_scene_asset_bundle(
    scene_type: str,
    out_dir: Path,
    *,
    scene_id: str | None = None,
    custom_brief: str = "",
    seed_base: int = 140100,
    generate_extra_angles: bool = True,
    use_llm: bool = False,
    comfy_available: bool = True,
) -> SceneAssetBundle:
    """执行完整场景资产生产：规划 -> 空场景全景 -> 审核 -> 多视角资产 -> 局部材质切片。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    spec: SceneEnvironmentSpec = design_scene_environment(
        scene_type, scene_id=scene_id, custom_brief=custom_brief, use_llm=use_llm
    )
    spec_path = out_dir / "scene_spec.json"
    spec_path.write_text(json.dumps(spec.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    style_comfy = "landscape" if scene_type == "natural_landscape" else "urban_live"
    wide_angle = spec.angles[0]
    wide_compiled = compile_empty_scene_prompt(spec, angle=wide_angle)
    (out_dir / "empty_wide_prompt.json").write_text(
        json.dumps(wide_compiled.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    master_plate = out_dir / "plate_empty_wide.png"
    angle_plates: dict[str, str] = {}
    material_crops: list[str] = []
    quality_review: dict[str, Any] = {}

    if comfy_available:
        render_image_via_comfy_safe(
            prompt=wide_compiled.positive_prompt,
            negative=wide_compiled.negative_prompt,
            out_path=master_plate,
            seed=seed_base,
            style=style_comfy,
        )
        rep = review_environment_image(
            master_plate,
            framing_type="establishing",
            scene_type=scene_type,
            has_character=False,
        )
        quality_review["empty_wide"] = rep.to_dict()
        material_crops = extract_material_crops(master_plate, out_dir / "material_crops")

        if generate_extra_angles:
            for idx, ang in enumerate(spec.angles[1:], 1):
                c_ang = compile_empty_scene_prompt(spec, angle=ang)
                p_ang = out_dir / f"plate_{ang.angle_id}.png"
                # 利用空场景母板作为潜空间/风格锚点（低控制强度允许机位变化同时保持材质与光色一致）
                render_image_via_comfy_safe(
                    prompt=c_ang.positive_prompt,
                    negative=c_ang.negative_prompt,
                    out_path=p_ang,
                    seed=seed_base + idx * 17,
                    reference_image=master_plate,
                    denoise=0.78,
                    use_controlnet=False,
                    style=style_comfy,
                )
                angle_plates[ang.angle_id] = str(p_ang)
                ang_rep = review_environment_image(
                    p_ang,
                    framing_type=ang.framing,
                    scene_type=scene_type,
                    reference_scene_plate=master_plate,
                    has_character=False,
                )
                quality_review[ang.angle_id] = ang_rep.to_dict()

    bundle = SceneAssetBundle(
        scene_id=spec.scene_id,
        scene_type=spec.scene_type,
        spec_path=str(spec_path),
        master_empty_plate=str(master_plate),
        angle_plates=angle_plates,
        material_crops=material_crops,
        prop_refs=[],
        layout_data=spec.spatial_structure.to_dict(),
        lighting_data=spec.lighting_physics.to_dict(),
        quality_review=quality_review,
    )
    (out_dir / "scene_asset_bundle.json").write_text(
        json.dumps(bundle.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return bundle


def render_environment_video_via_ref2va(
    *,
    shot_id: str,
    prompt: str,
    ref_paths: list[Path],
    out_dir: Path,
    seed: int = 140900,
    width: int = 864,
    height: int = 480,
    steps: int = 6,
    use_first_frame: bool = False,
) -> dict[str, Any]:
    """通过共享 GPU 锁调用 Tela Ref2VA 生成原生视频（支持空场景 <Picture 1> + 人物 <Picture 2> 双参考隔离）。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(out_dir.glob(f"{shot_id}_*.mp4"))
    if existing and existing[-1].stat().st_size > 100_000:
        return {"video_path": str(existing[-1]), "elapsed_s": 0.0, "cached": True}

    backend = TelaBackend()
    shot_obj = SimpleNamespace(shot_id=shot_id, action=prompt, duration_s=3.05)
    req = RenderRequest(
        shot=shot_obj,
        size="480p",
        aspect="16:9",
        first_frame=ref_paths[0] if (use_first_frame and ref_paths) else None,
        extra={
            "engine": "ref2va",
            "custom_wh": (width, height),
            "steps": steps,
            "seed": seed,
            "out_dir": str(out_dir),
            "audio_mode": "none",
            "ref_paths": [str(p) for p in ref_paths],
        },
    )
    t0 = time.monotonic()
    with acquire_gpu_lock(f"v14e-ref2va:{shot_id}", timeout_s=600.0, min_free_mib=1000, auto_release_services=False):
        res = backend.render(req)
    elapsed = round(time.monotonic() - t0, 2)
    if res.error or not res.output:
        raise RuntimeError(f"Ref2VA 环境视频生成失败 ({shot_id}): {res.error}")
    return {"video_path": str(res.output), "elapsed_s": elapsed, "cached": False}


_SCENE_AMBIENCE_DEFAULTS: dict[str, tuple[str, str]] = {
    "after_rain_city_street": ("rain", "nostalgia"),
    "chinese_commercial_street": ("room", "warm"),
    "old_residential_compound": ("wind", "nostalgia"),
    "ordinary_home_interior": ("room", "warm"),
    "night_public_road": ("engine", "lonely"),
    "natural_landscape": ("creek", "hope"),
}


def attach_environment_soundtrack(
    video_in: Path,
    out_mp4: Path,
    *,
    scene_type: str = "after_rain_city_street",
    dialogue_text: str = "",
    speaker_name: str = "主角",
    gender_hint: str = "女",
    foley_recipe: str = "footsteps",
) -> dict[str, Any]:
    """为环境视频封装真实非静音四轨立体声音轨（环境音 + 拟音 + 可选对白TTS + 克制配乐），消除 -54dB 静音底噪问题。"""
    from storyvision.core.audio.sound_studio_v12 import (
        DialogueLine,
        MixTrackGains,
        mux_video_with_soundtrack,
        produce_film_soundtrack,
    )

    cap = cv2.VideoCapture(str(video_in))
    frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 73)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    cap.release()
    dur_s = max(2.0, round(frames / max(1.0, fps), 3))

    amb, mood = _SCENE_AMBIENCE_DEFAULTS.get(scene_type, ("rain", "nostalgia"))
    is_nature = (scene_type == "natural_landscape")
    lines = []
    chars = []
    if dialogue_text.strip() and not is_nature:
        chars = [{"asset_id": "CHAR_01", "name": speaker_name, "gender": gender_hint}]
        lines = [
            DialogueLine(
                line_id="L01", shot_id="S01", speaker_id="CHAR_01", speaker_name=speaker_name,
                text=dialogue_text.strip(), start_s=0.35, max_duration_s=max(1.5, dur_s - 0.5),
                gender_hint=gender_hint,
            )
        ]
    foley = [] if is_nature else [{"recipe": foley_recipe, "start_s": 0.2, "duration_s": min(2.5, dur_s - 0.2)}]
    if is_nature:
        foley = [{"recipe": "birds", "start_s": 0.3, "duration_s": min(2.2, dur_s - 0.3)}]

    sound_dir = out_mp4.parent / f"{out_mp4.stem}_sound"
    manifest = produce_film_soundtrack(
        out_dir=sound_dir,
        total_duration_s=dur_s,
        style="natural_landscape" if is_nature else "realistic_cinema",
        mood=mood,
        ambience_recipe=amb,
        characters=chars,
        dialogue_lines=lines,
        foley_cues=foley,
        gains=MixTrackGains(dialogue_db=0.0, ambience_db=-14.0, foley_db=-13.0, music_db=-16.0, fade_in_s=0.3, fade_out_s=0.5),
    )
    audio_metrics = mux_video_with_soundtrack(Path(video_in), Path(manifest["master_m4a"]), Path(out_mp4))
    return {"out_mp4": str(out_mp4), "audio_metrics": audio_metrics, "sound_manifest": manifest}
