"""Assemble a verified, reviewable export. This does not post to an account."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile


def export_material(root: Path, output: Path) -> Path:
    root = root.resolve()
    report = json.loads((root / "report.json").read_text("utf-8"))
    if report["qc"] != "PASS":
        raise ValueError("质检未过，无法标为可发布")
    files = json.loads((root / "manifest.json").read_text("utf-8"))["files"]
    required = {"material-edit.mp4", "credits.txt", "subtitle.srt", "edl.json", "qc.json", "report.json"}
    if set(files) != required:
        raise ValueError("交付清单不完整或含额外文件")
    if output.resolve() in {root / name for name in required | {"manifest.json"}}:
        raise ValueError("发布包不能覆盖制作产物")
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_name(output.name + ".part")
    try:
        with ZipFile(temp, "w", ZIP_STORED) as bundle:
            for name, expected in sorted(files.items()):
                path = root / name
                if not path.resolve().is_relative_to(root):
                    raise ValueError(f"清单存在外部文件：{name}")
                actual = sha256()
                with path.open("rb") as source, bundle.open(name, "w", force_zip64=True) as dest:
                    for chunk in iter(lambda: source.read(1 << 20), b""):
                        actual.update(chunk)
                        dest.write(chunk)
                if actual.hexdigest() != expected:
                    raise ValueError(f"文件已被更改：{name}")
            bundle.write(root / "manifest.json", arcname="manifest.json")
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    return output
