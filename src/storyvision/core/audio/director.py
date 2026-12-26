"""Audio Director：把 `Shot.audio` 真正消费掉，产出分轨混音。

四轨结构（与广播剧/短片混音惯例一致）：

| 轨 | 内容 | 来源 |
|---|---|---|
| Dialogue / Narration | 台词与旁白 | TTS（已有） |
| Ambience | 环境音 | 连续场景底音；原生音默认禁入 |
| SFX | 动作拟音 | `Shot.audio` 关键词 → 程序合成 |
| BGM | 配乐 | 用户指定文件 → 否则程序合成，且必须标注 |

三条不可妥协的规则：
1. 底噪不是配乐。棕噪声只能作为 Ambience 的低电平衬底，不能替代 BGM。
2. 程序合成的音乐/拟音必须带 `source=synth` 标记，混音报告里逐条列出，
   不允许冒充授权素材。
3. 人声永远清晰：BGM/SFX/Ambience 全部走侧链压低（ducking），
   人声出现时至少让出 9dB。
"""

from __future__ import annotations

import json
import math
import subprocess
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from storyvision.core.audio import synth

SR = synth.SR


# ---------------------------------------------------------------- 计划


@dataclass
class ShotTiming:
    """镜头在全局时间轴上的位置与音频需求。"""

    shot_id: str
    start: float
    dur: float
    emotion: str = ""
    audio_text: str = ""
    transition_in: str = "cut"
    clip: Path | None = None
    ambience_group: str = ""


@dataclass
class MusicSegment:
    index: int
    start: float
    end: float
    emotion: str
    mood: str
    source: str          # user:<path> / synth:<mood>
    synth: bool
    gain_db: float


@dataclass
class SfxCue:
    shot_id: str
    start: float
    dur: float
    recipe: str
    keyword: str
    synth: bool = True
    source: str = ""


@dataclass
class AmbienceCue:
    shot_id: str
    start: float
    dur: float
    source: str          # h3_native / synth:<recipe> / none
    synth: bool
    level_db: float = -26.0
    group: str = ""


@dataclass
class AudioPlan:
    duration: float = 0.0
    music: list[MusicSegment] = field(default_factory=list)
    sfx: list[SfxCue] = field(default_factory=list)
    ambience: list[AmbienceCue] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "duration": round(self.duration, 3),
            "music": [m.__dict__ for m in self.music],
            "sfx": [s.__dict__ for s in self.sfx],
            "ambience": [a.__dict__ for a in self.ambience],
            "notes": self.notes,
        }

    def clamp(self, total: float) -> None:
        """把计划裁到成片实际时长。

        转场会吃掉每镜交界处的时间，镜头卡时长相加会大于成片长度；
        不裁的话音轨比视频长，mux 时 `-shortest` 会砍掉尾巴。
        """
        total = round(max(0.1, total), 3)
        self.duration = total
        for m in self.music:
            m.end = min(m.end, total)
        for a in self.ambience:
            a.dur = max(0.2, min(a.dur, round(total - a.start, 3)))
        for s in self.sfx:
            s.dur = max(0.2, min(s.dur, round(total - s.start, 3)))


# ---------------------------------------------------------------- 工具


def _db(x: float) -> float:
    return 20.0 * math.log10(max(1e-9, x))


def _rms(a: np.ndarray) -> float:
    if a.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(a))))


def _peak_db(a: np.ndarray) -> float:
    return _db(float(np.max(np.abs(a))) if a.size else 0.0)


def _to_stereo(a: np.ndarray, n: int) -> np.ndarray:
    """把任意长度/声道裁补到 (n, 2)。"""
    if a.ndim == 1:
        a = np.stack([a, a], axis=1)
    if len(a) >= n:
        return a[:n]
    pad = np.zeros((n - len(a), 2))
    return np.vstack([a, pad])


def _to_rms(bus: np.ndarray, target_db: float) -> np.ndarray:
    """把整条总线拉到目标 RMS。

    为什么按 RMS 而不按峰值：合成床的动态结构差异很大（稀疏的拨弦 vs
    密集的噪声），按峰值归一会出现"配乐时大时小"。按 RMS 归一后，
    再叠加 ducking，人声与伴奏的比例才稳定。
    """
    cur = _rms(bus)
    if cur <= 1e-7:
        return bus
    gain = 10 ** (target_db / 20.0) / cur
    out = bus * gain
    peak = float(np.max(np.abs(out)))
    if peak > 0.95:  # 防止归一后削波，回退到按峰值压
        out *= 0.95 / peak
    return out


