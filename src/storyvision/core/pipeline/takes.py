"""镜头/资产候选版本（takes）：返工前先归档，支持并排对照与无推理恢复。

借鉴 Jellyfish / waoowaoo「编辑保留旧版、候选与已确认分开」的做法：
- 单镜重做关键帧/视频、重做角色定妆或场景图之前，把当前已确认产物连同
  种子、提示词与 clip 指纹快照到 ``takes/<target>/<take_id>/``；
- 恢复某个旧版本时，先把当前版本也归档（恢复可逆），再把文件、提示词、
  种子与 clip 指纹一起放回去，使导出阶段 100% 命中缓存，不再占用 GPU。
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import time
from uuid import uuid4

MAX_TAKES = 8
_TARGET = re.compile(r"^(shot|character|scene)-[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_TAKE = re.compile(r"^t\d{13}-[a-f0-9]{6}$")


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text("utf-8"))
    except Exception:
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)


def file_sha(path: Path) -> str:
    out = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            out.update(chunk)
    return out.hexdigest()


def target_name(kind: str, ident: str) -> str:
    name = f"{kind}-{ident}"
    if not _TARGET.fullmatch(name):
        raise ValueError("版本目标无效")
    return name


def _files_for(wd: Path, kind: str, ident: str) -> dict[str, Path]:
    if kind == "shot":
        return {"keyframe": wd / "keyframes" / f"{ident}.png",
                "clip": wd / "generated_clips" / f"{ident}.mp4"}
    if kind == "character":
        return {"image": wd / "characters" / f"{ident}.png"}
    if kind == "scene":
        return {"image": wd / "scenes" / f"{ident}.png"}
    raise ValueError("版本目标无效")


def _bible(wd: Path) -> dict:
    return _read(wd / "input/approved.json") or (_read(wd / "input/plan.json").get("bible") or {})


def archive(wd: Path, kind: str, ident: str, *, reason: str) -> dict | None:
    """归档当前已确认产物；没有任何产物时返回 None。"""
    wd = wd.resolve()
    name = target_name(kind, ident)
    present = {role: path for role, path in _files_for(wd, kind, ident).items() if path.is_file()}
    if not present:
        return None
    seeds = (_read(wd / "input/studio.json").get("shot_seeds") or {})
    bible = _bible(wd)
    meta: dict = {"reason": reason, "kind": kind, "target": ident, "created": time.time(), "files": {}}
    for role, path in present.items():
        meta["files"][role] = {"name": path.name, "sha256": file_sha(path), "bytes": path.stat().st_size}
    if kind == "shot":
        shot = next((s for s in bible.get("shots", []) if s.get("shot_id") == ident), {})
        meta["image_prompt"] = shot.get("image_prompt", "")
        meta["video_prompt"] = shot.get("video_prompt", "")
        meta["seeds"] = {k: seeds[k] for k in (f"keyframe:{ident}", f"clip:{ident}", ident) if k in seeds}
        if "clip" in present:
            src = _read(wd / "logs/clip_sources.json").get(ident)
            if src:
                meta["clip_source"] = src
    else:
        pool = bible.get("characters" if kind == "character" else "scenes", [])
        meta["profile"] = next((x for x in pool if x.get("id") == ident), {})
        meta["seeds"] = {k: seeds[k] for k in (f"{kind}:{ident}",) if k in seeds}
    # 同一份产物重复归档没有意义（例如连续点击两次重做但第一次失败）。
    for old in list_takes(wd, kind, ident):
        if {r: f["sha256"] for r, f in old["files"].items()} == {r: f["sha256"] for r, f in meta["files"].items()}:
            return old
    take_id = f"t{int(time.time() * 1000):013d}-{uuid4().hex[:6]}"
    folder = wd / "takes" / name / take_id
    folder.mkdir(parents=True, exist_ok=False)
    for role, path in present.items():
        shutil.copy2(path, folder / path.name)
    meta["take_id"] = take_id
    _write(folder / "take.json", meta)
    takes = sorted((wd / "takes" / name).iterdir(), key=lambda p: p.name)
    for stale in takes[:-MAX_TAKES]:
        shutil.rmtree(stale, ignore_errors=True)
    return meta


def list_takes(wd: Path, kind: str, ident: str) -> list[dict]:
    root = wd.resolve() / "takes" / target_name(kind, ident)
    if not root.is_dir():
        return []
    rows = []
    for folder in sorted(root.iterdir(), key=lambda p: p.name, reverse=True):
        meta = _read(folder / "take.json")
        if _TAKE.fullmatch(folder.name) and meta.get("files"):
            meta["take_id"] = folder.name
            meta["urls"] = {role: f"takes/{root.name}/{folder.name}/{f['name']}" for role, f in meta["files"].items()}
            rows.append(meta)
    return rows


def all_takes(wd: Path) -> dict[str, list[dict]]:
    root = wd.resolve() / "takes"
    out: dict[str, list[dict]] = {}
    if not root.is_dir():
        return out
    for folder in sorted(root.iterdir()):
        if not _TARGET.fullmatch(folder.name):
            continue
        kind, ident = folder.name.split("-", 1)
        rows = list_takes(wd, kind, ident)
        if rows:
            out[folder.name] = rows
    return out


def restore(wd: Path, kind: str, ident: str, take_id: str) -> dict:
    """把旧版本放回已确认位置（当前版本先归档），返回恢复后的提示与下一步状态。"""
    wd = wd.resolve()
    if not _TAKE.fullmatch(take_id):
        raise ValueError("版本不存在")
    name = target_name(kind, ident)
    folder = wd / "takes" / name / take_id
    meta = _read(folder / "take.json")
    if not meta.get("files"):
        raise ValueError("版本不存在")
    for role, info in meta["files"].items():
        src = folder / info["name"]
        if not src.is_file() or file_sha(src) != info["sha256"]:
            raise ValueError(f"版本文件已损坏：{info['name']}")
    archive(wd, kind, ident, reason="恢复前自动归档")
    from storyvision.core.taskstore import TaskStore

    targets = _files_for(wd, kind, ident)
    studio_cfg_path = wd / "input/studio.json"
    cfg = _read(studio_cfg_path)
    seeds = {str(k): int(v) for k, v in (cfg.get("shot_seeds") or {}).items()}
    ts = TaskStore(wd / "tasks.db")
    try:
        with ts.conn:
            if kind == "shot":
                for role in ("keyframe", "clip"):
                    dest = targets[role]
                    info = meta["files"].get(role)
                    if info:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(folder / info["name"], dest)
                    elif role == "clip":
                        # 该版本只有关键帧：旧视频已不对应这张首帧，必须作废。
                        dest.unlink(missing_ok=True)
                        ts.conn.execute("DELETE FROM tasks WHERE task_id=? AND stage='clip' AND shot_id=?",
                                        (wd.name, ident))
                for key in (f"keyframe:{ident}", f"clip:{ident}"):
                    seeds.pop(key, None)
                seeds.update({str(k): int(v) for k, v in (meta.get("seeds") or {}).items()})
                for path in (wd / "input/approved.json", wd / "input/bible.json"):
                    bible = _read(path)
                    for shot in bible.get("shots", []):
                        if shot.get("shot_id") == ident:
                            if meta.get("image_prompt"):
                                shot["image_prompt"] = meta["image_prompt"]
                            if meta.get("video_prompt"):
                                shot["video_prompt"] = meta["video_prompt"]
                    if bible:
                        _write(path, bible)
                sources_path = wd / "logs/clip_sources.json"
                sources = _read(sources_path)
                if meta.get("clip_source") and "clip" in meta["files"]:
                    sources[ident] = meta["clip_source"]
                elif "clip" not in meta["files"]:
                    sources.pop(ident, None)
                if sources or sources_path.is_file():
                    _write(sources_path, sources)
                _mark_done(ts, wd.name, "keyframe", ident, targets["keyframe"])
                if "clip" in meta["files"]:
                    _mark_done(ts, wd.name, "clip", ident, targets["clip"])
            else:
                dest = targets["image"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(folder / meta["files"]["image"]["name"], dest)
                seeds.pop(f"{kind}:{ident}", None)
                seeds.update({str(k): int(v) for k, v in (meta.get("seeds") or {}).items()})
                profile = meta.get("profile") or {}
                for path in (wd / "input/approved.json", wd / "input/bible.json"):
                    bible = _read(path)
                    pool = bible.get("characters" if kind == "character" else "scenes", [])
                    for row in pool:
                        if row.get("id") == ident and profile:
                            row.update({k: v for k, v in profile.items() if k not in {"id", "ref_image"}})
                    if bible:
                        _write(path, bible)
                _mark_done(ts, wd.name, kind, ident, dest)
    finally:
        ts.close()
    cfg["shot_seeds"] = seeds
    _write(studio_cfg_path, cfg)
    return {"kind": kind, "target": ident, "take_id": take_id,
            "restored": sorted(meta["files"]), "needs_clip": kind == "shot" and "clip" not in meta["files"]}


def _mark_done(ts, task_id: str, stage: str, shot_id: str, output: Path) -> None:
    ts.conn.execute("DELETE FROM tasks WHERE task_id=? AND stage=? AND shot_id=?", (task_id, stage, shot_id))
    ts.start(task_id, stage, shot_id)
    ts.done(task_id, stage, shot_id, output=str(output), elapsed=0.0)


def asset_impact(wd: Path, bible: dict | None) -> dict:
    """计算角色/场景资产与镜头的双向引用关系，以及参考图变更后哪些镜头已过期。

    借鉴 Toonflow / 火宝短剧：
    - 正向：改了某个角色或场景，会影响哪些镜头（以及其中哪些镜头的现有关键帧已过期）；
    - 反向：每个镜头具体引用了哪些角色与场景资产、是否落后于最新定妆/场景图。
    """
    wd = wd.resolve()
    bible = bible or {}
    chars = bible.get("characters") or []
    scenes = bible.get("scenes") or []
    shots = bible.get("shots") or []
    kf_refs = _read(wd / "logs/keyframe_refs.json")

    def current_sha(rel: str) -> str | None:
        p = wd / rel
        return file_sha(p) if p.is_file() else None

    char_sha = {c["id"]: current_sha(f"characters/{c['id']}.png") for c in chars if c.get("id")}
    scene_sha = {s["id"]: current_sha(f"scenes/{s['id']}.png") for s in scenes if s.get("id")}

    shot_map: dict[str, dict] = {}
    char_shots: dict[str, list[str]] = {c["id"]: [] for c in chars if c.get("id")}
    scene_shots: dict[str, list[str]] = {s["id"]: [] for s in scenes if s.get("id")}
    char_stale: dict[str, list[str]] = {c["id"]: [] for c in chars if c.get("id")}
    scene_stale: dict[str, list[str]] = {s["id"]: [] for s in scenes if s.get("id")}

    for shot in shots:
        sid = shot.get("shot_id", "")
        if not sid:
            continue
        cids = [cid for cid in (shot.get("characters") or []) if cid in char_shots]
        scid = shot.get("scene_id") or ""
        if scid not in scene_shots:
            scid = ""
        kf_exists = (wd / "keyframes" / f"{sid}.png").is_file()
        recorded = (kf_refs.get(sid) or {}).get("refs") or {}
        stale_reasons: list[dict] = []
        for cid in cids:
            char_shots[cid].append(sid)
            rel = f"characters/{cid}.png"
            cur = char_sha.get(cid)
            if kf_exists and cur and recorded and recorded.get(rel) != cur:
                char_stale[cid].append(sid)
                stale_reasons.append({"kind": "character", "id": cid, "reason": "角色定妆已更新"})
        if scid:
            scene_shots[scid].append(sid)
            rel = f"scenes/{scid}.png"
            cur = scene_sha.get(scid)
            if kf_exists and cur and recorded and recorded.get(rel) != cur:
                scene_stale[scid].append(sid)
                stale_reasons.append({"kind": "scene", "id": scid, "reason": "场景概念图已更新"})
        shot_map[sid] = {
            "shot_id": sid,
            "characters": cids,
            "scene_id": scid,
            "stale": bool(stale_reasons),
            "stale_reasons": stale_reasons,
            "used_refs": sorted(recorded.keys()),
        }

    char_rows = []
    for c in chars:
        cid = c.get("id", "")
        if not cid:
            continue
        rel = f"characters/{cid}.png"
        char_rows.append({
            "kind": "character",
            "id": cid,
            "name": c.get("name") or cid,
            "summary": "；".join(x for x in (c.get("appearance"), c.get("hair"), c.get("costume")) if x),
            "image": rel if char_sha.get(cid) else None,
            "shots": char_shots.get(cid, []),
            "stale_shots": char_stale.get(cid, []),
        })
    scene_rows = []
    for s in scenes:
        scid = s.get("id", "")
        if not scid:
            continue
        rel = f"scenes/{scid}.png"
        scene_rows.append({
            "kind": "scene",
            "id": scid,
            "name": s.get("name") or scid,
            "summary": "；".join(x for x in (s.get("time"), s.get("description"), s.get("lighting"), s.get("palette")) if x),
            "image": rel if scene_sha.get(scid) else None,
            "shots": scene_shots.get(scid, []),
            "stale_shots": scene_stale.get(scid, []),
        })
    all_stale = sorted({sid for row in shot_map.values() if row["stale"] for sid in (row["shot_id"],)})
    return {
        "characters": char_rows,
        "scenes": scene_rows,
        "shots": shot_map,
        "stale_shots": all_stale,
    }

