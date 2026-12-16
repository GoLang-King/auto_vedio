#!/usr/bin/env python3
"""Download the pinned go-music-dl / go-novel-dl Linux binaries into var/tools."""
from __future__ import annotations

import hashlib
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from storyvision.adapters.crawlers.tools import TOOLS  # noqa: E402


def main() -> int:
    target_dir = ROOT / "var" / "tools"
    target_dir.mkdir(parents=True, exist_ok=True)
    ok = True
    for name, spec in TOOLS.items():
        target = target_dir / spec["binary"]
        if target.is_file() and target.stat().st_size > 1_000_000:
            print(f"[skip] {spec['title']} 已存在：{target}")
            continue
        print(f"[get ] {spec['title']} {spec['version']} ...")
        tmp = Path(tempfile.mkdtemp(prefix="sv-crawler-"))
        archive = tmp / "tool.tar.gz"
        try:
            digest = hashlib.sha256()
            with requests.get(spec["url"], stream=True, timeout=(10, 180)) as r:
                r.raise_for_status()
                with archive.open("wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        digest.update(chunk)
                        fh.write(chunk)
            if digest.hexdigest() != spec["sha256"]:
                print(f"[fail] {spec['title']} sha256 mismatch: {digest.hexdigest()}")
                ok = False
                continue
            with tarfile.open(archive, "r:gz") as tar:
                member = next(m for m in tar.getmembers()
                              if m.isfile() and Path(m.name).name == spec["binary"])
                member.name = spec["binary"]
                tar.extract(member, path=target_dir)
            target.chmod(0o755)
            print(f"[ok  ] {target}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
