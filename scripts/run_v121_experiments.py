"""StoryVision V12.1 — Ref2VA 控制变量实验与人物身份漂移修复对照脚本。

严格执行 V12.1 第三、五节要求：
1. 固定种子、真实 GPU 推理、实测耗时与 SFace 128D 人脸嵌入余弦相似度；
2. 对比：
   - A1: V12.0 旧路线（单参考图、无角色定妆照）
   - A2: V12.1 角色锁定路线（<Picture 1>=角色定妆照, <Picture 2>=场景构图, 精炼三段式动作词, steps=6）
   - A3: V12.1 角色锁定高步数路线（同 A2, steps=8）
3. 验证二维动画角色定妆锁定对 V12.0 15-18s 异常黑白/画风跳变的修复效果。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from storyvision.core.backends.base import RenderRequest
from storyvision.core.director.film_director_v12 import compile_concise_ref2va_prompt
from storyvision.core.workflow.comfy_runner import release_comfy_vram, render_keyframe_via_comfy
from storyvision.plugins.video_tela import TelaBackend
from storyvision.visual_quality.auto_review import review_generated_video
from storyvision.visual_quality.gpu_lock import acquire_gpu_lock, release_tela_vram

OUT_DIR = Path("/home/user/projects/pyproject/auto_vedio/artifacts/v12.1/experiments")
REPORT_FILE = Path("/home/user/projects/pyproject/auto_vedio/docs/v12.1/ref2va_ablation_report.json")


def _ensure_img(prompt: str, out_path: Path, *, seed: int, style: str) -> Path:
    if out_path.is_file() and out_path.stat().st_size > 20_000:
        return out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    render_keyframe_via_comfy(prompt, out_path, seed=seed, width=1280, height=704, quality="hd", style=style)
    return out_path


def _run_ref2va(
    backend: TelaBackend,
    shot_id: str,
    prompt: str,
    refs: list[Path],
    *,
    steps: int,
    seed: int,
    out_dir: Path,
) -> tuple[Path, float]:
    out_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(out_dir.glob(f"{shot_id}_*.mp4"))
    if existing and existing[-1].stat().st_size > 100_000:
        return existing[-1], 0.0
    shot = SimpleNamespace(shot_id=shot_id, action=prompt, duration_s=5.17)
    req = RenderRequest(
        shot=shot,
        size="480p",
        aspect="16:9",
        first_frame=refs[0],
        extra={
            "engine": "ref2va",
            "custom_wh": (864, 480),
            "steps": steps,
            "seed": seed,
            "out_dir": str(out_dir),
            "audio_mode": "none",
            "ref_paths": [str(p) for p in refs],
        },
    )
    t0 = time.monotonic()
    with acquire_gpu_lock():
        res = backend.render(req)
    dt = round(time.monotonic() - t0, 2)
    if res.error or not res.output:
        raise RuntimeError(f"Ref2VA 实验 {shot_id} 失败: {res.error}")
    return Path(res.output), dt


def _actual_request_steps(video_path: Path) -> int | None:
    """Read the request manifest written by TelaBackend.

    The resident Tela service owns its loaded step count.  A caller can ask for
    another value, but that is not an eight-step experiment unless the wire
    manifest proves that the service accepted it.
    """
    manifest = video_path.with_suffix(".prompt.json")
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        value = data.get("request", {}).get("steps")
        return int(value) if value is not None else None
    except (OSError, ValueError, TypeError):
        return None


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)

    # 1. ComfyUI 生成锁定角色定妆照 + 场景构图首帧
    char_arthouse = OUT_DIR / "char_zhouping_portrait.png"
    scene_arthouse = OUT_DIR / "scene_train_window.png"
    char_anime = OUT_DIR / "char_xiaocheng_sheet.png"
    scene_anime = OUT_DIR / "scene_seawall_sunset.png"

    if not all(p.is_file() for p in (char_arthouse, scene_arthouse, char_anime, scene_anime)):
        release_tela_vram()
        _ensure_img(
            "35mm film portrait photography, 50-year-old Chinese male watchmaker Zhou Ping, weathered kind face, short salt-and-pepper hair, subtle stubble, wearing dark navy wool overcoat and grey scarf, clear front-facing upper-body portrait in soft overcast window light, authentic skin texture, natural lens bokeh",
            char_arthouse, seed=71001, style="arthouse",
        )
        _ensure_img(
            "35mm arthouse cinema medium shot inside an old green slow train carriage in northern China winter, frosted window showing snowy plains outside, empty wooden window seat with warm overcast winter light, brass pocket watch resting on small table, film grain",
            scene_arthouse, seed=71002, style="arthouse",
        )
        _ensure_img(
            "2D hand-drawn cel animation character portrait, 12-year-old East Asian boy Xiao Cheng, messy short black hair, bright dark eyes, wearing blue-and-white striped cotton t-shirt and khaki shorts, holding a small blue paper pinwheel, warm summer sunlight, crisp clean dark ink outlines, hand-painted watercolor anime style, no 3D CGI",
            char_anime, seed=72001, style="anime_2d",
        )
        _ensure_img(
            "2D hand-drawn anime background art, long concrete coastal seawall in summer Japan/East Asia seaside town, sparkling turquoise ocean waves, towering white cumulus clouds in azure sky, warm golden afternoon light, hand-painted gouache and watercolor texture, consistent crisp ink style",
            scene_anime, seed=72002, style="anime_2d",
        )
        release_comfy_vram()

    backend = TelaBackend()
    seed = 812101

    prompt_concise = compile_concise_ref2va_prompt(
        style="realistic_cinema",
        shot_size="medium shot (50mm)",
        camera_motion="slow subtle handheld breathing",
        subject_anchor="50-year-old Chinese watchmaker Zhou Ping in dark navy wool overcoat and grey scarf",
        action_start="Zhou Ping sits by the frosted train window holding an antique brass pocket watch",
        action_process="He gently wipes the glass face of the watch with his thumb, then lifts his eyes toward the snowy plains outside",
        action_end="He holds a quiet reflective gaze out the window as winter light glides across his face",
        scene_lighting="soft overcast winter daylight from the frosted train window, muted cool-warm palette",
        has_character_ref=True,
    )
    prompt_single = (
        "Animate <Picture 1>: medium shot inside winter slow train, 50-year-old Chinese man in dark navy wool coat "
        "wipes a brass pocket watch and looks out the frosted window at snowy plains, 35mm film grain."
    )

    # 实验 A1/A2/A3
    a1_path, a1_dt = _run_ref2va(backend, "A1_single_ref_steps6", prompt_single, [scene_arthouse], steps=6, seed=seed, out_dir=OUT_DIR)
    a2_path, a2_dt = _run_ref2va(backend, "A2_char_locked_steps6", prompt_concise, [char_arthouse, scene_arthouse], steps=6, seed=seed, out_dir=OUT_DIR)
    a3_path, a3_dt = _run_ref2va(backend, "A3_char_locked_steps8", prompt_concise, [char_arthouse, scene_arthouse], steps=8, seed=seed, out_dir=OUT_DIR)

    # 实验 B: 动画角色定妆锁定修复
    prompt_anime_locked = compile_concise_ref2va_prompt(
        style="handdrawn_anime",
        shot_size="medium tracking shot (35mm)",
        camera_motion="smooth lateral tracking alongside seawall",
        subject_anchor="12-year-old boy Xiao Cheng with short black hair in blue-and-white striped t-shirt holding a blue paper pinwheel",
        action_start="Xiao Cheng runs along the sunlit coastal seawall holding the blue paper pinwheel forward",
        action_process="The sea breeze spins the pinwheel rapidly while his black hair and shirt flutter naturally",
        action_end="He laughs and slows slightly looking out over the sparkling ocean horizon",
        scene_lighting="bright warm summer sunlight, vivid azure sky and turquoise sea, consistent color palette",
        has_character_ref=True,
    )
    b1_path, b1_dt = _run_ref2va(backend, "B1_anime_char_locked_steps6", prompt_anime_locked, [char_anime, scene_anime], steps=6, seed=seed + 10, out_dir=OUT_DIR)

    a1_actual = _actual_request_steps(a1_path)
    a2_actual = _actual_request_steps(a2_path)
    a3_actual = _actual_request_steps(a3_path)
    b1_actual = _actual_request_steps(b1_path)
    results: dict[str, Any] = {
        "A1_single_ref_steps6": {
            "video": str(a1_path), "elapsed_s": a1_dt, "requested_steps": 6,
            "actual_request_steps": a1_actual, "steps": a1_actual, "refs": [str(scene_arthouse)],
            "review": review_generated_video(a1_path, reference_image=scene_arthouse, character_portrait=char_arthouse, style="realistic_cinema").to_dict(),
        },
        "A2_char_locked_steps6": {
            "video": str(a2_path), "elapsed_s": a2_dt, "requested_steps": 6,
            "actual_request_steps": a2_actual, "steps": a2_actual, "refs": [str(char_arthouse), str(scene_arthouse)],
            "review": review_generated_video(a2_path, reference_image=scene_arthouse, character_portrait=char_arthouse, style="realistic_cinema").to_dict(),
        },
        "A3_char_locked_steps8": {
            "video": str(a3_path), "elapsed_s": a3_dt, "requested_steps": 8,
            "actual_request_steps": a3_actual, "steps": a3_actual,
            "comparison_valid": a3_actual == 8,
            "comparison_note": "Tela resident service accepted 8 steps" if a3_actual == 8 else "invalid 8-step comparison: resident Tela manifest reports a different step count",
            "refs": [str(char_arthouse), str(scene_arthouse)],
            "review": review_generated_video(a3_path, reference_image=scene_arthouse, character_portrait=char_arthouse, style="realistic_cinema").to_dict(),
        },
        "B1_anime_char_locked_steps6": {
            "video": str(b1_path), "elapsed_s": b1_dt, "requested_steps": 6,
            "actual_request_steps": b1_actual, "steps": b1_actual, "refs": [str(char_anime), str(scene_anime)],
            "review": review_generated_video(b1_path, reference_image=scene_anime, character_portrait=char_anime, style="handdrawn_anime").to_dict(),
        },
    }
    REPORT_FILE.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for k, v in results.items():
        rev = v["review"]
        print(f"[{k}] dt={v['elapsed_s']}s sharp={rev['mean_sharpness']} flow={rev['mean_motion_flow']} identity={rev['identity_metrics']}", flush=True)


if __name__ == "__main__":
    main()
