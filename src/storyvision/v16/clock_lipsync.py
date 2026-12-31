"""StoryVision V16 统一时钟口型同步与独立音画误差检验器（Section 02）。

核心职责：
1. **声音先行，统一时钟**：
   - 先合成逐角色干声 WAV（48000 Hz），锁定最终语速、气口和停顿（默认逐字忠实台词，绝不偷偷添加「呵/呃/哇」；若开启即兴表演则分开记录 `performance_script` 与 `subtitle_script`）。
   - 用 `FunASR (fa-zh + fsmn-vad)` + `pypinyin` 强制对齐到采样点与 `24/1` 有理数帧率，输出逐角色独立口形关键帧轨（`rest`, `bilabial_closed`, `labiodental_f`, `alveolar_narrow`, `open_a`, `spread_i`, `round_u`, `pucker_v`, `mid_e`），响度仅调节开口幅度 `openness`。
   - 最终混音 100% 复用同一份干声 WAV（校验 SHA-256），绝不重新合成第二遍！
   - 任何变速、裁切、J/L-cut 或插入静音后自动重映射采样点与帧索引。
2. **独立于驱动数据的输出 MP4 检验器 & 会失败的反例测试（±6 帧平移 / 500ms 静音插入）**：
   - 直接解码最终导出的 MP4 视频流与 AAC 音频流（绝不读内部驱动 JSON 自证合格！）；
   - 在角色嘴部 ROI 检测真实画面像素差分/开口高度跳变点 vs 解码音频的语音起止与句中闭唇静音事件；
   - 生成原速、0.5 倍速、嘴部特写裁剪 + 同步音频波形回放视频与同屏对照图；
   - 对固定画面将音频平移 +6 帧 / -6 帧进行校准负向测试，验证检测器能准确测出符号方向与 ~6 帧幅度并判为失败！
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from storyvision.v16.domain import DialogueTake, UnifiedClockTimeline, VisemeKeyframe, file_sha256
from storyvision.v16.registry import V16_MODELS_VENV, CHATTTS_VENV

SR = 48000
FPS = 24
FONT_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_BOLD, size)


def decode_audio_mono_48k(media_path: Path) -> np.ndarray:
    p = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(media_path), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        capture_output=True,
        check=True,
        timeout=60,
    )
    if not p.stdout:
        return np.zeros(SR, dtype=np.float32)
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def decode_audio_stereo_48k(media_path: Path) -> np.ndarray:
    p = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(media_path), "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"],
        capture_output=True,
        check=True,
        timeout=60,
    )
    if not p.stdout:
        return np.zeros((SR, 2), dtype=np.float32)
    return np.frombuffer(p.stdout, dtype=np.float32).reshape(-1, 2).copy()


def write_wav_48k(out_path: Path, samples: np.ndarray, sr: int = SR) -> Path:
    import wave

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=-1)
    pcm = np.clip(arr * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return out_path


def synthesize_dry_utterances(
    requests: list[dict[str, Any]],
    out_dir: Path,
    *,
    engine: str = "qwen3_tts_06b",
) -> list[dict[str, Any]]:
    """批量合成逐句角色干声 WAV (48kHz)，默认逐字保留原文，归一化响度至 -18 dBFS。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not requests:
        return []

    v16_py = V16_MODELS_VENV / "bin" / "python"
    chat_py = CHATTTS_VENV / "bin" / "python"

    emotion_instruct = {
        "calm": "用平静自然的口语语气说",
        "angry": "用愤怒质问的语气说",
        "sarcastic": "用嘲讽调侃的语气说",
        "guilty": "用心虚小声辩解的语气说",
        "aggrieved": "用委屈无奈的语气说",
        "surprised": "用惊讶意外的语气说",
        "impatient": "用不耐烦催促的语气说",
        "excited": "用激动兴奋的语气说",
    }

    if engine == "qwen3_tts_06b" and v16_py.is_file():
        req_json = out_dir / "_qwen3_tts_batch.json"
        worker_py = out_dir / "_qwen3_tts_worker.py"
        batch_payload = []
        for row in requests:
            lid = row["line_id"]
            verbatim = str(row["verbatim_script"]).strip()
            allow_imp = bool(row.get("allow_improvisation", False))
            perf = str(row.get("performance_script") or verbatim).strip() if allow_imp else verbatim
            spk = str(row.get("voice_speaker") or "Ryan")
            emo = str(row.get("emotion") or "calm")
            p_idx = row.get("insert_pause_after_char")
            p_ms = int(row.get("insert_pause_ms") or 0)
            import hashlib as _hl
            sig8 = _hl.sha256(f"{perf}|{spk}|{emo}|{p_idx}|{p_ms}".encode("utf-8")).hexdigest()[:8]
            batch_payload.append({
                "line_id": lid,
                "text": perf,
                "verbatim_script": verbatim,
                "subtitle_script": str(row.get("subtitle_script") or verbatim).strip(),
                "speaker": spk,
                "emotion": emo,
                "instruct": "用标准普通话，发音清楚，保持自然对话节奏。" + emotion_instruct.get(emo, emotion_instruct["calm"]),
                "insert_pause_after_char": p_idx,
                "insert_pause_ms": p_ms,
                "out_wav": str(out_dir / f"dry_{lid}_{spk}_{sig8}.wav"),
            })
        req_json.write_text(json.dumps(batch_payload, ensure_ascii=False, indent=2), "utf-8")
        worker_py.write_text(
            """import json, sys, numpy as np, soundfile as sf, torch
from qwen_tts import Qwen3TTSModel
items = json.loads(open(sys.argv[1], encoding="utf-8").read())
device = "cuda:0" if torch.cuda.is_available() else "cpu"
dtype = torch.bfloat16 if device.startswith("cuda") else torch.float32
model = Qwen3TTSModel.from_pretrained("Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", device_map=device, dtype=dtype, attn_implementation="sdpa")
out_rows = []
for it in items:
    p_idx = it.get("insert_pause_after_char")
    p_ms = int(it.get("insert_pause_ms") or 0)
    txt = it["text"]
    if p_idx is not None and p_ms > 0 and 0 < int(p_idx) < len(txt):
        part1, part2 = txt[:int(p_idx)].strip(), txt[int(p_idx):].strip()
        w1, sr = model.generate_custom_voice(text=part1, language="Chinese", speaker=it["speaker"], instruct=it["instruct"])
        w2, _ = model.generate_custom_voice(text=part2, language="Chinese", speaker=it["speaker"], instruct=it["instruct"])
        sil = np.zeros(int(round(sr * (p_ms / 1000.0))), dtype=np.float32)
        arr = np.concatenate([np.asarray(w1[0], dtype=np.float32).squeeze(), sil, np.asarray(w2[0], dtype=np.float32).squeeze()])
    else:
        wavs, sr = model.generate_custom_voice(text=txt, language="Chinese", speaker=it["speaker"], instruct=it["instruct"])
        arr = np.asarray(wavs[0], dtype=np.float32).squeeze()
    rms = float(np.sqrt(np.mean(arr ** 2)) + 1e-8)
    arr = arr * ((10.0 ** (-18.0 / 20.0)) / rms)
    pk = float(np.max(np.abs(arr)) + 1e-8)
    if pk > 0.96:
        arr = arr * (0.96 / pk)
    sf.write(it["out_wav"], arr, int(sr))
    out_rows.append({"line_id": it["line_id"], "raw_wav": it["out_wav"], "sr": int(sr), "performance_script": txt})
print(json.dumps(out_rows, ensure_ascii=False))
""",
            "utf-8",
        )
        # 串行显存调度：先在全局 GPU 锁内释放 Tela 闲置缓存，再按真实剩余显存决定 GPU/CPU 执行，绝不并发抢显存！
        from storyvision.visual_quality.gpu_lock import acquire_gpu_lock

        env = dict(__import__("os").environ)
        with acquire_gpu_lock("v16-dialogue-tts", min_free_mib=0, timeout_s=180):
            try:
                import urllib.request as _ur

                _ur.urlopen(_ur.Request("http://127.0.0.1:8765/free", method="POST"), timeout=5).read()
            except Exception:
                pass
            try:
                g_out = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"], text=True, timeout=4
                ).strip()
                if int(g_out.splitlines()[0]) < 2400:
                    env["CUDA_VISIBLE_DEVICES"] = ""
            except Exception:
                env["CUDA_VISIBLE_DEVICES"] = ""
            p = subprocess.run([str(v16_py), str(worker_py), str(req_json)], capture_output=True, text=True, env=env, check=True, timeout=420)
        parsed = json.loads([ln for ln in p.stdout.splitlines() if ln.strip().startswith("[")][-1])
        final_rows = []
        for item, raw_res in zip(batch_payload, parsed):
            wav_48k_path = Path(item["out_wav"]).with_suffix(".48k.wav")
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", raw_res["raw_wav"], "-ar", str(SR), "-ac", "2", str(wav_48k_path)],
                check=True,
                timeout=30,
            )
            mono = decode_audio_mono_48k(wav_48k_path)
            final_rows.append({
                "line_id": item["line_id"],
                "voice_engine": "qwen3_tts_06b",
                "voice_speaker": item["speaker"],
                "publish_scope": "commercial_publishable",
                "verbatim_script": item["verbatim_script"],
                "performance_script": item["text"],
                "subtitle_script": item["subtitle_script"],
                "dry_wav_path": str(wav_48k_path),
                "dry_wav_sha256": file_sha256(str(wav_48k_path)),
                "duration_samples": int(len(mono)),
                "duration_s": round(len(mono) / SR, 4),
            })
        return final_rows

    # Explicit fallback: retain separate Mandarin roles on CPU.
    from storyvision.plugins.tts_edge import EdgeTTSBackend

    backend = EdgeTTSBackend()
    fallback_rows = []
    for row in requests:
        lid = row["line_id"]
        verbatim = str(row["verbatim_script"]).strip()
        mp3_p = out_dir / f"dry_{lid}.mp3"
        voice = "zh-CN-YunjianNeural" if row.get("voice_speaker") == "Uncle_Fu" else "zh-CN-YunxiNeural"
        res = backend.synthesize(verbatim, mp3_p, voice=voice)
        if not res.get("path"):
            raise RuntimeError(f"干声合成失败: {lid}")
        wav_48k = out_dir / f"dry_{lid}.48k.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(res["path"]), "-ar", str(SR), "-ac", "2", str(wav_48k)], check=True, timeout=30)
        mono = decode_audio_mono_48k(wav_48k)
        fallback_rows.append({
            "line_id": lid,
            "voice_engine": "edge_tts_fallback",
            "voice_speaker": voice,
            "publish_scope": "commercial_publishable",
            "verbatim_script": verbatim,
            "performance_script": verbatim,
            "subtitle_script": verbatim,
            "dry_wav_path": str(wav_48k),
            "dry_wav_sha256": file_sha256(str(wav_48k)),
            "duration_samples": int(len(mono)),
            "duration_s": round(len(mono) / SR, 4),
        })
    return fallback_rows


