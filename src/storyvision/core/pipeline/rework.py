"""单镜返工是非破坏性的制作修订：保留母版，复用所有无关素材。"""
from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

from storyvision.core.director.bible import StoryBible
from storyvision.core.pipeline.production import ProductionOptions, job_lock, produce


def _fork_job(source: Path, output: Path, *, redraw: str = "") -> tuple[StoryBible, str, dict]:
    if output.exists() or output.is_relative_to(source):
        raise ValueError("返工请使用源目录之外的全新目录")
    with job_lock(source):
        bible = StoryBible.model_validate_json((source / "input/bible.json").read_text("utf-8"))
        if redraw and not any(s.shot_id == redraw for s in bible.shots):
            raise ValueError(f"未找到镜头 {redraw}")
        if not all((source / "generated_clips" / f"{s.shot_id}.mp4").is_file() for s in bible.shots):
            raise ValueError("请先完成源制作再做单镜返工")
        if not (source / "logs/production_report.json").is_file():
            raise ValueError("源制作尚未形成报告")
        output.mkdir(parents=True, exist_ok=False)
        for name in ("input", "characters", "scenes", "keyframes", "generated_clips", "audio", "cost", "logs"):
            src = source / name
            if not src.is_dir():
                continue
            shutil.copytree(src, output / name, ignore=shutil.ignore_patterns("production_report.json", "request.json"))
        with sqlite3.connect(source / "tasks.db") as upstream, sqlite3.connect(output / "tasks.db") as downstream:
            upstream.backup(downstream)
            ids = [r[0] for r in downstream.execute("SELECT DISTINCT task_id FROM tasks")]
            if len(ids) != 1:
                raise ValueError("返工目录中必须有且只有一个任务")
            task_id = ids[0]
            for tid, stage, sid, old in downstream.execute(
                "SELECT task_id,stage,shot_id,output_path FROM tasks"
            ).fetchall():
                if old:
                    old_path = Path(old).resolve()
                    if old_path.is_relative_to(source):
                        dest = output / old_path.relative_to(source)
                        downstream.execute("UPDATE tasks SET output_path=? WHERE task_id=? AND stage=? AND shot_id=?",
                                           (str(dest), tid, stage, sid))
            if redraw:
                downstream.execute("DELETE FROM tasks WHERE stage='clip' AND shot_id=? AND task_id=?",
                                   (redraw, task_id))
    options_path = output / "input/production_options.json"
    options = json.loads(options_path.read_text("utf-8")) if options_path.is_file() else {}
    options_path.unlink(missing_ok=True)
    return bible, task_id, options


def remaster(source: Path, output: Path, *, profile: str | None = None, no_music: bool = False) -> dict:
    source, output = source.resolve(strict=True), output.resolve()
    bible, task_id, options = _fork_job(source, output)
    if profile:
        options["profile"] = profile
    if no_music:
        options.update(bgm_path="", music_dir="", allow_synth_music=False)
    options.update(workdir=output, task_id=task_id, use_identity=False, reuse_only=True)
    story = (output / "input/story.txt").read_text("utf-8")
    return produce(story, ProductionOptions(**options), title=bible.title).summary()


def revise_shot(source: Path, output: Path, shot_id: str, *, motion: str, seed: int,
                profile: str | None = None) -> dict:
    source, output = source.resolve(strict=True), output.resolve()
    if not motion.strip() or len(motion) > 3000:
        raise ValueError("动作提示词须为 1–3000 字")
    bible, task_id, options = _fork_job(source, output, redraw=shot_id)
    shot = next(s for s in bible.shots if s.shot_id == shot_id)
    # 只允许显式改交付尺寸，不重新生成非目标画面。
    if profile:
        options["profile"] = profile
    options.update(workdir=output, task_id=task_id, rework_shot=shot_id, force_seed=seed,
                   enable_i2v=True)
    opts = ProductionOptions(**options)
    shot.video_prompt = motion.strip()
    (output / "input/bible.json").write_text(bible.model_dump_json(indent=2), "utf-8")
    (output / "generated_clips" / f"{shot_id}.mp4").unlink()
    story = (output / "input/story.txt").read_text("utf-8")
    meta = {"parent": str(source), "shot_id": shot_id, "seed": seed, "motion": motion, "status": "running"}
    metadata = output / "revision.json"
    try:
        report = produce(story, opts, title=bible.title)
        meta["status"] = "done" if report.qc_ok else "qc_failed"
        return report.summary()
    except Exception:
        meta["status"] = "failed"
        raise
    finally:
        metadata.write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
