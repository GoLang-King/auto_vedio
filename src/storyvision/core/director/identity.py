"""角色视觉档案与 refmod 身份锚点。

跨镜头脸部一致性的两级手段：

1. **--ref <cast.png>:prompt**（默认，0 额外显存）
   定妆图只进提示词编码器，模型看到"这个人长什么样"的语义描述。
   实测能守住服装/轮廓/发型，脸部细节会漂。

2. **--refmod <name>**（tela 0.5.21 原生角色修饰器）
   `tela refmod` 把定妆图编码成一份 156KB 的可复用修饰器，
   渲染时叠加到每个镜头，复用的是同一份身份特征向量。
   这是脸部一致性的主力手段，代价是每次渲染多一份 refmod 张量。

本模块只负责"档案"和"修饰器构建"，不碰渲染参数；渲染参数在
`plugins/vision_tela.py` 里拼。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class CharacterSheet:
    """一个角色的完整视觉档案（跨镜头唯一事实来源）。"""

    character_id: str
    name: str
    cast_image: str = ""          # 定妆图路径
    refmod: str = ""              # ~/.tela/models/refmods/<name>.safetensors
    refmod_name: str = ""
    refmod_status: str = "none"   # none / building / ready / failed
    refmod_error: str = ""
    appearance: str = ""
    costume: str = ""
    hair: str = ""
    forbidden: list[str] = field(default_factory=list)
    shots: list[str] = field(default_factory=list)   # 使用该角色的镜头
    build_ms: float = 0.0
    created_at: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def refmods_dir() -> Path:
    root = Path(os.environ.get("TELA_MODELS") or (Path.home() / ".tela" / "models"))
    return root / "refmods"


def build_refmod(
    cast_image: Path,
    name: str,
    *,
    tela_bin: str = "",
    concept: str = "character",
    retention: float = 0.9,
    timeout_s: int = 300,
) -> tuple[Path | None, str, float]:
    """把定妆图编译成角色修饰器。返回 (路径, 错误, 耗时ms)。

    已存在则直接复用——refmod 是确定性的，重复构建只是白烧 CPU。
    """
    dst = refmods_dir() / f"{name}.safetensors"
    if dst.exists() and dst.stat().st_size > 10_000:
        return dst, "", 0.0

    bin_path = tela_bin or os.environ.get("STORYVISION_TELA_BIN") or str(
        Path.home() / ".local" / "bin" / "tela"
    )
    if not Path(bin_path).exists():
        return None, f"tela 不可执行: {bin_path}", 0.0

    env = os.environ.copy()
    lib = str(Path.home() / ".local" / "lib" / "tela" / "lib")
    if Path(lib).is_dir():
        env["LD_LIBRARY_PATH"] = lib + ":" + env.get("LD_LIBRARY_PATH", "")

    refmods_dir().mkdir(parents=True, exist_ok=True)
    cmd = [
        bin_path, "refmod",
        "--ref", str(cast_image),
        "-o", name,
        "--name", name,
        "--concept", concept,
        "--retention", f"{retention:.2f}",
    ]
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                           timeout=timeout_s, env=env)
    except subprocess.TimeoutExpired:
        return None, f"refmod 构建超时 {timeout_s}s", (time.monotonic() - t0) * 1000
    ms = (time.monotonic() - t0) * 1000
    if p.returncode != 0 or not dst.exists():
        return None, ((p.stderr or p.stdout or "")[-1200:] or f"rc={p.returncode}"), ms
    return dst, "", ms


class IdentityRegistry:
    """角色视觉档案库：定妆图 → refmod → 每个镜头按 character_id 取用。"""

    def __init__(self, workdir: Path, *, retention: float = 0.9):
        self.workdir = Path(workdir)
        self.path = self.workdir / "characters" / "identity.json"
        self.retention = retention
        self.sheets: dict[str, CharacterSheet] = {}
        self.notes: list[str] = []

    # ---------- 持久化 ----------

    def load(self) -> "IdentityRegistry":
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                for d in data.get("sheets", []):
                    s = CharacterSheet(**d)
                    self.sheets[s.character_id] = s
            except Exception:
                pass
        return self

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(
            {"sheets": [s.to_dict() for s in self.sheets.values()],
             "notes": self.notes},
            ensure_ascii=False, indent=2,
        ), encoding="utf-8")
        return self.path

    # ---------- 档案 ----------

    def sync(self, characters, shots) -> None:
        """用导演圣经刷新档案：新增角色、登记每角色出场的镜头。"""
        for c in characters:
            s = self.sheets.get(c.id) or CharacterSheet(character_id=c.id, name=c.name)
            s.name = c.name
            s.appearance = c.appearance
            s.costume = c.costume
            s.hair = c.hair
            s.forbidden = list(c.forbidden)
            s.cast_image = c.ref_image or s.cast_image
            self.sheets[c.id] = s
        for cid, s in self.sheets.items():
            s.shots = [sh.shot_id for sh in shots if cid in sh.characters]

    def ensure_refmods(self, *, tela_bin: str = "", only: list[str] | None = None, namespace: str = "") -> None:
        """为每个有定妆图的角色构建 refmod；失败记录原因，不阻断主链路。"""
        ns = (namespace or self.workdir.name or "default").replace("/", "_")
        for cid, s in self.sheets.items():
            if only and cid not in only:
                continue
            if s.refmod_status == "ready" and s.refmod and Path(s.refmod).exists():
                continue
            if not s.cast_image or not Path(s.cast_image).exists():
                s.refmod_status = "failed"
                s.refmod_error = "缺少定妆图"
                continue
            name = f"sv_{ns}_{s.character_id}".replace("/", "_")
            s.refmod_status = "building"
            path, err, ms = build_refmod(
                Path(s.cast_image), name, tela_bin=tela_bin,
                retention=self.retention,
            )
            s.build_ms = round(ms, 1)
            if path:
                s.refmod = str(path)
                s.refmod_name = name
                s.refmod_status = "ready"
                s.created_at = time.time()
            else:
                s.refmod_status = "failed"
                s.refmod_error = err[:800]
                self.notes.append(f"{cid} refmod 构建失败：{err[:200]}")

    def refmod_for(self, character_id: str) -> str:
        s = self.sheets.get(character_id)
        if s and s.refmod_status == "ready" and s.refmod and Path(s.refmod).exists():
            return s.refmod_name
        return ""

    def cast_image(self, character_id: str) -> Path | None:
        s = self.sheets.get(character_id)
        if s and s.cast_image and Path(s.cast_image).exists():
            return Path(s.cast_image)
        return None

    def summary(self) -> dict:
        return {
            "characters": [
                {
                    "id": s.character_id, "name": s.name,
                    "cast_image": s.cast_image, "refmod": s.refmod_name,
                    "refmod_status": s.refmod_status, "shots": s.shots,
                    "build_ms": s.build_ms, "error": s.refmod_error,
                }
                for s in self.sheets.values()
            ],
            "notes": self.notes,
        }