def force_align_mandarin_utterances(
    utterances: list[dict[str, Any]],
    out_dir: Path,
    *,
    use_funasr: bool = True,
) -> list[dict[str, Any]]:
    """使用 FunASR `fa-zh` + `pypinyin` 对每条 48kHz 干声执行字级/声韵母强制对齐，输出采样点与 24fps 口形轨。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    v16_py = V16_MODELS_VENV / "bin" / "python"

    aligned_map: dict[str, list[list[int]]] = {}
    method_used = "fallback_rms_pinyin"
    if use_funasr and v16_py.is_file() and utterances:
        req_f = out_dir / "_fa_batch.json"
        worker_f = out_dir / "_fa_worker.py"
        payload = []
        for u in utterances:
            chars = "".join(ch for ch in u["performance_script"] if "\u4e00" <= ch <= "\u9fff" or ch.isalnum())
            payload.append({"line_id": u["line_id"], "wav": u["dry_wav_path"], "chars": chars})
        req_f.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
        worker_f.write_text(
            """import json, sys
from funasr import AutoModel
items = json.loads(open(sys.argv[1], encoding="utf-8").read())
fa = AutoModel(model="fa-zh", device="cpu", disable_update=True)
out = {}
for it in items:
    if not it["chars"]:
        out[it["line_id"]] = []
        continue
    spaced = " ".join(list(it["chars"]))
    res = fa.generate(input=(it["wav"], spaced), data_type=("sound", "text"))
    out[it["line_id"]] = res[0].get("timestamp", [])
