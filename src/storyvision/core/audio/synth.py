"""程序化音频合成：配乐 / 拟音 / 环境音。

这里**不下载任何素材**，全部用数学信号合成，因此每条产物都必须能被明确
标记为「程序合成」，不允许当作授权音乐素材对外描述。

合成质量目标是"可用"，不是"好听到发行"：
- 配乐：按情绪给出调式、和弦进行、速度、配器（pad / 琶音 / 低音 / 脉冲）
- 拟音：按关键词给出物理上说得通的噪声塑形与包络
- 环境音：宽带噪声 + 慢速调制，模拟房间/户外/雨/风
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SR = 48000


# ---------------------------------------------------------------- 读写


def write_wav(path: str | Path, data: np.ndarray) -> Path:
    """写 16bit PCM 立体声 WAV。data 形状 (n,) 或 (n, 2)，取值 [-1, 1]。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    a = np.asarray(data, dtype=np.float64)
    if a.ndim == 1:
        a = np.stack([a, a], axis=1)
    a = np.clip(a, -1.0, 1.0)
    pcm = (a * 32767.0).astype("<i2")
    with wave.open(str(p), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return p


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """读任意 PCM WAV，返回 (n, 2) float64 与采样率。非 16bit/立体声会做规整。"""
    with wave.open(str(path), "rb") as w:
        nch, width, sr = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if width == 2:
        a = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif width == 1:
        a = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif width == 4:
        a = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"不支持位深 {width}")
    if nch > 1:
        a = a.reshape(-1, nch)[:, :2]
        if a.shape[1] == 1:
            a = np.stack([a[:, 0], a[:, 0]], axis=1)
    else:
        a = np.stack([a, a], axis=1)
    return a, sr


def _nsamples(duration: float) -> int:
    return max(1, int(round(duration * SR)))


def _t(duration: float) -> np.ndarray:
    return np.arange(_nsamples(duration), dtype=np.float64) / SR


