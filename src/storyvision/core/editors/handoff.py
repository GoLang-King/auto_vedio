"""Portable editorial handoff using the already assembled picture and sound."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_STORED, ZipFile

BUNDLE_NAME = "edit-handoff.zip"


def _timeline(title: str, shots: list[tuple[str, Path, int]], transitions: list[str],
              overlaps: list[int], fps: int, qc_ok: bool) -> dict:
    """Serialize the stable OTIO schemas without adding a runtime dependency."""
    if not shots or len(transitions) != len(shots) - 1 or len(overlaps) != len(transitions):
        raise ValueError("剪辑时间线不完整")
    if fps < 1 or any(frames < 1 for _, _, frames in shots):
        raise ValueError("剪辑时间线帧数无效")
    if any(n < 0 or (n and mode not in {"fade", "dissolve", "crossfade"})
           for mode, n in zip(transitions, overlaps)):
        raise ValueError("剪辑时间线转场无效")

    def time(value: int) -> dict:
        return {"OTIO_SCHEMA": "RationalTime.1", "value": value, "rate": fps}

    def span(start: int, frames: int) -> dict:
        return {"OTIO_SCHEMA": "TimeRange.1", "start_time": time(start), "duration": time(frames)}

    def item(schema: str, name: str, **fields) -> dict:
        return {"OTIO_SCHEMA": schema, "name": name, "metadata": {}, "source_range": None,
                "effects": [], "markers": [], **fields}

    def clip(name: str, url: str, frames: int, start: int, end_trim: int) -> dict:
        return item("Clip.1", name, source_range=span(start, frames - start - end_trim),
                    media_reference={"OTIO_SCHEMA": "ExternalReference.1", "name": "",
                                     "metadata": {}, "target_url": url,
                                     "available_range": span(0, frames)})

    cuts = [(n // 2, n - n // 2) for n in overlaps]
    picture = []
    for i, (name, _, frames) in enumerate(shots):
        head = cuts[i - 1][0] if i else 0
        tail = cuts[i][1] if i < len(cuts) else 0
        incoming = overlaps[i - 1] if i else 0
        outgoing = overlaps[i] if i < len(overlaps) else 0
        if incoming + outgoing >= frames:
            raise ValueError("转场超出镜头范围")
        picture.append(clip(name, f"media/shot-{i + 1:03d}.mp4", frames, head, tail))
        if i < len(cuts) and overlaps[i]:
            before, after = cuts[i]
            mode = transitions[i]
            picture.append({"OTIO_SCHEMA": "Transition.1", "name": mode,
                            "metadata": {"storyvision": {"transition": mode}},
                            # fade is FFmpeg fade-to-black, not a cross dissolve.
                            "transition_type": "Custom" if mode == "fade" else "SMPTE_Dissolve",
                            "in_offset": time(before), "out_offset": time(after)})

    total = sum(frames for _, _, frames in shots) - sum(overlaps)
    tracks = [item("Track.1", "Picture", kind="Video", children=picture),
              item("Track.1", "Final mix", kind="Audio",
                   children=[clip("Final mix", "media/mix.wav", total, 0, 0)])]
    return {"OTIO_SCHEMA": "Timeline.1", "name": title, "global_start_time": time(0),
            "metadata": {"storyvision": {"technical_qc": "PASS" if qc_ok else "FAIL",
                                         "content_review": "needs_review"}},
            "tracks": item("Stack.1", "tracks", children=tracks)}


def export_handoff(workdir: Path, *, title: str, shots: list[tuple[str, Path, int]],
                   transitions: list[str], overlaps: list[int], fps: int, audio: Path,
                   srt: Path, ass: Path, qc_ok: bool) -> Path:
    """Store a self-contained snapshot; paths inside the archive are always relative."""
    timeline = _timeline(title, shots, transitions, overlaps, fps, qc_ok)
    root = workdir.resolve()
    destination = root / "final" / BUNDLE_NAME
    if not destination.parent.resolve().is_relative_to(root):
        raise ValueError("剪辑包输出目录不在制作目录内")
    files = [(f"media/shot-{i:03d}.mp4", path) for i, (_, path, _) in enumerate(shots, 1)]
    files.extend([("media/mix.wav", audio), ("subtitle.srt", srt), ("subtitle.ass", ass)])
    for name, path in files:
        if not path.resolve().is_relative_to(root) or not path.is_file():
            raise ValueError(f"剪辑包缺少制作素材：{name}")
        if name != "subtitle.srt" and path.stat().st_size == 0:
            raise ValueError(f"剪辑包素材为空：{name}")
    qc = "PASS" if qc_ok else "FAIL"
    guide = (
        "StoryVision 剪辑交接包\n"
        f"技术质检：{qc}；内容仍待审片，不是发布包。\n"
        "解压整个 ZIP 后，在支持 OpenTimelineIO 的编辑器中导入 timeline.otio。\n"
        "如提示重新定位素材，请指向同目录下的 media 文件夹。\n"
        "画面使用已裁切、调色、归一化且未烧字幕的镜头，不是升采样后的成片。\n"
        "音频为时间线对齐后的总混音；改镜头长度后请重新对齐音轨和字幕。\n"
        "SRT 和 ASS 是单独的字幕文件；ASS 包含成片的标题样式。\n"
        "编辑器对转场的支持不同；fade 表示经黑转场，可能需要在编辑器中重建。\n"
    )
    with NamedTemporaryFile(dir=destination.parent, prefix=".edit-handoff-", delete=False) as file:
        temp = Path(file.name)
    try:
        with ZipFile(temp, "w", ZIP_STORED) as bundle:
            bundle.writestr("timeline.otio", json.dumps(timeline, ensure_ascii=False, indent=2) + "\n")
            bundle.writestr("README.txt", guide)
            for name, path in files:
                bundle.write(path, name)
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)
    return destination