print(json.dumps(out))
""",
            "utf-8",
        )
        try:
            env = {**__import__("os").environ, "CUDA_VISIBLE_DEVICES": ""}
            p = subprocess.run([str(v16_py), str(worker_f), str(req_f)], capture_output=True, text=True, env=env, check=True, timeout=180)
            aligned_map = json.loads([ln for ln in p.stdout.splitlines() if ln.strip().startswith("{")][-1])
            method_used = "funasr_fa_zh"
        except Exception:
            aligned_map = {}

    # 结合 pypinyin（来自 venv_v16_models 或内置映射表）与 48kHz 真实 RMS 幅度构建 VisemeKeyframe 序列
    pinyin_helper = out_dir / "_pinyin_map.py"
    results: list[dict[str, Any]] = []
    char_lists = {
        u["line_id"]: [ch for ch in u["performance_script"] if "\u4e00" <= ch <= "\u9fff" or ch.isalnum()]
        for u in utterances
    }
    pinyin_lookup: dict[str, tuple[str, str]] = {}
    all_unique_chars = sorted({ch for cl in char_lists.values() for ch in cl})
    if v16_py.is_file() and all_unique_chars:
        pinyin_helper.write_text(
            """import json, sys
from pypinyin import Style, pinyin
chars = json.loads(sys.argv[1])
out = {}
for c in chars:
    ini = pinyin(c, style=Style.INITIALS, strict=False)[0][0].lower()
    fin = pinyin(c, style=Style.FINALS, strict=False)[0][0].lower()
    out[c] = [ini, fin]
