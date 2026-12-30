#!/usr/bin/env python3
"""Validate the StoryVision evidence package. This is NOT a visual/audio quality score.

Usage: python3 scripts/check_evidence.py /path/to/docs/v16/evidence.json
Paths in the manifest are relative to the manifest's parent. Bundle only redacted,
authorized copies under that directory. No upload and no external dependencies.
Exit codes: 0 = structurally complete, 1 = invalid evidence, 2 = incomplete results.
"""
from pathlib import Path
from collections import defaultdict
import hashlib
import json
import re
import sys

IDS = {f"{n:02d}" for n in range(1, 12)}
STATES = {"通过", "部分通过", "失败", "阻塞", "未测"}
KINDS = {"screenshot", "video", "audio", "trace", "data"}
PRIOR = {"8ea592e66635e35aa348fc2db5c69d7c64df902d1dddc96ee9dd18ad7d1fd9e4",
         "6eea35ef2e2a0c506dee3c8086df6e24c5b51aa9278014386d854053d859c173"}
REQUIRED = {"01":{"video","data"}, "02":{"video","data"}, "03":{"audio"},
            "04":{"data"}, "05":{"data"}, "06":{"data"}, "07":{"trace","video"},
            "08":{"data"}, "09":{"trace"}, "10":{"trace"}, "11":{"trace","video"}}

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def plausible(kind, header):
    if kind == "screenshot":
        return (header.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")) or
                (header[:4] == b"RIFF" and header[8:12] == b"WEBP"))
    if kind == "video":
        return header[4:8] == b"ftyp" or header.startswith(b"\x1aE\xdf\xa3")
    if kind == "audio":
        return (header[4:8] == b"ftyp" or header.startswith((b"ID3", b"fLaC", b"OggS")) or
                (header[:4] == b"RIFF" and header[8:12] == b"WAVE") or
                (len(header)>1 and header[0]==255 and header[1]&224==224))
    return True

def check(src):
    root = src.resolve().parent
    doc = json.loads(src.read_text(encoding="utf-8"))
    errors, pending, seen = [], [], set()
    if not re.fullmatch("[a-f0-9]{40}", str(doc.get("commit", ""))):
        errors.append("commit 应为已测试的 40 位提交哈希")
    if not str(doc.get("run_id") or "").strip():
        errors.append("缺少 run_id")
    groups = defaultdict(set)
    hashes, unique = {}, defaultdict(set)
    for row in doc["items"]:
        i = str(row.get("id", ""))
        if i in seen or i not in IDS:
            errors.append(f"{i} 条目重复或编号无效")
        seen.add(i)
        status = row.get("status")
        if status not in STATES:
            errors.append(f"{i} 状态非法")
        if status != "通过":
            pending.append(i)
        if not str(row.get("actual") or "").strip():
            errors.append(f"{i} 缺少实际结果或阻塞原因")
        kinds = set()
        for f in row.get("files", []):
            kind, rel = f.get("kind"), f.get("path")
            if kind not in KINDS or not isinstance(rel,str) or not rel or Path(rel).is_absolute():
                errors.append(f"{i} 不支持的文件类型或路径")
                continue
            p = (root / rel).resolve()
            if root not in p.parents or not p.is_file() or p.stat().st_size == 0:
                errors.append(f"{i} 缺失、为空或越界 {rel}")
                continue
            if p not in hashes:
                hashes[p] = digest(p)
            sha = hashes[p]
            if sha != f.get("sha256"):
                errors.append(f"{i} SHA-256 不符 {rel}")
                continue
            with p.open("rb") as stream:
                if not plausible(kind,stream.read(32)):
                    errors.append(f"{i} 媒体文件头不匹配 {rel}")
                    continue
            kinds.add(kind)
            unique[(i,kind)].add(sha)
            if kind == "screenshot":
                if sha in PRIOR:
                    errors.append(f"{i} 不能把已知 V15.2 基线当新版证据")
                if not all(str(f.get(k) or "").strip() for k in ("route","at","project")):
                    errors.append(f"{i} 截图缺少 route/at/project")
                groups[sha].add(i)
        if status=="通过":
            miss=({"screenshot"} | REQUIRED.get(i,set()))-kinds
            if miss:
                errors.append(f"{i} 缺少 {sorted(miss)}")
            if i in ("02","11") and len(unique[(i,"video")])<2:
                errors.append(f"{i} 两个系列需要不同视频")
            if i=="07" and len(unique[(i,"screenshot")])<6:
                errors.append("07 六个入口与来源组合须各有截图")
    if IDS-seen:
        errors.append("缺项 "+str(sorted(IDS-seen)))
    for i in seen:
        shots=unique[(i,"screenshot")]
        if shots and all(len(groups[h])>1 for h in shots):
            errors.append(f"{i} 所有截图都与其他项重复，缺独立实证")
    for msg in errors:
        print("ERROR",msg)
    print(f"已索引 {len(seen & IDS)}/11 项，{len(hashes)} 个路径，{len(groups)} 张不同截图。")
    if pending:
        print("尚未通过", ", ".join(sorted(pending)))
    print("仅核对索引、文件和哈希。无法证明截图真实性、声音质量或验收结论。")
    return 1 if errors else (2 if pending else 0)

if __name__ == "__main__":
    if len(sys.argv)!=2:
        sys.exit("用法 python3 check_evidence.py /path/to/evidence.json")
    try:
        sys.exit(check(Path(sys.argv[1])))
    except (OSError,KeyError,ValueError,AttributeError,TypeError) as exc:
        print("ERROR",str(exc))
        sys.exit(1)