def _to_peak(bus: np.ndarray, target_db: float) -> np.ndarray:
    peak = float(np.max(np.abs(bus))) if bus.size else 0.0
    if peak <= 1e-7:
        return bus
    return bus * (10 ** (target_db / 20.0) / peak)


def _resample(a: np.ndarray, src_sr: int) -> np.ndarray:
    if src_sr == SR or a.size == 0:
        return a
    n_out = int(round(len(a) * SR / src_sr))
    idx = np.linspace(0, len(a) - 1, n_out)
    left = np.interp(idx, np.arange(len(a)), a[:, 0])
    right = np.interp(idx, np.arange(len(a)), a[:, 1])
    return np.stack([left, right], axis=1)


def extract_audio(clip: Path, out: Path) -> Path | None:
    """抽出片段内嵌音轨（H3 原生音频）。无音轨返回 None。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(clip), "-vn",
         "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s16le", str(out)],
        capture_output=True, text=True, errors="replace",
    )
    if p.returncode != 0 or not out.exists() or out.stat().st_size < 1000:
        return None
    return out


def _read_any(path: Path) -> tuple[np.ndarray, int]:
    """读 wav；非 wav（mp3/m4a/flac）先用 ffmpeg 转一份临时 wav。"""
    if path.suffix.lower() == ".wav":
        return synth.read_wav(path)
    tmp = path.with_suffix(".decoded.wav")
    if not tmp.exists():
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-ac", "2",
             "-ar", str(SR), "-c:a", "pcm_s16le", str(tmp)],
            capture_output=True, text=True, errors="replace",
        )
    if not tmp.exists():
        raise RuntimeError(f"无法解码音频 {path}")
    return synth.read_wav(tmp)


# ---------------------------------------------------------------- 导演


class AudioDirector:
    """音频总导演：情绪 → 配乐，动作 → 拟音，场景 → 环境音，人声 → 优先。"""

    def __init__(
        self,
        workdir: Path,
        *,
        bgm_path: str | Path = "",
        music_dir: str | Path = "",
        music_rms_db: float = -30.0,
        ambience_rms_db: float = -38.0,
        sfx_peak_db: float = -14.0,
        duck_db: float = -9.0,
        allow_synth_music: bool = True,
        allow_native_audio: bool = False,
    ):
        self.workdir = Path(workdir)
        self.bgm_path = Path(bgm_path) if bgm_path else None
        self.music_dir = Path(music_dir) if music_dir else None
        self.music_rms_db = music_rms_db
        self.ambience_rms_db = ambience_rms_db
        self.sfx_peak_db = sfx_peak_db
        self.duck_db = duck_db
        self.allow_synth_music = allow_synth_music
        self.allow_native_audio = allow_native_audio

    # -------- 素材选择 --------

    def _pick_user_music(self, mood: str, seg_index: int) -> Path | None:
        """用户素材优先：先按情绪名找，再退回目录/单文件。"""
        if self.music_dir and self.music_dir.is_dir():
            for ext in (".mp3", ".m4a", ".wav", ".flac", ".ogg"):
                exact = self.music_dir / f"{mood}{ext}"
                if exact.exists():
                    return exact
            cands = sorted(p for p in self.music_dir.iterdir()
                           if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".flac", ".ogg"))
            if cands:
                return cands[seg_index % len(cands)]
        if self.bgm_path and self.bgm_path.is_file():
            return self.bgm_path
        return None

    # -------- 计划 --------

    @staticmethod
    def _dump(path: Path, arr: np.ndarray) -> None:
        """把分轨素材落盘，供交付包单独试听。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        synth.write_wav(path, arr)

    def prepare_ambience(self, timings: list[ShotTiming]) -> dict[str, str]:
        """抽取 H3 原生音轨作为环境音；静音轨直接丢弃，交给程序合成兜底。"""
        if not self.allow_native_audio:
            return {}
        out_dir = self.workdir / "audio" / "ambience"
        out_dir.mkdir(parents=True, exist_ok=True)
        result: dict[str, str] = {}
        for t in timings:
            if not t.clip or not Path(t.clip).exists():
                continue
            dst = out_dir / f"{t.shot_id}.wav"
            if not dst.exists():
                if extract_audio(Path(t.clip), dst) is None:
                    continue
            try:
                arr, _ = synth.read_wav(dst)
            except Exception:
                continue
            level = _db(_rms(arr))
            if level < -45.0:
                # H3 有时出静音轨，不能当成环境音交付
                dst.unlink(missing_ok=True)
                continue
            result[t.shot_id] = f"h3_native:{level:.1f}dB"
        return result

    def plan(self, timings: list[ShotTiming]) -> AudioPlan:
        plan = AudioPlan(duration=round(max(
            (t.start + t.dur) for t in timings) if timings else 0.0, 3))

        # ---- BGM：相邻同情绪镜头并成一段，情绪切换处交叉淡化
        segs: list[MusicSegment] = []
        for t in timings:
            key = synth.mood_for(t.emotion)
            mood_name = next(
                (k for k, v in synth.MOODS.items() if v is key), "neutral"
            )
            if segs and segs[-1].mood == mood_name and (
                t.start - segs[-1].end
            ) < 0.35:
                segs[-1].end = round(t.start + t.dur, 3)
                continue
            segs.append(MusicSegment(
                index=len(segs), start=round(t.start, 3),
                end=round(t.start + t.dur, 3), emotion=t.emotion,
                mood=mood_name, source="", synth=True, gain_db=0.0,
            ))

        for s in segs:
            user = self._pick_user_music(s.mood, s.index)
            if user is not None:
                s.source = f"user:{user}"
                s.synth = False
            elif self.allow_synth_music:
                s.source = f"synth:{s.mood}"
                s.synth = True
                plan.notes.append(
                    f"配乐段 {s.index}（{s.mood}）为程序合成，非授权音乐素材，"
                    f"不得作为完整配乐对外描述"
                )
            else:
                s.source = "none"
                s.synth = False
        plan.music = segs

        # Plan by scene rather than restarting a bed on every picture cut.
        from collections import Counter
        by_group = {}
        for t in timings:
            candidates = synth.classify_sfx(t.audio_text)
            if "滴水" in t.audio_text and not any(word in t.audio_text for word in ("海浪", "河", "瀑布")):
                candidates = [r for r in candidates if r != "water"]
            group = t.ambience_group or "default"
            by_group.setdefault(group, Counter()).update(r for r in candidates if r in ("water", "rain", "wind"))
        for t in timings:
            group = t.ambience_group or "default"
            native = self.workdir / "audio" / "ambience" / f"{t.shot_id}.wav"
            if self.allow_native_audio and t.clip and native.exists():
                src = f"h3_native:{Path(t.clip).name}"
            else:
                counts = by_group[group]
                cont = max(("water", "rain", "wind"), key=lambda key: counts[key]) if counts else "room"
                src = f"synth:{cont}"
            if (plan.ambience and src.startswith("synth:") and plan.ambience[-1].source == src
                    and plan.ambience[-1].group == group
                    and t.start <= plan.ambience[-1].start + plan.ambience[-1].dur + .10):
                prev = plan.ambience[-1]
                prev.dur = round(max(t.start + t.dur - prev.start, prev.dur), 3)
            else:
                lead = min(.36, t.start) if plan.ambience and src.startswith("synth:") else 0.
                if lead:
                    old = plan.ambience[-1]
                    old.dur = max(old.dur, t.start - old.start + .16)
                plan.ambience.append(AmbienceCue(
                    shot_id=t.shot_id, start=round(t.start - lead, 3), dur=round(t.dur + lead, 3),
                    source=src, synth=src.startswith("synth:"), level_db=0., group=group))
        if plan.ambience and not self.allow_native_audio:
            plan.notes.append("视频原音（含历史缓存）不进入混音；环境底音按场景连续铺设")

        # ---- SFX：同一设备跨相邻镜头只作一次起音，不重新触发。
        last_gear_end = {}
        for t in timings:
            for rec in synth.classify_sfx(t.audio_text):
                # Continuous environmental beds are already represented by the
                # ambience bus.  Keep them out of the action SFX list so adding
                # richer recipes such as creek/ocean/train does not change the
                # established editorial plan for a scene.
                if rec in ("room", "water", "rain", "wind", "creek", "ocean", "train"):
                    continue
                group = "gear" if rec == "gear" else (t.ambience_group or "default")
                if rec == "gear" and t.start <= last_gear_end.get(group, -10.) + .55:
                    last_gear_end[group] = t.start + t.dur
                    continue
                at = min(.65, t.dur * .26)
                if rec == "gear":
                    last_gear_end[group] = t.start + t.dur
                plan.sfx.append(SfxCue(
                    shot_id=t.shot_id, start=round(t.start + at, 3),
                    dur=round(min(t.dur-at, max(.5, t.dur * (.65 if rec == "gear" else .28))), 3),
                    recipe=rec,
                    keyword=t.audio_text[:60], synth=True,
                    source=f"synth:{rec}",
                ))
            if not synth.classify_sfx(t.audio_text) and "whoosh" in t.audio_text.lower():
                plan.sfx.append(SfxCue(
                    shot_id=t.shot_id, start=round(t.start + 0.05, 3),
                    dur=round(min(t.dur, 1.6), 3), recipe="whoosh",
                    keyword=t.audio_text[:60], synth=True, source="synth:whoosh",
                ))
        if plan.sfx:
            plan.notes.append(
                f"{len(plan.sfx)} 条拟音全部为程序合成，用于动作提示，非实录音效库素材"
            )
        return plan

    # -------- 渲染 --------

    def render(self, plan: AudioPlan, voice: Path, out: Path) -> dict:
        """按计划分轨合成，返回混音报告（dict）。"""
        n = max(1, int(round(plan.duration * SR)))
        voice_a, voice_sr = synth.read_wav(voice) if Path(voice).exists() else (
            np.zeros((n, 2)), SR)
        voice_a = _to_stereo(_resample(voice_a, voice_sr), n)

        music = np.zeros((n, 2))
        sfx_bus = np.zeros((n, 2))
        amb_bus = np.zeros((n, 2))
        seg_rows: list[dict] = []
        sfx_rows: list[dict] = []
        amb_rows: list[dict] = []

        # ---- BGM
        for s in plan.music:
            if s.source.startswith("none"):
                continue
            length = max(0.5, s.end - s.start)
            if s.synth:
                seg = synth.music_bed(s.mood, length, seed=s.index * 17 + 3,
                                     start_offset_beats=s.index * 4)
            else:
                path = Path(s.source.split(":", 1)[1])
                try:
                    a, sr = _read_any(path)
                except Exception:
                    a, sr = np.zeros((1, 2)), SR
                a = _resample(a, sr)
                # 循环铺满该段，起点错开避免每次都在同一位置起
                need = int(length * SR)
                if len(a) >= need:
                    off = (s.index * SR * 8) % max(1, len(a) - need)
                    seg = a[off:off + need]
                else:
                    reps = int(np.ceil(need / max(1, len(a))))
                    seg = np.tile(a, (reps, 1))[:need]
            seg = _to_stereo(seg, int(round(length * SR)))
            seg = synth.fade_edge(seg, fade_in=1.2, fade_out=1.4)
            if s.synth:
                # 落盘留证：交付包里要能单独听到每一段配乐
                self._dump(self.workdir / "audio" / "music" / f"seg{s.index:02d}_{s.mood}.wav", seg)
            s0 = int(round(s.start * SR))
            s1 = min(n, s0 + len(seg))
            if s1 > s0:
                music[s0:s1] += seg[: s1 - s0]
            seg_rows.append({
                "index": s.index, "start": s.start, "end": s.end,
                "emotion": s.emotion, "mood": s.mood, "source": s.source,
                "synth": s.synth, "gain_db": s.gain_db,
            })

        # ---- Ambience
        for a_cue in plan.ambience:
            length = max(0.5, a_cue.dur)
            if a_cue.source.startswith("h3_native:"):
                # render 前由 prepare_ambience() 抽好的原生音轨
                cand = self.workdir / "audio" / "ambience" / f"{a_cue.shot_id}.wav"
                if cand.exists():
                    arr, sr = synth.read_wav(cand)
                    arr = _resample(arr, sr)
                else:
                    arr = np.zeros((int(length * SR), 2))
            else:
                recipe = a_cue.source.split(":")[-1] if ":" in a_cue.source else "room"
                arr = synth.ambience_bed(recipe, length,
                                         seed=zlib.crc32(a_cue.shot_id.encode()) % 9999)
            arr = _to_stereo(arr, int(round(length * SR)))
            arr = synth.fade_edge(arr, fade_in=.30, fade_out=.40)
            s0 = int(round(a_cue.start * SR))
            s1 = min(n, s0 + len(arr))
            if s1 > s0:
                amb_bus[s0:s1] += arr[: s1 - s0]
            amb_rows.append({
                "shot_id": a_cue.shot_id, "start": a_cue.start, "dur": a_cue.dur,
                "source": a_cue.source, "synth": a_cue.synth,
                "level_db": a_cue.level_db,
            })

        # ---- SFX
        for c in plan.sfx:
            sig = synth.sfx(c.recipe, c.dur,
                            seed=zlib.crc32(f"{c.shot_id}{c.recipe}".encode()) % 9999)
            sig = _to_stereo(sig, int(round(c.dur * SR)))
            self._dump(self.workdir / "audio" / "sfx" / f"{c.shot_id}_{c.recipe}.wav", sig)
            s0 = int(round(c.start * SR))
            s1 = min(n, s0 + len(sig))
            if s1 > s0:
                sfx_bus[s0:s1] += sig[: s1 - s0]
            sfx_rows.append({
                "shot_id": c.shot_id, "start": c.start, "dur": c.dur,
                "recipe": c.recipe, "keyword": c.keyword, "source": c.source,
            })

        # ---- 总线电平：按 RMS/峰值独立归一，再做侧链
        music = _to_rms(music, self.music_rms_db)
        sfx_bus = _to_peak(sfx_bus, self.sfx_peak_db)
        amb_bus = _to_rms(amb_bus, self.ambience_rms_db)

        # ---- Ducking：人声包络驱动的侧链
        duck_gain = self._duck_envelope(voice_a)

        bed = (music + sfx_bus + amb_bus) * duck_gain[:, None]
        # Add a measured, constant trim only when the sidechain alone is insufficient.
        # A constant gain avoids another time-varying envelope pumping against speech.
        active = np.mean(np.abs(voice_a), axis=1) > 10 ** (-40 / 20.0)
        v_act = _rms(voice_a[active]) if active.any() else 0.0
        b_act = _rms(bed[active]) if active.any() else 0.0
        correction = 1.0
        if v_act > 0 and b_act > 0:
            correction = min(1.0, v_act / (b_act * 10 ** (8.0 / 20.0)))
            bed *= correction
        mix = voice_a + bed

        # ---- 电平：人声为锚，峰值不超 -1.5dBFS
        v_rms = _rms(voice_a)
        m_rms = _rms(bed)
        peak = float(np.max(np.abs(mix))) if mix.size else 0.0
        if peak > 0:
            target = 10 ** (-1.5 / 20.0)
            if peak > target:
                mix *= target / peak

        out.parent.mkdir(parents=True, exist_ok=True)
        synth.write_wav(out, mix)

        # 人声清晰度的真实指标：只在人声活跃区间比较，静音段会把总体比值稀释
        b_act = b_act * correction
        ratio_active = _db(v_act / b_act) if b_act > 0 else 99.0

        over = int(np.sum(np.abs(mix) >= 0.999))
        report = {
            "output": str(out),
            "duration": round(plan.duration, 3),
            "sample_rate": SR,
            "stems": {
                "voice": {"rms_db": round(_db(v_rms), 2), "peak_db": round(_peak_db(voice_a), 2)},
                "music": {"rms_db": round(_db(_rms(music)), 2), "peak_db": round(_peak_db(music), 2)},
                "sfx": {"rms_db": round(_db(_rms(sfx_bus)), 2), "peak_db": round(_peak_db(sfx_bus), 2)},
                "ambience": {"rms_db": round(_db(_rms(amb_bus)), 2),
                             "peak_db": round(_peak_db(amb_bus), 2)},
                "mix": {"rms_db": round(_db(_rms(mix)), 2), "peak_db": round(_peak_db(mix), 2)},
            },
            "ducking": {
                "depth_db": self.duck_db,
                "bed_trim_db": round(_db(correction), 2),
                "min_gain_db": round(_db(float(np.min(duck_gain))), 2),
                "mean_gain_db": round(_db(float(np.mean(duck_gain))), 2),
            },
            "voice_to_bed_db": round(_db(v_rms / m_rms) if m_rms > 0 else 99.0, 2),
            "voice_to_bed_active_db": round(ratio_active, 2),
            "speech_detected": bool(active.any()),
            "native_audio_policy": "opt_in" if self.allow_native_audio else "blocked",
            "clipping_samples": over,
            "music": seg_rows,
            "sfx": sfx_rows,
            "ambience": amb_rows,
            "notes": plan.notes,
            "synth_music_segments": sum(1 for r in seg_rows if r["synth"]),
            "user_music_segments": sum(1 for r in seg_rows if not r["synth"]),
            "declared_full_score": False,
        }
        return report

    def _duck_envelope(self, voice: np.ndarray) -> np.ndarray:
        """人声活跃时压低伴奏。

        包络在 1ms 网格上算，再线性插值回采样率：30s 只需 3 万次迭代，
        而不是 144 万次；attack/release 仍在网格上按一阶跟随实现。
        """
        n = len(voice)
        step = max(1, SR // 1000)
        frames = (n + step - 1) // step
        mono = np.mean(np.abs(voice), axis=1) if voice.ndim == 2 else np.abs(voice)
        mono = np.pad(mono, (0, frames * step - n))
        blocks = mono.reshape(frames, step)
        level = np.sqrt(np.mean(np.square(blocks), axis=1))

        thr = 10 ** (-46 / 20.0)
        act = np.clip((level - thr) / (thr * 6.0), 0.0, 1.0)

        # 1ms 网格上的 attack 30ms / release 300ms
        att = 1.0 - math.exp(-1.0 / 30.0)
        rel = 1.0 - math.exp(-1.0 / 300.0)
        env = np.empty(frames)
        cur = 0.0
        for i in range(frames):
            target = act[i]
            a = att if target > cur else rel
            cur += a * (target - cur)
            env[i] = cur

        depth = 10 ** (self.duck_db / 20.0)
        gain = 1.0 - (1.0 - depth) * env
        idx = np.arange(n) / step
        lo = np.minimum(frames - 1, idx.astype(np.int64))
        hi = np.minimum(frames - 1, lo + 1)
        frac = np.clip(idx - lo, 0.0, 1.0)
        return gain[lo] * (1.0 - frac) + gain[hi] * frac


def write_report(report: dict, json_path: Path, md_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    st = report["stems"]
    lines = [
        "# 混音报告",
        "",
        f"- 时长：{report['duration']}s　采样率：{report['sample_rate']}Hz",
        f"- 人声/伴奏比（人声活跃段）：{report['voice_to_bed_active_db']}dB"
        f"（>6dB 视为人声清晰）",
        f"- 人声/伴奏比（整片平均）：{report['voice_to_bed_db']}dB",
        f"- 侧链压低：{report['ducking']['depth_db']}dB"
        f"（最低 {report['ducking']['min_gain_db']}dB）",
        f"- 削波采样点：{report['clipping_samples']}",
        f"- 配乐：用户素材 {report['user_music_segments']} 段 / "
        f"程序合成 {report['synth_music_segments']} 段",
        "",
        "## 分轨电平",
        "",
        "| 轨 | RMS | 峰值 |",
        "|---|---|---|",
    ]
    for name, v in st.items():
        lines.append(f"| {name} | {v['rms_db']} dB | {v['peak_db']} dB |")
    lines += ["", "## 配乐段", "", "| # | 起 | 止 | 情绪 | 调式 | 来源 | 合成 |",
              "|---|---|---|---|---|---|---|"]
    for m in report["music"]:
        lines.append(
            f"| {m['index']} | {m['start']} | {m['end']} | {m['emotion']} | {m['mood']} | "
            f"{m['source']} | {'是' if m['synth'] else '否'} |"
        )
    if report["sfx"]:
        lines += ["", "## 拟音", "", "| 镜头 | 起 | 时长 | 配方 | 触发文本 | 来源 |",
                  "|---|---|---|---|---|---|"]
        for s in report["sfx"]:
            lines.append(
                f"| {s['shot_id']} | {s['start']} | {s['dur']} | {s['recipe']} | "
                f"{s['keyword']} | {s['source']} |"
            )
    lines += ["", "## 环境音", "", "| 镜头 | 起 | 时长 | 来源 |", "|---|---|---|---|"]
    for a in report["ambience"]:
        lines.append(f"| {a['shot_id']} | {a['start']} | {a['dur']} | {a['source']} |")
    if report["notes"]:
        lines += ["", "## 声明", ""] + [f"- {n}" for n in report["notes"]]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
