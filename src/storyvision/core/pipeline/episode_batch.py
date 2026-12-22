"""长片分批编排：分批清单、共享角色/场景资产、稳定全局镜号、全局时间轴与字幕偏移、分集拼装与失败镜续跑。

设计约束：
- 绝不拿掉单任务 12 镜校验上限（`validate_plan`）与直接提示词 12,000 字符上限。
- 50 镜每集默认分为 5 批（每批 <= 12 镜，默认 10 镜/批），逐批运行、跨批共享角色定妆图与场景概念图。
- 任意批次或单镜失败时保留已完成批次和 `tasks.db`，支持原地失败镜续跑。
- 分集拼装时将各批成片按全局镜号顺序拼装，并精确累加每批实际成片时长以计算全局 SRT / ASS 字幕偏移。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from storyvision.core.acceptance.quality import run_full_qc
from storyvision.core.director.bible import StoryBible
from storyvision.core.editors import assemble as ed
from storyvision.core.editors.subtitle import Cue, write_ass, write_srt
from storyvision.core.pipeline.production import ProductionOptions, produce

MAX_SHOTS_PER_BATCH = 12


@dataclass
class BatchEntry:
    batch_index: int
    batch_id: str
    workdir: str
    global_shot_start: int          # 1-based inclusive
    global_shot_end: int            # 1-based inclusive
    shot_ids: list[str]
    global_shot_ids: list[str]
    status: str = "pending"         # pending / running / done / failed
    final_path: str = ""
    final_sha256: str = ""
    duration_s: float = 0.0
    srt_path: str = ""
    ass_path: str = ""
    error: str = ""
    updated_at: float = 0.0


@dataclass
class EpisodeManifest:
    episode_id: str
    title: str
    root_dir: str
    batch_size: int
    total_shots: int
    shared_assets_dir: str
    shared_characters: list[dict[str, Any]]
    shared_scenes: list[dict[str, Any]]
    shared_look: dict[str, Any] | None
    style: str
    batches: list[BatchEntry] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "episode_id": self.episode_id,
            "title": self.title,
            "root_dir": self.root_dir,
            "batch_size": self.batch_size,
            "total_shots": self.total_shots,
            "shared_assets_dir": self.shared_assets_dir,
            "shared_characters": self.shared_characters,
            "shared_scenes": self.shared_scenes,
            "shared_look": self.shared_look,
            "style": self.style,
            "batches": [asdict(b) for b in self.batches],
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EpisodeManifest":
        return cls(
            episode_id=data["episode_id"],
            title=data["title"],
            root_dir=data["root_dir"],
            batch_size=int(data["batch_size"]),
            total_shots=int(data["total_shots"]),
            shared_assets_dir=data["shared_assets_dir"],
            shared_characters=list(data.get("shared_characters") or []),
            shared_scenes=list(data.get("shared_scenes") or []),
            shared_look=data.get("shared_look"),
            style=data.get("style") or "",
            batches=[BatchEntry(**b) for b in (data.get("batches") or [])],
            created_at=float(data.get("created_at") or 0.0),
        )


def _save_json(path: Path, data: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def plan_episode_batches(
    bible: StoryBible,
    story_text: str,
    root_dir: str | Path,
    *,
    episode_id: str = "E01",
    batch_size: int = 10,
) -> Path:
    """将长片 StoryBible 切分为 <=12 镜的多个批次并落盘 `batch_manifest.json`。"""
    if not 1 <= batch_size <= MAX_SHOTS_PER_BATCH:
        raise ValueError(f"每批镜头数必须在 1..{MAX_SHOTS_PER_BATCH} 之间（收到 {batch_size}）")
    if not bible.shots:
        raise ValueError("分镜 shots 为空，无法分批")

    root = Path(root_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    shared_dir = root / "shared_assets"
    (shared_dir / "characters").mkdir(parents=True, exist_ok=True)
    (shared_dir / "scenes").mkdir(parents=True, exist_ok=True)
    (root / "story.txt").write_text(story_text, encoding="utf-8")

    batches: list[BatchEntry] = []
    total = len(bible.shots)
    for idx, start in enumerate(range(0, total, batch_size), 1):
        chunk = bible.shots[start : start + batch_size]
        batch_id = f"{episode_id}_B{idx:02d}"
        bdir = root / "batches" / batch_id
        (bdir / "input").mkdir(parents=True, exist_ok=True)

        global_ids: list[str] = []
        sub_shots = []
        for offset, shot in enumerate(chunk):
            g_num = start + offset + 1
            gid = f"{episode_id}_S{g_num:03d}"
            global_ids.append(gid)
            sub_shots.append(shot.model_copy(update={"shot_id": gid}))

        sub_bible = StoryBible(
            title=f"{bible.title or episode_id} · 第{idx}批",
            logline=bible.logline,
            style=bible.style,
            look=bible.look,
            characters=[c.model_copy(deep=True) for c in bible.characters],
            scenes=[s.model_copy(deep=True) for s in bible.scenes],
            timeline=[t.model_copy(deep=True) for t in bible.timeline],
            shots=sub_shots,
        )
        _save_json(bdir / "input" / "approved.json", sub_bible.model_dump())
        (bdir / "input" / "story.txt").write_text(story_text, encoding="utf-8")

        batches.append(
            BatchEntry(
                batch_index=idx,
                batch_id=batch_id,
                workdir=str(bdir),
                global_shot_start=start + 1,
                global_shot_end=start + len(chunk),
                shot_ids=[s.shot_id for s in chunk],
                global_shot_ids=global_ids,
            )
        )

    manifest = EpisodeManifest(
        episode_id=episode_id,
        title=bible.title or episode_id,
        root_dir=str(root),
        batch_size=batch_size,
        total_shots=total,
        shared_assets_dir=str(shared_dir),
        shared_characters=[c.model_dump() for c in bible.characters],
        shared_scenes=[s.model_dump() for s in bible.scenes],
        shared_look=bible.look.model_dump() if bible.look else None,
        style=bible.style,
        batches=batches,
    )
    manifest_path = root / "batch_manifest.json"
    _save_json(manifest_path, manifest.to_dict())
    return manifest_path


def _sync_shared_assets_in(shared_dir: Path, batch_dir: Path, batch_id: str) -> None:
    """将跨批共享的角色定妆图和场景概念图同步到本批目录，并在 tasks.db 标记复用。"""
    from storyvision.core.taskstore import TaskStore

    ts = TaskStore(batch_dir / "tasks.db")
    try:
        for stage, sub in (("character", "characters"), ("scene", "scenes")):
            src_dir = shared_dir / sub
            dst_dir = batch_dir / sub
            dst_dir.mkdir(parents=True, exist_ok=True)
            if not src_dir.is_dir():
                continue
            for png in sorted(src_dir.glob("*.png")):
                if png.stat().st_size <= 0:
                    continue
                target = dst_dir / png.name
                if not target.exists():
                    shutil.copy2(png, target)
                sid = png.stem
                if not ts.is_done(batch_id, stage, sid):
                    ts.start(batch_id, stage, sid)
                    ts.done(batch_id, stage, sid, output=str(target), elapsed=0.0)
    finally:
        ts.close()


def _sync_shared_assets_out(shared_dir: Path, batch_dir: Path) -> None:
    """将本批新生成的角色/场景定妆图回存至共享目录供后续批次复用。"""
    for sub in ("characters", "scenes"):
        src_dir = batch_dir / sub
        dst_dir = shared_dir / sub
        dst_dir.mkdir(parents=True, exist_ok=True)
        if not src_dir.is_dir():
            continue
        for png in sorted(src_dir.glob("*.png")):
            target = dst_dir / png.name
            if not target.exists() and png.stat().st_size > 0:
                shutil.copy2(png, target)


def run_episode_batch(
    manifest_path: str | Path,
    batch_index: int,
    *,
    options_factory: Callable[[Path, str], ProductionOptions] | None = None,
) -> BatchEntry:
    """运行或原地续跑指定批次（1-based）；失败保留已完成镜头，重试只补坏镜。"""
    mpath = Path(manifest_path).resolve()
    manifest = EpisodeManifest.from_dict(json.loads(mpath.read_text("utf-8")))
    entry = next((b for b in manifest.batches if b.batch_index == batch_index), None)
    if entry is None:
        raise ValueError(f"批次 {batch_index} 不存在")

    bdir = Path(entry.workdir)
    shared_dir = Path(manifest.shared_assets_dir)
    _sync_shared_assets_in(shared_dir, bdir, entry.batch_id)

    story_text = (bdir / "input" / "story.txt").read_text("utf-8")
    if options_factory is not None:
        opts = options_factory(bdir, entry.batch_id)
    else:
        opts = ProductionOptions(
            workdir=bdir,
            task_id=entry.batch_id,
            reviewed_plan=True,
            prompt_only=len(entry.global_shot_ids) == 1,
            max_shots=MAX_SHOTS_PER_BATCH,
        )

    entry.status = "running"
    entry.error = ""
    entry.updated_at = time.time()
    _save_json(mpath, manifest.to_dict())

    try:
        rep = produce(story_text, opts, title=f"{manifest.title} · 第{batch_index}批")
        _sync_shared_assets_out(shared_dir, bdir)
        entry.status = "done" if rep.final and rep.final.is_file() else "failed"
        entry.final_path = str(rep.final) if rep.final else ""
        entry.final_sha256 = _sha256_file(rep.final) if rep.final and rep.final.is_file() else ""
        entry.duration_s = round(ed.probe_duration(rep.final), 3) if rep.final and rep.final.is_file() else 0.0
        entry.srt_path = str(rep.srt) if rep.srt else ""
        entry.ass_path = str(rep.ass) if rep.ass else ""
        entry.error = "; ".join(rep.errors[:5]) if not rep.qc_ok else ""
        entry.updated_at = time.time()
        _save_json(mpath, manifest.to_dict())
        return entry
    except Exception as exc:
        _sync_shared_assets_out(shared_dir, bdir)
        entry.status = "failed"
        entry.error = str(exc)[:1000]
        entry.updated_at = time.time()
        _save_json(mpath, manifest.to_dict())
        raise


_SRT_TIME_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})")


def _parse_srt_cues(path: Path) -> list[Cue]:
    if not path.is_file():
        return []
    blocks = re.split(r"\r?\n\r?\n+", path.read_text("utf-8").strip())
    cues: list[Cue] = []
    for block in blocks:
        lines = [ln for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        m = _SRT_TIME_RE.search(lines[1])
        if not m:
            continue
        h1, m1, s1, ms1, h2, m2, s2, ms2 = (int(x) for x in m.groups())
        t0 = h1 * 3600 + m1 * 60 + s1 + ms1 / 1000.0
        t1 = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000.0
        text = "\n".join(lines[2:]).strip()
        if text:
            cues.append(Cue(start=t0, end=t1, text=text, speaker=""))
    return cues


def assemble_episode(
    manifest_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    width: int = 480,
    height: int = 864,
    fps: int = 24,
) -> dict[str, Any]:
    """按全局镜号顺序拼装各批成片，重算全局时间轴与字幕偏移并执行技术 QC。"""
    mpath = Path(manifest_path).resolve()
    manifest = EpisodeManifest.from_dict(json.loads(mpath.read_text("utf-8")))
    out_dir = Path(output_dir).resolve() if output_dir else Path(manifest.root_dir) / "episode_final"
    out_dir.mkdir(parents=True, exist_ok=True)

    ordered = sorted(manifest.batches, key=lambda b: b.batch_index)
    missing = [b.batch_id for b in ordered if b.status != "done" or not b.final_path or not Path(b.final_path).is_file()]
    if missing:
        raise RuntimeError(f"仍有未完成批次，禁止拼装缺批成片：{missing}")

    timeline: list[dict[str, Any]] = []
    global_cues: list[Cue] = []
    seams: list[float] = []
    cursor = 0.0
    video_inputs: list[Path] = []

    for b in ordered:
        mp4 = Path(b.final_path)
        dur = round(ed.probe_duration(mp4), 3)
        if timeline:
            seams.append(round(cursor, 3))
        if b.srt_path and Path(b.srt_path).is_file():
            for cue in _parse_srt_cues(Path(b.srt_path)):
                global_cues.append(Cue(
                    start=round(cue.start + cursor, 3),
                    end=round(cue.end + cursor, 3),
                    text=cue.text,
                    speaker=cue.speaker,
                ))
        timeline.append({
            "batch_index": b.batch_index,
            "batch_id": b.batch_id,
            "global_shots": f"{b.global_shot_start}-{b.global_shot_end}",
            "global_shot_ids": b.global_shot_ids,
            "start_s": round(cursor, 3),
            "end_s": round(cursor + dur, 3),
            "duration_s": dur,
            "source_mp4": str(mp4),
            "source_sha256": _sha256_file(mp4),
        })
        cursor += dur
        video_inputs.append(mp4)

    # 统一视频/音频流并按 concat filter 无缝拼接，确保接缝处时间戳连续、无音画漂移
    episode_mp4 = out_dir / f"{manifest.episode_id}_episode.mp4"
    inputs: list[str] = []
    filter_parts: list[str] = []
    concat_in = ""
    for i, mp4 in enumerate(video_inputs):
        inputs += ["-i", str(mp4)]
        filter_parts.append(f"[{i}:v]fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[v{i}]")
        filter_parts.append(f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{i}]")
        concat_in += f"[v{i}][a{i}]"
    filter_parts.append(f"{concat_in}concat=n={len(video_inputs)}:v=1:a=1[outv][outa]")
    ed.run([
        "ffmpeg", "-y", *inputs,
        "-filter_complex", ";".join(filter_parts),
        "-map", "[outv]", "-map", "[outa]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", str(episode_mp4),
    ])

    global_srt = write_srt(global_cues, out_dir / f"{manifest.episode_id}_episode.srt")
    global_ass = write_ass(global_cues, out_dir / f"{manifest.episode_id}_episode.ass", width=width, height=height)
    qc = run_full_qc(episode_mp4, ass=global_ass if global_cues else None)
    qc.write(out_dir / "episode_qc.json", out_dir / "episode_qc.md")

    report = {
        "episode_id": manifest.episode_id,
        "title": manifest.title,
        "batches_count": len(ordered),
        "total_shots": manifest.total_shots,
        "seams_s": seams,
        "expected_total_duration_s": round(cursor, 3),
        "actual_duration_s": round(ed.probe_duration(episode_mp4), 3),
        "episode_mp4": str(episode_mp4),
        "episode_sha256": _sha256_file(episode_mp4),
        "global_srt": str(global_srt),
        "global_ass": str(global_ass),
        "global_subtitle_cues": len(global_cues),
        "qc": "PASS" if qc.ok else "FAIL",
        "timeline": timeline,
    }
    _save_json(out_dir / "episode_report.json", report)
    return report
