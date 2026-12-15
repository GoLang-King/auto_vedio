"""角色一致性对比实验：同一角色 × 两个场景 × 两种参考模式。

对比的四组：
- prompt  ：`--ref <定妆图>:prompt`（只进提示词编码器）
- refmod  ：`--refmod <name>` + `--ref:prompt`（原生角色修饰器）

输出：
- `artifacts/final_acceptance/consistency/<mode>/<scene>.png`
- 每个模式一张并排对照图（scene A | scene B）
- `consistency_report.json`：耗时、峰值显存、命令、seed

不做"人脸相似度打分"这种没有模型支撑的伪指标；结论由并排图 + 真实参数
（显存/耗时/是否复用同一份身份向量）给出，人工目视判定写在报告里。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from storyvision.core.backends.image_base import ImageRequest  # noqa: E402
from storyvision.core.director.identity import IdentityRegistry  # noqa: E402
from storyvision.plugins import autoload_plugins, registry  # noqa: E402

ROOT = Path("artifacts/final_acceptance")
RUN = ROOT / "run"
OUT = ROOT / "consistency"


def _hstack(paths: list[Path], out: Path, label_h: int = 28) -> None:
    """并排拼图（高度归一），便于一眼比较。"""
    args: list[str] = []
    for p in paths:
        args += ["-i", str(p)]
    n = len(paths)
    filt = "".join(f"[{i}:v]scale=-2:900,setsar=1[v{i}];" for i in range(n))
    stack = "".join(f"[v{i}]" for i in range(n))
    filt += f"{stack}hstack=inputs={n}[out]"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *args, "-filter_complex", filt,
         "-map", "[out]", "-q:v", "2", str(out)],
        check=True, capture_output=True,
    )


def main() -> None:
    autoload_plugins()
    ident = IdentityRegistry(RUN).load()
    if not ident.sheets:
        raise SystemExit("没有角色档案，先跑一次 E2E 生产")

    # 选出场最多、有 refmod 的角色
    target = max(ident.sheets.values(), key=lambda s: len(s.shots))
    cast = ident.cast_image(target.character_id)
    refmod = ident.refmod_for(target.character_id)
    if not cast:
        raise SystemExit(f"{target.character_id} 缺定妆图")

    bible = json.loads((RUN / "input" / "bible.json").read_text(encoding="utf-8"))
    scenes = bible.get("scenes", [])[:2]
    if len(scenes) < 2:
        raise SystemExit("场景不足两个，无法做跨场景对比")

    img = registry.get("image_backend", "tela")()
    res: dict = {
        "character": {
            "id": target.character_id, "name": target.name,
            "cast_image": str(cast), "refmod": refmod,
            "appearance": target.appearance, "costume": target.costume,
        },
        "scenes": [{"id": s["id"], "name": s.get("name", "")} for s in scenes],
        "runs": [],
    }

    for mode in ("prompt", "refmod"):
        d = OUT / mode
        d.mkdir(parents=True, exist_ok=True)
        made: list[Path] = []
        for sc in scenes:
            prompt = (
                f"{target.name}, {target.appearance}, {target.costume}, {target.hair}, "
                f"standing in {sc.get('name','')}, {sc.get('lighting','soft light')}, "
                f"{sc.get('description','')}, medium shot, 35mm film still, "
                f"natural grain, muted teal and amber grade"
            )
            req = ImageRequest(
                prompt=prompt,
                negative=", ".join(target.forbidden) or "blurry, low quality",
                kind="keyframe", label=sc["id"],
                refs=[cast] if mode in ("prompt", "refmod") else [],
                ref_mode="prompt",
                width=480, height=864,
                seed=20261215,
                steps=6,
                extra=(
                    {"refmods": [refmod], "refmod_strength": 0.8}
                    if mode == "refmod" and refmod else {}
                ),
            )
            r = img.generate(req, d)
            if r.error or not r.path:
                res["runs"].append({"mode": mode, "scene": sc["id"], "error": r.error})
                continue
            made.append(r.path)
            res["runs"].append({
                "mode": mode, "scene": sc["id"], "path": str(r.path),
                "elapsed_s": round(r.elapsed_s, 2),
                "peak_vram_gib": round((r.peak_vram_mb or 0) / 1024, 2),
                "refmods": req.extra.get("refmods", []),
                "cmd": r.meta.get("cmd", ""),
            })
        if len(made) >= 2:
            _hstack(made, OUT / f"compare_{mode}.jpg")

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "consistency_report.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2)[:2500])


if __name__ == "__main__":
    main()