def fade_edge(a: np.ndarray, *, fade_in: float = 0.01, fade_out: float = 0.05) -> np.ndarray:
    """首尾淡入淡出，避免爆音。"""
    n = len(a)
    fi = min(int(fade_in * SR), n // 2)
    fo = min(int(fade_out * SR), n // 2)
    if fi > 0:
        a[:fi] *= np.linspace(0.0, 1.0, fi)[:, None] if a.ndim == 2 else np.linspace(0.0, 1.0, fi)
    if fo > 0:
        env = np.linspace(1.0, 0.0, fo)
        if a.ndim == 2:
            a[-fo:] *= env[:, None]
        else:
            a[-fo:] *= env
    return a


def normalize(a: np.ndarray, peak_db: float = -3.0) -> np.ndarray:
    peak = float(np.max(np.abs(a))) if a.size else 0.0
    if peak <= 1e-9:
        return a
    target = 10 ** (peak_db / 20.0)
    return a * (target / peak)


def _smooth_noise(n: int, *, cutoff_hz: float = 3000.0, seed: int = 0) -> np.ndarray:
    """白噪声经 FFT 低通（4 阶近似），得到"有物理感"的噪声。

    用频域塑形而不是逐样本 IIR：30s 立体声也要在毫秒级出结果，
    否则一集 7 个镜头的拟音会卡在纯 Python 循环上。
    """
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(max(2, n))
    if len(x) < 64:
        return x
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1.0 / SR)
    gain = 1.0 / np.sqrt(1.0 + (freqs / max(1.0, cutoff_hz)) ** 4)
    y = np.fft.irfft(spec * gain, n=len(x))
    return y / (float(np.std(y)) + 1e-9)


# ---------------------------------------------------------------- 配乐


@dataclass(frozen=True)
class Mood:
    """情绪 → 音乐参数。root 为 MIDI 音高。"""

    root: int
    chords: tuple[tuple[int, ...], ...]
    tempo: int
    pad_gain: float
    arp_gain: float
    bass_gain: float
    pulse_gain: float
    brightness: float  # 谐波占比，越大越亮


# 小调/大调三和弦，级数用半音偏移表示
_MIN = ((0, 3, 7), (0, 4, 7), (0, 3, 7), (0, 4, 7))
_MAJ = ((0, 4, 7), (0, 7, 12), (0, 3, 7), (0, 5, 9))
_SUS = ((0, 5, 7), (0, 3, 7), (0, 5, 10), (0, 4, 7))

MOODS: dict[str, Mood] = {
    # 紧张 / 恐惧 / 悬疑
    "tense": Mood(45, _MIN, 72, 0.55, 0.06, 0.30, 0.20, 0.15),
    "fear": Mood(41, _MIN, 58, 0.62, 0.03, 0.34, 0.24, 0.10),
    "mystery": Mood(42, _SUS, 66, 0.58, 0.10, 0.26, 0.12, 0.18),
    # 悲伤 / 孤独
    "sad": Mood(50, _MIN, 56, 0.62, 0.14, 0.24, 0.0, 0.12),
    "lonely": Mood(47, _MIN, 52, 0.64, 0.10, 0.22, 0.0, 0.10),
    # 温情 / 怀旧 / 希望
    "warm": Mood(48, _MAJ, 74, 0.5, 0.22, 0.26, 0.0, 0.30),
    "nostalgia": Mood(53, _MAJ, 68, 0.54, 0.18, 0.24, 0.0, 0.24),
    "hope": Mood(55, _MAJ, 84, 0.46, 0.26, 0.24, 0.08, 0.36),
    # 动作 / 冲突
    "action": Mood(40, _MIN, 116, 0.34, 0.12, 0.36, 0.42, 0.26),
    "conflict": Mood(43, _MIN, 104, 0.38, 0.10, 0.34, 0.38, 0.22),
    # 中性
    "neutral": Mood(50, _MAJ, 72, 0.5, 0.16, 0.26, 0.0, 0.26),
}

_MOOD_ALIASES = {
    "紧张": "tense", "悬疑": "mystery", "恐惧": "fear", "害怕": "fear", "惊恐": "fear",
    "惊悚": "fear", "压抑": "lonely", "悲伤": "sad", "难过": "sad", "孤独": "lonely",
    "温情": "warm", "温暖": "warm", "温馨": "warm", "怀旧": "nostalgia", "怀念": "nostalgia",
    "希望": "hope", "明亮": "hope", "激动": "action", "动作": "action", "冲突": "conflict",
    "愤怒": "conflict", "平静": "neutral", "日常": "neutral", "neutral": "neutral",
}


def mood_for(emotion: str) -> Mood:
    """把导演给的中文/英文情绪词映射到配乐参数，未知归到 neutral。"""
    key = (emotion or "").strip().lower()
    if key in MOODS:
        return MOODS[key]
    for token, mood in _MOOD_ALIASES.items():
        if token and token in key:
            return MOODS[mood]
    return MOODS["neutral"]


def _midi_hz(m: int) -> float:
    return 440.0 * 2 ** ((m - 69) / 12.0)


def _voice(freq: float, t: np.ndarray, *, brightness: float, detune: float = 0.0) -> np.ndarray:
    """一个柔和音色：基频 + 2/3/4 次谐波，谐波按 brightness 衰减。"""
    f = freq * (1.0 + detune)
    w = (
        np.sin(2 * np.pi * f * t)
        + brightness * 0.55 * np.sin(2 * np.pi * 2 * f * t + 0.4)
        + brightness ** 2 * 0.28 * np.sin(2 * np.pi * 3 * f * t + 1.1)
        + brightness ** 3 * 0.12 * np.sin(2 * np.pi * 4 * f * t + 2.2)
    )
    return w / (1.0 + brightness * 0.55 + brightness ** 2 * 0.28 + brightness ** 3 * 0.12)


def music_bed(
    emotion: str,
    duration: float,
    *,
    seed: int = 0,
    start_offset_beats: float = 0.0,
) -> np.ndarray:
    """合成一段情绪配乐，返回 (n, 2)，未归一化（由混音器给增益）。"""
    mood = mood_for(emotion)
    n = _nsamples(duration)
    t = np.arange(n) / SR
    out = np.zeros(n)

    beat = 60.0 / mood.tempo
    bar = beat * 4

    # ---- pad：每小节一个和弦，缓慢起落
    bar_idx = np.floor(t / bar).astype(int)
    for b in np.unique(bar_idx):
        chord = mood.chords[(b + int(start_offset_beats // 4)) % len(mood.chords)]
        s0 = int(b * bar * SR)
        s1 = min(n, int((b + 1) * bar * SR))
        if s1 <= s0:
            continue
        seg_t = np.arange(s1 - s0) / SR
        seg = np.zeros(s1 - s0)
        for i, semi in enumerate(chord):
            f = _midi_hz(mood.root + 12 + semi)
            seg += _voice(f, seg_t, brightness=mood.brightness, detune=0.0015 * (i + 1))
        # 起落包络：0.6s 起、0.8s 落
        env = np.ones(len(seg))
        a = min(int(0.6 * SR), len(seg) // 2)
        r = min(int(0.8 * SR), len(seg) // 2)
        if a:
            env[:a] = np.linspace(0, 1, a) ** 0.7
        if r:
            env[-r:] *= np.linspace(1, 0, r) ** 0.7
        out[s0:s1] += mood.pad_gain * seg * env / max(1, len(chord))

    # ---- 琶音：八分音符，拨弦包络
    eighth = beat / 2
    k = 0
    pos = 0.0
    while pos < duration:
        b = int(pos / bar)
        chord = mood.chords[b % len(mood.chords)]
        note = chord[k % len(chord)] + (12 if (k // len(chord)) % 2 else 0)
        f = _midi_hz(mood.root + 24 + note)
        length = min(eighth * 1.8, duration - pos)
        if length > 0.02:
            st = np.arange(_nsamples(length)) / SR
            env = np.exp(-st * 6.0)
            tone = np.sin(2 * np.pi * f * st) + 0.3 * np.sin(2 * np.pi * 2 * f * st)
            s0 = int(pos * SR)
            s1 = min(n, s0 + len(tone))
            out[s0:s1] += mood.arp_gain * tone[: s1 - s0] * env[: s1 - s0]
        pos += eighth
        k += 1

    # ---- 低音：每小节根音，正弦
    for b in np.unique(bar_idx):
        chord = mood.chords[b % len(mood.chords)]
        f = _midi_hz(mood.root - 12 + chord[0])
        s0 = int(b * bar * SR)
        s1 = min(n, int((b + 1) * bar * SR))
        if s1 <= s0:
            continue
        st = np.arange(s1 - s0) / SR
        env = np.minimum(1.0, st / 0.25) * np.exp(-st * 0.35)
        out[s0:s1] += mood.bass_gain * np.sin(2 * np.pi * f * st) * env

    # ---- 脉冲：动作类情绪的心跳式低频点
    if mood.pulse_gain > 0:
        per = beat
        p = 0.0
        while p < duration:
            s0 = int(p * SR)
            length = min(0.45, duration - p)
            if length > 0.05:
                st = np.arange(_nsamples(length)) / SR
                thump = np.sin(2 * np.pi * 52 * st) * np.exp(-st * 9.0)
                s1 = min(n, s0 + len(thump))
                out[s0:s1] += mood.pulse_gain * thump[: s1 - s0]
            p += per

    # ---- 极轻微空气噪声，避免数字死寂
    nz = _smooth_noise(n, cutoff_hz=900.0, seed=seed) * 0.012
    out += nz

    # 立体声：轻微去相关 + 缓慢声像摆动
    lfo = np.sin(2 * np.pi * 0.07 * t)
    left = out * (1.0 + 0.06 * lfo)
    right = out * (1.0 - 0.06 * lfo)
    st = np.stack([left, right], axis=1)
    st = fade_edge(st, fade_in=0.8, fade_out=1.2)
    return normalize(st, peak_db=-6.0)


# ---------------------------------------------------------------- 拟音 / 环境音

# 关键词 → 配方名。Shot.audio 是导演写的中文短语，这里做包含匹配。
SFX_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("雷", "thunder", "雷鸣"), "thunder"),
    (("火车", "列车", "慢车", "铁轨", "train", "rail"), "train"),
    (("海浪", "浪涌", "海岸", "海堤", "海风", "ocean", "wave", "surf"), "ocean"),
    (("鸟", "鸟鸣", "海鸥", "bird", "seagull", "chirp"), "birds"),
    (("溪", "山涧", "瀑布", "creek", "stream", "waterfall"), "creek"),
    (("雨", "rain", "雨声", "伞"), "rain"),
    (("风", "wind", "风声", "草甸", "松林"), "wind"),
    (("脚步", "footstep", "走路", "踩", "奔跑"), "footsteps"),
    (("门", "door", "开门", "关门", "吱呀"), "door"),
    (("心跳", "heartbeat"), "heartbeat"),
    (("钟", "bell", "铃", "敲钟", "怀表"), "bell"),
    (("火", "柴", "candle", "烛", "燃烧"), "crackle"),
    (("水", "河", "滴水", "water"), "water"),
    (("车", "引擎", "engine", "汽车", "摩托车", "地铁"), "engine"),
    (("玻璃", "碎", "glass", "break"), "glass"),
    (("喘", "呼吸", "breath"), "breath"),
    (("翻书", "书页", "纸张", "纸船", "风车", "paper"), "paper"),
    (("齿轮", "机械", "motor", "gear"), "gear"),
    (("远", "空", "ambience", "环境"), "room"),
    (("静", "silence"), "room"),
]


def classify_sfx(text: str) -> list[str]:
    """从 `Shot.audio` 文本里提取音效配方名，按出现顺序去重。"""
    if not text:
        return []
    low = text.lower()
    hits: list[str] = []
    for keys, recipe in SFX_KEYWORDS:
        if any(k in low for k in keys) and recipe not in hits:
            hits.append(recipe)
    return hits


def _env_ad(n: int, attack: float, decay: float) -> np.ndarray:
    a = max(1, int(attack * SR))
    e = np.ones(n)
    a = min(a, n)
    e[:a] = np.linspace(0, 1, a)
    st = np.arange(n) / SR
    return e * np.exp(-np.maximum(0.0, st - attack) / max(1e-3, decay))


def sfx(recipe: str, duration: float, *, seed: int = 0) -> np.ndarray:
    """按配方合成一段拟音/环境音，返回 (n, 2)。"""
    dur = max(0.25, duration)
    n = _nsamples(dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)

    if recipe in ("rain", "water"):
        # 宽带噪声 + 高频碎点
        base = _smooth_noise(n, cutoff_hz=7000.0 if recipe == "rain" else 2500.0, seed=seed)
        drops = np.zeros(n)
        for _ in range(int(dur * 60)):
            p = rng.integers(0, max(1, n - 400))
            ln = rng.integers(60, 400)
            drops[p:p + ln] += rng.uniform(0.2, 0.9) * np.exp(
                -np.arange(ln) / (ln / 4.0)
            )[: len(drops[p:p + ln])]
        sig = 0.8 * base / (np.max(np.abs(base)) + 1e-9) + 0.35 * drops / (
            np.max(np.abs(drops)) + 1e-9
        )
        out = sig * (0.7 + 0.3 * np.sin(2 * np.pi * 0.3 * t))

    elif recipe in ("wind", "room"):
        base = _smooth_noise(n, cutoff_hz=420.0 if recipe == "wind" else 260.0, seed=seed)
        base /= np.max(np.abs(base)) + 1e-9
        mod = 0.45 + 0.55 * (0.5 + 0.5 * np.sin(2 * np.pi * 0.11 * t + 0.7))
        out = base * mod

    elif recipe == "thunder":
        rumble = _smooth_noise(n, cutoff_hz=110.0, seed=seed + 1)
        rumble /= np.max(np.abs(rumble)) + 1e-9
        crack = _smooth_noise(n, cutoff_hz=5200.0, seed=seed + 2)
        crack /= np.max(np.abs(crack)) + 1e-9
        env = _env_ad(n, 0.04, dur * 0.45)
        out = (0.85 * rumble + 0.25 * crack) * env
        out[: int(0.05 * SR)] += 0.3 * rng.standard_normal(min(n, int(0.05 * SR))) * 0.3

    elif recipe == "footsteps":
        out = np.zeros(n)
        step = max(0.28, dur / max(1, int(dur / 0.55)))
        p = 0.0
        i = 0
        while p < dur - 0.05:
            ln = min(n - int(p * SR), int(0.18 * SR))
            if ln <= 10:
                break
            st = np.arange(ln) / SR
            thump = np.sin(2 * np.pi * (70 + 12 * (i % 2)) * st) * np.exp(-st * 22.0)
            scuff = rng.standard_normal(ln) * np.exp(-st * 55.0) * 0.22
            out[int(p * SR): int(p * SR) + ln] += thump + scuff
            p += step * (0.92 + 0.16 * rng.random())
            i += 1

    elif recipe == "door":
        ln = min(n, int(0.9 * SR))
        st = np.arange(ln) / SR
        creak = np.sin(2 * np.pi * (180 + 90 * st / max(1e-6, st[-1])) * st) * np.exp(-st * 3.2)
        thud = np.sin(2 * np.pi * 62 * st) * np.exp(-st * 14.0)
        noise = rng.standard_normal(ln) * np.exp(-st * 40.0) * 0.3
        out = np.zeros(n)
        out[:ln] = 0.5 * creak + 0.8 * thud + noise

    elif recipe == "heartbeat":
        out = np.zeros(n)
        p = 0.0
        while p < dur - 0.1:
            for off, g in ((0.0, 1.0), (0.17, 0.62)):
                s0 = int((p + off) * SR)
                ln = min(n - s0, int(0.22 * SR))
                if ln <= 10:
                    continue
                st = np.arange(ln) / SR
                out[s0:s0 + ln] += g * np.sin(2 * np.pi * 48 * st) * np.exp(-st * 16.0)
            p += 0.85

    elif recipe == "bell":
        out = np.zeros(n)
        for mult, g in ((1.0, 1.0), (2.01, 0.5), (2.98, 0.32), (4.2, 0.14)):
            out += g * np.sin(2 * np.pi * 523.25 * mult * t) * np.exp(-t * (1.6 * mult))
        out *= 0.6

    elif recipe == "crackle":
        base = _smooth_noise(n, cutoff_hz=600.0, seed=seed) * 0.5
        pops = np.zeros(n)
        for _ in range(int(dur * 22)):
            p = int(rng.integers(0, max(1, n - 200)))
            ln = int(rng.integers(30, 200))
            pops[p:p + ln] += rng.uniform(0.3, 1.0) * np.exp(-np.arange(ln) / (ln / 3.0))
        out = base / (np.max(np.abs(base)) + 1e-9) * 0.5 + pops / (np.max(np.abs(pops)) + 1e-9) * 0.5

    elif recipe == "engine":
        f0 = 42.0
        out = np.zeros(n)
        for k, g in ((1, 1.0), (2, 0.6), (3, 0.4), (5, 0.22), (7, 0.12)):
            out += g * np.sin(2 * np.pi * f0 * k * t + rng.uniform(0, 6.28))
        out *= 0.5 + 0.5 * np.sin(2 * np.pi * 0.7 * t)
        out += _smooth_noise(n, cutoff_hz=1200.0, seed=seed) * 0.15

    elif recipe == "glass":
        out = np.zeros(n)
        ln = min(n, int(0.7 * SR))
        st = np.arange(ln) / SR
        for f, g in ((2400, 1.0), (3100, 0.7), (4300, 0.4)):
            out[:ln] += g * np.sin(2 * np.pi * f * st) * np.exp(-st * 7.0)
        noise = rng.standard_normal(ln) * np.exp(-st * 30.0) * 0.4
        out[:ln] += noise

    elif recipe == "breath":
        base = _smooth_noise(n, cutoff_hz=1800.0, seed=seed)
        base /= np.max(np.abs(base)) + 1e-9
        env = np.zeros(n)
        per = 1.4
        p = 0.0
        while p < dur - 0.2:
            s0 = int(p * SR)
            ln = min(n - s0, int(0.55 * SR))
            if ln > 20:
                env[s0:s0 + ln] = np.sin(np.linspace(0, np.pi, ln)) ** 2
            p += per
        out = base * env

    elif recipe == "gear":
        buzz = .58 * np.sin(2*np.pi*83*t) + .24 * np.sin(2*np.pi*166*t)
        flutter = .6 + .4 * np.sin(2*np.pi*4.4*t)**2
        grit = _smooth_noise(n, cutoff_hz=1100., seed=seed+9)
        grit /= max(1e-9, np.max(np.abs(grit)))
        out = (.68*buzz*flutter + .20*grit) * np.sin(np.linspace(0, np.pi, n))**.6

    elif recipe == "ocean":
        # 周期性海浪涌动 + 低频拍岸冲击 + 高频浪花嘶嘶声
        surf_low = _smooth_noise(n, cutoff_hz=320.0, seed=seed)
        surf_low /= np.max(np.abs(surf_low)) + 1e-9
        foam_hi = _smooth_noise(n, cutoff_hz=5200.0, seed=seed + 3)
        foam_hi /= np.max(np.abs(foam_hi)) + 1e-9
        wave_env = 0.25 + 0.75 * (0.5 + 0.5 * np.sin(2 * np.pi * 0.14 * t - 0.8)) ** 1.8
        foam_env = 0.15 + 0.85 * (0.5 + 0.5 * np.sin(2 * np.pi * 0.14 * t - 1.3)) ** 3.2
        out = 0.68 * surf_low * wave_env + 0.34 * foam_hi * foam_env

    elif recipe == "creek":
        # 山涧溪流：双层中高频水花与自然流速起伏
        mid = _smooth_noise(n, cutoff_hz=1800.0, seed=seed)
        mid /= np.max(np.abs(mid)) + 1e-9
        sparkle = _smooth_noise(n, cutoff_hz=6400.0, seed=seed + 5)
        sparkle /= np.max(np.abs(sparkle)) + 1e-9
        flow_mod = 0.72 + 0.28 * np.sin(2 * np.pi * 0.23 * t + 0.5)
        out = (0.65 * mid + 0.35 * sparkle) * flow_mod

    elif recipe == "birds":
        # 林间自然鸟鸣（稀疏短促调频啾鸣 + 微弱林风衬底）
        out = _smooth_noise(n, cutoff_hz=450.0, seed=seed) * 0.08
        num_calls = max(2, int(dur * 0.65))
        for _ in range(num_calls):
            start_s = rng.uniform(0.2, max(0.3, dur - 0.5))
            notes = int(rng.integers(2, 4))
            base_f = rng.uniform(2200.0, 3800.0)
            for ni in range(notes):
                s0 = int((start_s + ni * 0.14) * SR)
                ln = min(n - s0, int(rng.uniform(0.07, 0.11) * SR))
                if s0 >= n or ln <= 20:
                    continue
                st = np.arange(ln) / SR
                f_sweep = base_f * (1.0 + rng.uniform(-0.18, 0.24) * (st / max(1e-4, st[-1])))
                phase = 2 * np.pi * np.cumsum(f_sweep) / SR
                env = np.sin(np.linspace(0, np.pi, ln)) ** 1.5
                out[s0:s0 + ln] += 0.42 * np.sin(phase) * env

    elif recipe == "train":
        # 绿皮慢车：车厢低频共鸣 + 铁轨接缝咔哒节律
        rumble = _smooth_noise(n, cutoff_hz=180.0, seed=seed)
        rumble /= np.max(np.abs(rumble)) + 1e-9
        hum = 0.22 * np.sin(2 * np.pi * 54.0 * t) + 0.12 * np.sin(2 * np.pi * 108.0 * t)
        clacks = np.zeros(n)
        p = 0.2
        while p < dur - 0.3:
            for off in (0.0, 0.16):
                s0 = int((p + off) * SR)
                ln = min(n - s0, int(0.09 * SR))
                if ln > 10:
                    st = np.arange(ln) / SR
                    clacks[s0:s0 + ln] += (
                        0.65 * np.sin(2 * np.pi * 92 * st) * np.exp(-st * 28.0)
                        + 0.35 * rng.standard_normal(ln) * np.exp(-st * 45.0)
                    )
            p += 1.35
        out = 0.55 * rumble + 0.25 * hum + 0.45 * clacks

    elif recipe == "paper":
        base = _smooth_noise(n, cutoff_hz=6500.0, seed=seed)
        base /= np.max(np.abs(base)) + 1e-9
        env = _env_ad(n, 0.05, dur * 0.5)
        out = base * env * (0.6 + 0.4 * rng.random(n))

    else:  # 通用 whoosh
        base = _smooth_noise(n, cutoff_hz=2200.0, seed=seed)
        base /= np.max(np.abs(base)) + 1e-9
        out = base * np.sin(np.linspace(0, np.pi, n)) ** 2

    st = np.stack([out, np.roll(out, 37) * 0.94], axis=1)
    return fade_edge(st, fade_in=0.005, fade_out=min(0.3, dur * 0.3))


def ambience_bed(kind: str, duration: float, *, seed: int = 0) -> np.ndarray:
    """环境床：优先用拟音配方里的连续型（雨/风/水/海浪/溪流/火车/鸟鸣），否则房间底噪。"""
    recipe = kind if kind in ("rain", "wind", "water", "room", "engine", "crackle", "ocean", "creek", "birds", "train") else "room"
    return sfx(recipe, duration, seed=seed)