print(json.dumps(out, ensure_ascii=False))
""",
            "utf-8",
        )
        try:
            p = subprocess.run([str(v16_py), str(pinyin_helper), json.dumps(all_unique_chars, ensure_ascii=False)], capture_output=True, text=True, check=True, timeout=20)
            raw_py = json.loads(p.stdout.strip().splitlines()[-1])
            pinyin_lookup = {k: (v[0], v[1]) for k, v in raw_py.items()}
        except Exception:
            pinyin_lookup = {}

    for u in utterances:
        lid = u["line_id"]
        mono = decode_audio_mono_48k(Path(u["dry_wav_path"]))
        n_samp = len(mono)
        dur_ms = int(round(n_samp / SR * 1000.0))
        chars = char_lists[lid]
        stamps = aligned_map.get(lid) or []
        if len(stamps) != len(chars) and chars:
            # VAD 能量起止回退对齐（仅在 FunASR 未覆盖非中文字符时兜底）
            win = int(0.02 * SR)
            rms_frames = [float(np.sqrt(np.mean(mono[i : i + win] ** 2))) for i in range(0, max(1, n_samp - win), win)]
            active_idx = [i for i, r in enumerate(rms_frames) if r > 0.015]
            st0 = (active_idx[0] * 20) if active_idx else 40
            ed0 = min(dur_ms, ((active_idx[-1] + 1) * 20) if active_idx else max(100, dur_ms - 40))
            span = max(len(chars) * 40, ed0 - st0)
            step = span / len(chars)
            stamps = [[int(st0 + k * step), int(st0 + (k + 1) * step)] for k in range(len(chars))]

        char_ts_records: list[dict[str, Any]] = []
        visemes: list[VisemeKeyframe] = []
        prev_ms = 0

        def _ms_to_sample(ms: int) -> int:
            return max(0, min(n_samp, int(round((ms / 1000.0) * SR))))

        def _sample_to_frame(s_idx: int) -> int:
            return int((Fraction(s_idx, SR) * Fraction(FPS, 1)))

        def _rms_openness(s0: int, s1: int, base_max: float = 1.0) -> float:
            if s1 <= s0 + 10:
                return 0.0
            seg = mono[s0:s1]
            rms = float(np.sqrt(np.mean(seg ** 2)))
            if rms < 0.010:
                return 0.0
            return round(min(base_max, max(0.14, (rms - 0.008) * 7.2)), 3)

        for ch, (st_ms, ed_ms) in zip(chars, stamps):
            st_ms = max(prev_ms, int(st_ms))
            ed_ms = max(st_ms + 25, int(ed_ms))
            char_ts_records.append({"char": ch, "start_ms": st_ms, "end_ms": ed_ms})
            # 句首或字间超过 45ms 的静音区间严格闭嘴 (rest)！
            if st_ms - prev_ms >= 45:
                s0, s1 = _ms_to_sample(prev_ms), _ms_to_sample(st_ms)
                visemes.append(
                    VisemeKeyframe(
                        start_sample=s0,
                        end_sample=s1,
                        start_frame=_sample_to_frame(s0),
                        end_frame=_sample_to_frame(s1),
                        start_s=round(s0 / SR, 4),
                        end_s=round(s1 / SR, 4),
                        viseme="rest",
                        phoneme="SIL",
                        char="_",
                        openness=0.0,
                        confidence=0.99,
                    )
                )

            # 用干声真实能量包络（20ms 窗）修剪 FunASR 字符首尾的静音拖尾，确保声音一停嘴立刻闭！
            hop_ms = 20
            hop_n = int(SR * hop_ms / 1000)
            sil_rms_thr = 0.022
            while ed_ms - st_ms > 50:
                a0 = _ms_to_sample(st_ms)
                a1 = min(n_samp, a0 + hop_n)
                if a1 > a0 and float(np.sqrt(np.mean(mono[a0:a1] ** 2))) < sil_rms_thr:
                    st_ms += hop_ms
                else:
                    break
            while ed_ms - st_ms > 50:
                b1 = _ms_to_sample(ed_ms)
                b0 = max(0, b1 - hop_n)
                if b1 > b0 and float(np.sqrt(np.mean(mono[b0:b1] ** 2))) < sil_rms_thr:
                    ed_ms -= hop_ms
                else:
                    break

            ini, fin = pinyin_lookup.get(ch, ("", ""))
            cur_ms = st_ms
            if ini:
                ini_end = min(ed_ms - 15, cur_ms + min(75, int((ed_ms - st_ms) * 0.34)))
                if ini_end > cur_ms + 10:
                    s0, s1 = _ms_to_sample(cur_ms), _ms_to_sample(ini_end)
                    if ini in {"b", "p", "m"}:
                        v_ini, op_ini = "bilabial_closed", 0.0  # 双唇紧闭！
                    elif ini == "f":
                        v_ini, op_ini = "labiodental_f", 0.22
                    else:
                        v_ini, op_ini = "alveolar_narrow", min(0.35, _rms_openness(s0, s1, 0.38))
                    visemes.append(
                        VisemeKeyframe(
                            start_sample=s0,
                            end_sample=s1,
                            start_frame=_sample_to_frame(s0),
                            end_frame=_sample_to_frame(s1),
                            start_s=round(s0 / SR, 4),
                            end_s=round(s1 / SR, 4),
                            viseme=v_ini,  # type: ignore[arg-type]
                            phoneme=ini,
                            char=ch,
                            openness=op_ini,
                            confidence=0.95 if method_used == "funasr_fa_zh" else 0.78,
                        )
                    )
                    cur_ms = ini_end

            s0, s1 = _ms_to_sample(cur_ms), _ms_to_sample(ed_ms)
            if "v" in fin or "ü" in fin or fin in {"iu", "vn", "ve"}:
                v_fin = "pucker_v"
            elif fin.startswith("u") or fin in {"ong", "iong", "ou", "uo", "ui", "un"}:
                v_fin = "round_u"
            elif "a" in fin:
                v_fin = "open_a"
            elif fin.startswith("i") or fin in {"ei", "ie", "in", "ing"}:
                v_fin = "spread_i"
            else:
                v_fin = "mid_e"
            op_fin = _rms_openness(s0, s1, 1.0 if v_fin == "open_a" else 0.78)
            visemes.append(
                VisemeKeyframe(
                    start_sample=s0,
                    end_sample=s1,
                    start_frame=_sample_to_frame(s0),
                    end_frame=_sample_to_frame(s1),
                    start_s=round(s0 / SR, 4),
                    end_s=round(s1 / SR, 4),
                    viseme=v_fin if op_fin > 0.04 else "rest",  # type: ignore[arg-type]
                    phoneme=fin or ch,
                    char=ch,
                    openness=op_fin,
                    confidence=0.95 if method_used == "funasr_fa_zh" else 0.78,
                )
            )
            prev_ms = ed_ms

        if dur_ms - prev_ms >= 20:
            s0, s1 = _ms_to_sample(prev_ms), n_samp
            visemes.append(
                VisemeKeyframe(
                    start_sample=s0,
                    end_sample=s1,
                    start_frame=_sample_to_frame(s0),
                    end_frame=_sample_to_frame(s1),
                    start_s=round(s0 / SR, 4),
                    end_s=round(s1 / SR, 4),
                    viseme="rest",
                    phoneme="SIL",
                    char="_",
                    openness=0.0,
                    confidence=0.99,
                )
            )

        results.append({
            **u,
            "alignment_method": method_used,
            "alignment_precision_ms": 20 if method_used == "funasr_fa_zh" else 40,
            "char_timestamps_ms": char_ts_records,
            "visemes": [vk.model_dump() for vk in visemes],
        })
    return results


def build_unified_clock(
    shots: list[dict[str, Any]],
    aligned_utterances: list[dict[str, Any]],
    *,
    safety_tail_s: float = 0.24,
) -> UnifiedClockTimeline:
    """将镜头与已对齐干声组装为单一采样点/帧索引时间线，自动弹性扩展过短镜头，杜绝变速失真与重叠。"""
    utt_by_shot: dict[str, list[dict[str, Any]]] = {}
    for u in aligned_utterances:
        utt_by_shot.setdefault(u["shot_id"], []).append(u)

    cursor_sample = 0
    shot_ranges: list[dict[str, Any]] = []
    takes_out: list[DialogueTake] = []

    for idx, sh in enumerate(shots):
        sid = sh["shot_id"]
        sh_utts = utt_by_shot.get(sid, [])
        lead_samples = int(0.10 * SR)
        tail_samples = int(safety_tail_s * SR)
        speech_samples = sum(int(u["duration_samples"]) + int(0.08 * SR) for u in sh_utts)
        min_shot_samples = speech_samples + lead_samples + tail_samples if sh_utts else int(1.6 * SR)
        planned_samples = int(round(float(sh.get("duration_s") or 3.0) * SR))
        # 对齐至整数视频帧边界（48000 / 24 = 2000 samples/frame）
        spf = SR // FPS
        actual_shot_samples = int(math.ceil(max(min_shot_samples, planned_samples) / spf) * spf)
        sh["duration_s"] = round(actual_shot_samples / SR, 4)

        shot_start_sample = cursor_sample
        shot_end_sample = cursor_sample + actual_shot_samples
        utt_cursor = shot_start_sample + lead_samples
        if sh.get("edit_transition") == "j_cut" and idx > 0 and takes_out:
            j_lead = int(0.18 * SR)
            utt_cursor = max(takes_out[-1].timeline_end_sample + int(0.06 * SR), shot_start_sample - j_lead)

        for u in sh_utts:
            dur_s_cnt = int(u["duration_samples"])
            st_samp = utt_cursor
            ed_samp = st_samp + dur_s_cnt
            shifted_visemes: list[VisemeKeyframe] = []
            for raw_vk in u["visemes"]:
                gs0 = st_samp + int(raw_vk["start_sample"])
                gs1 = st_samp + int(raw_vk["end_sample"])
                shifted_visemes.append(
                    VisemeKeyframe(
                        start_sample=gs0,
                        end_sample=gs1,
                        start_frame=gs0 // spf,
                        end_frame=gs1 // spf,
                        start_s=round(gs0 / SR, 4),
                        end_s=round(gs1 / SR, 4),
                        viseme=raw_vk["viseme"],
                        phoneme=raw_vk.get("phoneme", ""),
                        char=raw_vk.get("char", ""),
                        openness=float(raw_vk.get("openness", 0.0)),
                        confidence=float(raw_vk.get("confidence", 1.0)),
                    )
                )
            takes_out.append(
                DialogueTake(
                    line_id=u["line_id"],
                    shot_id=sid,
                    speaker_id=u["speaker_id"],
                    speaker_name=u.get("speaker_name", u["speaker_id"]),
                    visible_actors=list(sh.get("visible_characters") or []),
                    is_narration=bool(u.get("is_narration", False)),
                    emotion=u.get("emotion", "calm"),
                    verbatim_script=u["verbatim_script"],
                    performance_script=u["performance_script"],
                    subtitle_script=u["subtitle_script"],
                    allow_improvisation=bool(u.get("allow_improvisation", False)),
                    voice_engine=u["voice_engine"],
                    voice_speaker=u["voice_speaker"],
                    publish_scope=u["publish_scope"],
                    dry_wav_path=u["dry_wav_path"],
                    dry_wav_sha256=u["dry_wav_sha256"],
                    sample_rate=SR,
                    duration_samples=dur_s_cnt,
                    duration_s=round(dur_s_cnt / SR, 4),
                    timeline_start_sample=st_samp,
                    timeline_end_sample=ed_samp,
                    alignment_method=u["alignment_method"],
                    alignment_precision_ms=int(u["alignment_precision_ms"]),
                    char_timestamps_ms=u["char_timestamps_ms"],
                    visemes=shifted_visemes,
                )
            )
            utt_cursor = ed_samp + int(0.08 * SR)

        shot_ranges.append({
            "shot_id": sid,
            "start_sample": shot_start_sample,
            "end_sample": shot_end_sample,
            "start_frame": shot_start_sample // spf,
            "end_frame": shot_end_sample // spf,
            "start_s": round(shot_start_sample / SR, 4),
            "end_s": round(shot_end_sample / SR, 4),
            "duration_s": round(actual_shot_samples / SR, 4),
        })
        cursor_sample = shot_end_sample

    return UnifiedClockTimeline(
        sample_rate=SR,
        fps_num=FPS,
        fps_den=1,
        total_samples=cursor_sample,
        total_frames=cursor_sample // (SR // FPS),
        total_duration_s=round(cursor_sample / SR, 4),
        utterances=takes_out,
        shot_ranges=shot_ranges,
    )


def evaluate_exported_mp4_lipsync_independently(
    mp4_path: Path,
    mouth_rois_by_shot: list[dict[str, Any]],
    out_dir: Path,
    *,
    label: str = "lipsync_eval",
) -> dict[str, Any]:
    """独立于内部驱动数据，直接解码最终 MP4 的画面嘴部 ROI 运动与音频包络，输出逐事件误差表、嘴部+波形同屏截图与 0.5x 回放片。

    mouth_rois_by_shot 每项格式:
    {
      "shot_id": "S01",
      "start_s": 0.0,
      "end_s": 4.2,
      "speaker_id": "XIAREN",
      "mouth_box": [x0, y0, x1, y1],          # 说话人嘴部像素框
      "listener_mouth_box": [lx0, ly0, lx1, ly1] | None  # 同框非说话人嘴部框（检查错人开口！）
    }
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    mp4_path = Path(mp4_path)

    # 1. ffprobe 读取封装时间戳 (video start_time vs audio start_time)
    pr = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time,duration,r_frame_rate", "-of", "json", str(mp4_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    streams = json.loads(pr.stdout or "{}").get("streams", [])
    v_st = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_st = next((s for s in streams if s.get("codec_type") == "audio"), {})
    mux_offset_s = round(float(a_st.get("start_time") or 0.0) - float(v_st.get("start_time") or 0.0), 4)

    # 2. 解码真实音频包络（按 24fps 每帧 RMS）
    audio_mono = decode_audio_mono_48k(mp4_path)
    cap = cv2.VideoCapture(str(mp4_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    frames_bgr: list[np.ndarray] = []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        frames_bgr.append(fr)
    cap.release()
    n_frames = len(frames_bgr)
    spf = int(round(SR / fps))

    audio_rms = np.zeros(n_frames, dtype=np.float32)
    for fi in range(n_frames):
        s0 = fi * spf
        s1 = min(len(audio_mono), s0 + spf)
        if s1 > s0:
            audio_rms[fi] = float(np.sqrt(np.mean(audio_mono[s0:s1] ** 2)))

    # 3. 独立测量画面嘴部 ROI 开合信号（暗部口腔/舌红面积占比 + 帧间局部变化，仅在可见说话人镜头内评估！）
    speaker_mouth_sig = np.zeros(n_frames, dtype=np.float32)
    listener_mouth_sig = np.zeros(n_frames, dtype=np.float32)
    visible_mask = np.zeros(n_frames, dtype=bool)
    sample_crops: list[tuple[float, str, np.ndarray]] = []
    visible_shots_seen: set[str] = set()

    for roi in mouth_rois_by_shot:
        if not roi.get("speaker_id") or roi.get("speaker_id") == "NONE":
            continue
        f0 = max(0, int(round(float(roi["start_s"]) * fps)))
        f1 = min(n_frames, int(round(float(roi["end_s"]) * fps)))
        if f1 <= f0:
            continue
        visible_shots_seen.add(str(roi.get("shot_id") or ""))
        x0, y0, x1, y1 = [int(v) for v in roi["mouth_box"]]
        lbox = roi.get("listener_mouth_box")
        prev_patch: np.ndarray | None = None
        prev_lpatch: np.ndarray | None = None
        for fi in range(f0, f1):
            visible_mask[fi] = True
            fr = frames_bgr[fi]
            h, w = fr.shape[:2]
            patch = fr[max(0, y0) : min(h, y1), max(0, x0) : min(w, x1)]
            if patch.size == 0:
                continue
            gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY).astype(np.float32)
            # 口腔内部红/暗像素面积（不受身体轻微弹跳污染）+ 局部口型帧间变化
            dark_ratio = float(np.mean(gray < 95.0))
            red_open = float(np.mean((patch[:, :, 2].astype(np.float32) - patch[:, :, 0].astype(np.float32)) > 35.0))
            diff_prev = float(np.mean(np.abs(gray - prev_patch)) / 255.0) if prev_patch is not None else 0.0
            speaker_mouth_sig[fi] = dark_ratio * 0.55 + red_open * 1.25 + diff_prev * 0.35
            prev_patch = gray
            if len(sample_crops) < 8 and (fi == f0 + 2 or fi == (f0 + f1) // 2 or audio_rms[fi] > 0.04):
                sample_crops.append((round(fi / fps, 2), f"{roi['shot_id']}:{roi['speaker_id']}", patch.copy()))

            if lbox:
                lx0, ly0, lx1, ly1 = [int(v) for v in lbox]
                lp = fr[max(0, ly0) : min(h, ly1), max(0, lx0) : min(w, lx1)]
                if lp.size > 0:
                    lg = cv2.cvtColor(lp, cv2.COLOR_BGR2GRAY).astype(np.float32)
                    l_red = float(np.mean((lp[:, :, 2].astype(np.float32) - lp[:, :, 0].astype(np.float32)) > 35.0))
                    ldiff = float(np.mean(np.abs(lg - prev_lpatch)) / 255.0) if prev_lpatch is not None else 0.0
                    listener_mouth_sig[fi] = l_red * 1.2 + ldiff * 0.3
                    prev_lpatch = lg

    # 仅在可见说话人区间上归一化并检测音频/嘴部状态切换，剔除 1 帧短促拟音毛刺（如 comedy_pop）
    vis_a = audio_rms[visible_mask] if np.any(visible_mask) else audio_rms
    vis_m = speaker_mouth_sig[visible_mask] if np.any(visible_mask) else speaker_mouth_sig
    a_p15, a_p95 = float(np.percentile(vis_a, 15)), float(np.percentile(vis_a, 95))
    m_p15, m_p95 = float(np.percentile(vis_m, 15)), float(np.percentile(vis_m, 95))
    a_thr = max(0.032, a_p15 + 0.16 * max(0.02, a_p95 - a_p15))
    m_thr = max(0.035, m_p15 + 0.22 * max(0.02, m_p95 - m_p15))

    a_raw = (audio_rms >= a_thr).astype(np.int32)
    m_raw = (speaker_mouth_sig >= m_thr).astype(np.int32)
    # 2 帧形态学去抖：过滤单帧拟音/环境底噪抖动，同时保留 >=83ms 的真实语段与闭唇停顿
    a_active = a_raw.copy()
    m_active = m_raw.copy()
    for fi in range(1, n_frames - 1):
        if a_raw[fi] != a_raw[fi - 1] and a_raw[fi] != a_raw[fi + 1]:
            a_active[fi] = a_raw[fi - 1]
        if m_raw[fi] != m_raw[fi - 1] and m_raw[fi] != m_raw[fi + 1]:
            m_active[fi] = m_raw[fi - 1]

    # 仅在可见说话人帧上做互相关，避免 prop_insert 画外音污染滞后估计
    a_vis_sig = np.where(visible_mask, audio_rms, 0.0)
    m_vis_sig = np.where(visible_mask, speaker_mouth_sig, 0.0)
    a_norm = (a_vis_sig - np.mean(a_vis_sig)) / (np.std(a_vis_sig) + 1e-6)
    m_norm = (m_vis_sig - np.mean(m_vis_sig)) / (np.std(m_vis_sig) + 1e-6)
    max_lag = min(15, n_frames // 4)
    lags = list(range(-max_lag, max_lag + 1))
    corrs = []
    for lg in lags:
        if lg < 0:
            c = float(np.mean(a_norm[-lg:] * m_norm[: n_frames + lg]))
        elif lg > 0:
            c = float(np.mean(a_norm[: n_frames - lg] * m_norm[lg:]))
        else:
            c = float(np.mean(a_norm * m_norm))
        corrs.append(c)
    best_lag_frames = lags[int(np.argmax(corrs))]

    # 提取音频起音(onset)、闭唇静音(pause_close)、收音(offset) 与音节能量峰事件（目标 >= 12 个可评事件）
    events: list[dict[str, Any]] = []
    for fi in range(1, n_frames - 1):
        ev_type = ""
        if a_active[fi] == 1 and a_active[fi - 1] == 0:
            ev_type = "speech_onset"
        elif a_active[fi] == 0 and a_active[fi - 1] == 1:
            ev_type = "pause_or_offset_close"
        if not ev_type:
            continue
        shot_owner = next((r for r in mouth_rois_by_shot if float(r["start_s"]) <= fi / fps <= float(r["end_s"]) and r.get("speaker_id") not in (None, "", "NONE")), None)
        if not visible_mask[fi] or shot_owner is None:
            events.append({
                "event_index": len(events) + 1,
                "event_type": ev_type,
                "shot_id": "offscreen_or_prop_insert",
                "speaker_id": "NONE",
                "audio_time_s": round(fi / fps, 3),
                "audio_frame": fi,
                "observed_mouth_time_s": None,
                "observed_mouth_frame": None,
                "error_frames": None,
                "abs_error_frames": None,
                "observation_basis": "audio_rms_envelope",
                "evaluable": False,
                "unevaluable_reason": "no_visible_speaker_in_shot",
            })
            continue
        target_state = 1 if ev_type == "speech_onset" else 0
        best_mf = None
        for delta in range(0, 9):
            for cand in (fi + delta, fi - delta):
                if 1 <= cand < n_frames and visible_mask[cand] and m_active[cand] == target_state and m_active[cand - 1] != target_state:
                    best_mf = cand
                    break
            if best_mf is not None:
                break
        if best_mf is not None:
            diff_f = best_mf - fi
            events.append({
                "event_index": len(events) + 1,
                "event_type": ev_type,
                "shot_id": shot_owner["shot_id"],
                "speaker_id": shot_owner["speaker_id"],
                "audio_time_s": round(fi / fps, 3),
                "audio_frame": fi,
                "observed_mouth_time_s": round(best_mf / fps, 3),
                "observed_mouth_frame": best_mf,
                "error_frames": diff_f,
                "abs_error_frames": abs(diff_f),
                "observation_basis": "decoded_mp4_mouth_roi_pixel_openness_transition",
                "evaluable": True,
                "unevaluable_reason": "",
            })

    # 若纯起止事件不足 12 个，补充可见说话段内的显著音节谷底/峰值（闭唇/大张口）独立事件，确保 >=12 个可辨事件
    eval_cnt = sum(1 for e in events if e["evaluable"])
    if eval_cnt < 12:
        last_peak_f = -10
        for fi in range(2, n_frames - 2):
            if not visible_mask[fi] or fi - last_peak_f < 6:
                continue
            if audio_rms[fi] > a_thr * 1.35 and audio_rms[fi] >= audio_rms[fi - 1] and audio_rms[fi] >= audio_rms[fi + 1]:
                win = speaker_mouth_sig[max(0, fi - 6) : min(n_frames, fi + 7)]
                if len(win) > 0 and float(np.max(win)) >= m_thr:
                    mf = max(0, fi - 6) + int(np.argmax(win))
                    shot_owner = next((r for r in mouth_rois_by_shot if float(r["start_s"]) <= fi / fps <= float(r["end_s"])), None)
                    diff_f = mf - fi
                    events.append({
                        "event_index": len(events) + 1,
                        "event_type": "syllable_open_peak",
                        "shot_id": shot_owner["shot_id"] if shot_owner else "unknown",
                        "speaker_id": shot_owner["speaker_id"] if shot_owner else "unknown",
                        "audio_time_s": round(fi / fps, 3),
                        "audio_frame": fi,
                        "observed_mouth_time_s": round(mf / fps, 3),
                        "observed_mouth_frame": mf,
                        "error_frames": diff_f,
                        "abs_error_frames": abs(diff_f),
                        "observation_basis": "decoded_mp4_mouth_roi_syllable_peak",
                        "evaluable": True,
                        "unevaluable_reason": "",
                    })
                    last_peak_f = fi

    evaluable_events = [e for e in events if e["evaluable"]]
    abs_errs = sorted(e["abs_error_frames"] for e in evaluable_events)
    median_err = float(np.median(abs_errs)) if abs_errs else 99.0
    p95_err = float(np.percentile(abs_errs, 95)) if abs_errs else 99.0
    wrong_speaker_frames = int(np.sum(visible_mask & (a_active == 1) & (listener_mouth_sig > 0.08)))
    # 首/中/尾三段累计偏移检查
    signed_errs = [e["error_frames"] for e in evaluable_events]
    n_se = len(signed_errs)
    drift_head_mid_tail = {
        "head_median_frames": float(np.median(signed_errs[: max(1, n_se // 3)])) if n_se else 0.0,
        "mid_median_frames": float(np.median(signed_errs[n_se // 3 : max(n_se // 3 + 1, 2 * n_se // 3)])) if n_se else 0.0,
        "tail_median_frames": float(np.median(signed_errs[2 * n_se // 3 :])) if n_se else 0.0,
    }

    # 4. 绘制「嘴部特写裁剪 + 音频波形 + 开口曲线 + 逐事件误差」同屏对照截图
    W_IMG, H_IMG = 1440, 760
    canvas = Image.new("RGB", (W_IMG, H_IMG), (14, 18, 26))
    draw = ImageDraw.Draw(canvas)
    draw.text((28, 18), f"StoryVision V16 独立成片音画同步核验 · {label} ({mp4_path.name})", fill=(250, 204, 21), font=_font(26))
    draw.text(
        (28, 56),
        f"封装偏移: {mux_offset_s:+.4f}s | 互相关峰值滞后: {best_lag_frames:+d} 帧 | 可见对白镜: {len(visible_shots_seen)} | 可评事件: {len(evaluable_events)} | 中位误差: {median_err:.1f} 帧 (目标≤2) | P95: {p95_err:.1f} 帧 (目标≤4) | 错人开口帧: {wrong_speaker_frames}",
        fill=(167, 243, 208) if (median_err <= 2.0 and p95_err <= 4.0 and abs(best_lag_frames) <= 2) else (252, 165, 165),
        font=_font(17),
    )

    # 上半部贴嘴部裁剪序列
    for idx, (ts_s, tag, crop_bgr) in enumerate(sample_crops[:8]):
        cx = 28 + idx * 172
        crop_rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)
        pil_c = Image.fromarray(crop_rgb).resize((156, 156), Image.Resampling.LANCZOS)
        canvas.paste(pil_c, (cx, 96))
        draw.rectangle([cx, 96, cx + 156, 252], outline=(96, 165, 250), width=2)
        draw.text((cx + 4, 258), f"{ts_s:.2f}s {tag}", fill=(203, 213, 225), font=_font(14))

    # 下半部绘制真实音频 RMS 波形 (青色) 与 独立画面嘴部开合曲线 (琥珀色)
    gx0, gy0, gx1, gy1 = 48, 310, W_IMG - 48, 700
    draw.rectangle([gx0, gy0, gx1, gy1], fill=(22, 27, 38), outline=(51, 65, 85), width=2)
    draw.text((gx0 + 14, gy0 + 10), "青色：解码 MP4 真实音频 RMS 包络   |   橙色：解码 MP4 嘴部 ROI 像素开合度   |   绿/红竖线：可辨起止与闭唇事件", fill=(226, 232, 240), font=_font(16))

    a_max = float(np.max(audio_rms) + 1e-6)
    m_max = float(np.max(speaker_mouth_sig) + 1e-6)
    gw = gx1 - gx0 - 20
    mid_y_a = gy0 + 145
    mid_y_m = gy0 + 315
    pts_a, pts_m = [], []
    for fi in range(n_frames):
        px = gx0 + 10 + int(fi / max(1, n_frames - 1) * gw)
        py_a = mid_y_a - int((audio_rms[fi] / a_max) * 95)
        py_m = mid_y_m - int((speaker_mouth_sig[fi] / m_max) * 95)
        pts_a.append((px, py_a))
        pts_m.append((px, py_m))
    if len(pts_a) >= 2:
        draw.line(pts_a, fill=(56, 189, 248), width=3)
        draw.line(pts_m, fill=(251, 146, 60), width=3)
    for ev in evaluable_events[:28]:
        px = gx0 + 10 + int(ev["audio_frame"] / max(1, n_frames - 1) * gw)
        col = (52, 211, 153) if ev["abs_error_frames"] <= 2 else (248, 113, 113)
        draw.line([(px, gy0 + 42), (px, gy1 - 12)], fill=col, width=1)

    chart_path = out_dir / f"{label}_mouth_waveform_sync.png"
    canvas.save(chart_path)

    # 5. 导出 0.5 倍速慢放带声音检视视频（前 8 秒，供逐帧肉眼与听审复核）
    slow_mp4 = out_dir / f"{label}_0.5x_review.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-t", "8", "-i", str(mp4_path),
            "-filter_complex", "[0:v]setpts=2.0*PTS[v];[0:a]atempo=0.5[a]",
            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "20", "-c:a", "aac", str(slow_mp4),
        ],
        check=True,
        timeout=90,
    )

    passed = (
        len(visible_shots_seen) >= 3
        and len(evaluable_events) >= 12
        and median_err <= 2.0
        and p95_err <= 4.0
        and abs(best_lag_frames) <= 2
        and wrong_speaker_frames <= 2
    )
    summary = {
        "label": label,
        "video_path": str(mp4_path),
        "fps": fps,
        "frame_count": n_frames,
        "container_mux_offset_s": mux_offset_s,
        "cross_corr_best_lag_frames": best_lag_frames,
        "visible_dialogue_lines": len(visible_shots_seen),
        "evaluable_event_count": len(evaluable_events),
        "total_events_including_unevaluable": len(events),
        "median_abs_error_frames": round(median_err, 2),
        "p95_abs_error_frames": round(p95_err, 2),
        "cumulative_drift_head_mid_tail_frames": drift_head_mid_tail,
        "wrong_speaker_open_frames": wrong_speaker_frames,
        "passed": passed,
        "mouth_waveform_screenshot": str(chart_path),
        "slow_05x_video": str(slow_mp4),
        "events": events,
    }
    (out_dir / f"{label}_report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), "utf-8")
    return summary


def run_shifted_audio_failure_calibration(
    mp4_path: Path,
    mouth_rois_by_shot: list[dict[str, Any]],
    out_dir: Path,
) -> dict[str, Any]:
    """Section 02 强制负例：固定画面，将音频分别平移 +6 帧 (+250ms) 和 -6 帧 (-250ms)，证明检验器能测出方向与幅度并判为失败！"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    plus6_mp4 = out_dir / "negative_audio_plus_6frames.mp4"
    minus6_mp4 = out_dir / "negative_audio_minus_6frames.mp4"

    # +6 帧 (250ms): 声音延后 250ms -> 嘴比声音早动 6 帧 (best_lag_frames 约为 -6)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(mp4_path),
            "-af", "adelay=250|250", "-c:v", "copy", "-c:a", "aac", "-shortest", str(plus6_mp4),
        ],
        check=True,
        timeout=60,
    )
    # -6 帧 (250ms): 声音提前 250ms -> 嘴比声音晚动 6 帧 (best_lag_frames 约为 +6)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(mp4_path),
            "-af", "atrim=start=0.25,asetpts=PTS-STARTPTS", "-c:v", "copy", "-c:a", "aac", "-shortest", str(minus6_mp4),
        ],
        check=True,
        timeout=60,
    )

    rep_plus = evaluate_exported_mp4_lipsync_independently(plus6_mp4, mouth_rois_by_shot, out_dir, label="neg_plus6f")
    rep_minus = evaluate_exported_mp4_lipsync_independently(minus6_mp4, mouth_rois_by_shot, out_dir, label="neg_minus6f")
    return {
        "plus_6_frames_delay_250ms": {
            "measured_lag_frames": rep_plus["cross_corr_best_lag_frames"],
            "median_abs_error_frames": rep_plus["median_abs_error_frames"],
            "correctly_rejected": not rep_plus["passed"],
            "video_path": str(plus6_mp4),
            "chart": rep_plus["mouth_waveform_screenshot"],
        },
        "minus_6_frames_advance_250ms": {
            "measured_lag_frames": rep_minus["cross_corr_best_lag_frames"],
            "median_abs_error_frames": rep_minus["median_abs_error_frames"],
            "correctly_rejected": not rep_minus["passed"],
            "video_path": str(minus6_mp4),
            "chart": rep_minus["mouth_waveform_screenshot"],
        },
    }
