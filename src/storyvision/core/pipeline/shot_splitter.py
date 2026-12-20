"""AI 自动剪辑：从抖音/B站等平台搜索他人已剪辑视频 → 强制去水印 → 自动拆镜入库。

支持两种来源：
1. 关键词搜索：B站匿名搜索他人剪辑/混剪/短片；抖音在配置 Cookie 时支持关键词搜索；
2. 直接粘贴视频链接：支持抖音/B站/YouTube 等任意 yt-dlp 支持的视频链接。

下载后的视频强制先执行去水印，再按 FFmpeg 场景切点自动拆分为独立单镜 MP4
存入 media_bin，并生成缩略图供前端勾选、调入出点与二次拼装。
"""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
from typing import Any
from uuid import uuid4

from storyvision.adapters.crawlers.base import UA, CrawlerError, clean_text, external_session, extract_url
from storyvision.adapters.crawlers.visual_refs import _douyin_search, _fmt_duration
from storyvision.core.editors import assemble as ed
from storyvision.core.editors.dewatermark import dewatermark_video

_EDIT_BILI_EXCLUDE = re.compile(r"(?:网课|公开课|直播录播|全集录屏|无损纯音乐|白噪音|睡前助眠)", re.I)


def _parse_duration_sec(raw: Any) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw or "").strip()
    if not text:
        return 0.0
    if text.isdigit():
        return float(text)
    parts = [int(p) for p in text.split(":") if p.isdigit()]
    if len(parts) == 2:
        return float(parts[0] * 60 + parts[1])
    if len(parts) == 3:
        return float(parts[0] * 3600 + parts[1] * 60 + parts[2])
    return 0.0


def _bili_edit_search(query: str, limit: int) -> tuple[list[dict], dict]:
    """在 B 站搜索他人已剪辑的成片/混剪/Vlog 视频（不排除混剪，只排除网课与长录播）。"""
    provider = {"key": "bilibili", "label": "哔哩哔哩", "status": "ok", "count": 0, "message": ""}
    try:
        from storyvision.adapters.crawlers.movies import _bili_search_raw
        items = _bili_search_raw(query)
    except Exception as exc:
        provider.update(status="error", message=f"B站搜索失败：{str(exc)[:140]}")
        return [], provider

    rows: list[dict] = []
    for item in items:
        bvid = str(item.get("bvid") or "").strip()
        if not bvid:
            continue
        title = clean_text(re.sub(r"<[^>]+>", "", str(item.get("title") or "")), 160)
        if not title or _EDIT_BILI_EXCLUDE.search(title):
            continue
        dur = _parse_duration_sec(item.get("duration"))
        if dur and not (6 <= dur <= 900):
            continue
        cover = str(item.get("pic") or "").strip()
        if cover.startswith("//"):
            cover = "https:" + cover
        rows.append({
            "id": f"bili-{bvid}",
            "source": "bilibili",
            "source_label": "哔哩哔哩",
            "title": title,
            "uploader": clean_text(item.get("author") or "", 80),
            "duration": dur,
            "duration_text": _fmt_duration(dur) if dur else "",
            "cover": cover,
            "url": f"https://www.bilibili.com/video/{bvid}",
            "description": clean_text(item.get("description") or "", 180),
        })
        if len(rows) >= limit:
            break
    provider["count"] = len(rows)
    if not rows:
        provider["status"] = "empty"
    return rows, provider


def search_platform_edits(query: str, *, sources: list[str] | None = None, limit: int = 10) -> dict[str, Any]:
    """搜索抖音、B站等平台上别人剪辑好的视频（或直接识别粘贴的视频链接）。"""
    q = (query or "").strip()
    if not q:
        raise CrawlerError("请输入搜索关键词，或粘贴抖音/B站视频链接", status_code=422)
    limit = max(2, min(int(limit or 10), 20))
    link = extract_url(q)
    if link:
        low = link.lower()
        src = "douyin" if ("douyin.com" in low or "iesdouyin.com" in low) else (
            "bilibili" if "bilibili.com" in low or "b23.tv" in low else "url")
        label = {"douyin": "抖音链接", "bilibili": "哔哩哔哩链接", "url": "外部视频链接"}[src]
        return {
            "query": q,
            "results": [{
                "id": "url-" + uuid4().hex[:8],
                "source": src,
                "source_label": label,
                "title": f"直链视频（{label}）",
                "uploader": "",
                "duration": 0,
                "duration_text": "自动检测",
                "cover": "",
                "url": link,
                "description": "将自动下载、去水印并按镜头切点拆分成可剪素材。",
            }],
            "providers": [{"key": src, "label": label, "status": "ok", "count": 1, "message": ""}],
            "warnings": [],
        }

    chosen = [s for s in (sources or ["bilibili", "douyin"]) if s in {"bilibili", "douyin"}] or ["bilibili", "douyin"]
    results: list[dict] = []
    providers: list[dict] = []
    warnings: list[str] = []
    if "bilibili" in chosen:
        rows, prov = _bili_edit_search(q, limit)
        results.extend(rows)
        providers.append(prov)
        if prov["message"]:
            warnings.append(prov["message"])
    if "douyin" in chosen:
        rows, prov = _douyin_search(q, limit)
        # 统一字段格式
        for r in rows:
            results.append({
                "id": r.get("id") or ("dy-" + uuid4().hex[:8]),
                "source": "douyin",
                "source_label": "抖音",
                "title": r.get("title") or "抖音视频",
                "uploader": r.get("uploader") or "",
                "duration": float(r.get("duration") or 0),
                "duration_text": r.get("duration_text") or _fmt_duration(float(r.get("duration") or 0)),
                "cover": r.get("cover") or "",
                "url": r.get("reference_url") or r.get("url") or "",
                "description": r.get("description") or "",
            })
        providers.append(prov)
        if prov["message"] and not results:
            warnings.append(prov["message"])
    return {"query": q, "results": results[:limit], "providers": providers, "warnings": warnings}


def detect_shot_boundaries(
    video: Path, *, duration: float, threshold: float = 0.28,
    min_shot_s: float = 1.6, max_shot_s: float = 7.5, max_shots: int = 8,
) -> list[tuple[float, float]]:
    """用真实 FFmpeg 场景切点检测把他人剪辑好的视频拆成干净的单镜时间区间。"""
    if duration < 1.2:
        return [(0.0, max(0.8, round(duration, 2)))]
    scan = min(duration, 180.0)
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-t", str(scan), "-i", str(video),
         "-an", "-vf", f"fps=5,scale=160:-2,select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
        capture_output=True, text=True, errors="replace", timeout=90,
    )
    raw_cuts = [float(t) for t in re.findall(r"pts_time:([\d.]+)", proc.stderr) if 0.35 < float(t) < scan - 0.35]
    # 合并间隔过短的切点，避免碎镜
    points = [0.0]
    for t in sorted(raw_cuts):
        if t - points[-1] >= min_shot_s:
            points.append(round(t, 2))
    if scan - points[-1] < min_shot_s and len(points) > 1:
        points[-1] = round(scan, 2)
    else:
        points.append(round(scan, 2))

    # 切分过长单镜，保证节奏可控
    windows: list[tuple[float, float]] = []
    for a, b in zip(points, points[1:]):
        if b - a <= max_shot_s:
            if b - a >= 1.0:
                windows.append((round(a, 2), round(b, 2)))
        else:
            cur = a
            while cur < b - 1.0:
                nxt = min(b, round(cur + min(4.5, max_shot_s), 2))
                if b - nxt < 1.2:
                    nxt = b
                windows.append((round(cur, 2), round(nxt, 2)))
                cur = nxt
                if cur >= b - 0.1:
                    break

    # 若原片切点极少，确保至少拆出合理片段数
    if len(windows) == 1 and scan >= 6.0:
        step = round(min(4.5, scan / 3.0), 2)
        windows = []
        cur = 0.0
        while cur < scan - 1.0 and len(windows) < max_shots:
            end = min(scan, round(cur + step, 2))
            windows.append((round(cur, 2), round(end, 2)))
            cur = end

    # 均匀抽样到最多 max_shots 镜，覆盖开头、中段与结尾
    if len(windows) > max_shots:
        idxs = [round(i * (len(windows) - 1) / (max_shots - 1)) for i in range(max_shots)]
        windows = [windows[i] for i in dict.fromkeys(idxs)]
    return windows


def split_video_into_shots(
    video: Path,
    bin_dir: Path,
    *,
    title: str = "平台素材",
    platform: str = "",
    dewatermark: bool = True,
    max_shots: int = 8,
) -> dict[str, Any]:
    """对单条视频先强制去水印，再按切点拆分成独立单镜 MP4 + 缩略图写入 bin_dir。"""
    video = Path(video).resolve()
    bin_dir = Path(bin_dir).resolve()
    bin_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir = bin_dir / "_thumbs"
    thumbs_dir.mkdir(exist_ok=True)

    dw_info: dict[str, Any] = {"applied": False, "regions": [], "edge_crop": False}
    clean_source = video
    if dewatermark:
        clean_path = bin_dir / f"_clean_{uuid4().hex[:8]}.mp4"
        dw_info = dewatermark_video(video, clean_path, platform=platform, force_edge_clean=True)
        clean_source = clean_path

    try:
        duration = ed.probe_duration(clean_source)
        windows = detect_shot_boundaries(clean_source, duration=duration, max_shots=max_shots)
        safe_base = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", (title or "clip"))[:24].strip("_") or "clip"
        shots_out: list[dict[str, Any]] = []
        has_audio = any(s.get("codec_type") == "audio" for s in ed.probe_streams(clean_source))
        for idx, (a, b) in enumerate(windows, 1):
            seg_dur = round(max(0.8, b - a), 2)
            fname = f"{uuid4().hex[:8]}-{safe_base}-S{idx:02d}.mp4"
            out_mp4 = bin_dir / fname
            cmd = [
                "ffmpeg", "-y", "-hide_banner", "-nostdin", "-v", "error",
                "-ss", f"{a:.3f}", "-i", str(clean_source), "-t", f"{seg_dur:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
            ]
            if has_audio:
                cmd.extend(["-c:a", "aac", "-ar", "48000", "-ac", "2"])
            else:
                cmd.append("-an")
            cmd.extend(["-movflags", "+faststart", str(out_mp4)])
            proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=90)
            if proc.returncode != 0 or not out_mp4.is_file() or out_mp4.stat().st_size < 1024:
                out_mp4.unlink(missing_ok=True)
                continue
            thumb_name = f"{out_mp4.stem}.jpg"
            thumb_path = thumbs_dir / thumb_name
            subprocess.run(
                ["ffmpeg", "-y", "-hide_banner", "-nostdin", "-v", "error",
                 "-ss", f"{min(0.4, seg_dur / 3):.2f}", "-i", str(out_mp4),
                 "-frames:v", "1", "-vf", "scale=320:-2", str(thumb_path)],
                capture_output=True, timeout=20,
            )
            actual_dur = round(ed.probe_duration(out_mp4), 2)
            shots_out.append({
                "file": fname,
                "shot_index": idx,
                "title": f"{title[:24]} · 镜头 {idx:02d}",
                "source_start": a,
                "source_end": b,
                "duration": actual_dur,
                "thumb": thumb_name if thumb_path.is_file() else "",
                "dewatermarked": bool(dw_info.get("applied")),
            })
        if not shots_out:
            raise ValueError("未能从该视频拆出有效镜头，请换一条视频尝试")
        return {
            "source_title": title,
            "source_duration": round(duration, 2),
            "platform": platform,
            "dewatermark": dw_info,
            "shots": shots_out,
        }
    finally:
        if clean_source != video and clean_source.is_file():
            clean_source.unlink(missing_ok=True)


def import_platform_video_and_split(
    url: str,
    bin_dir: Path,
    *,
    source: str = "",
    title: str = "",
    dewatermark: bool = True,
    max_shots: int = 8,
) -> dict[str, Any]:
    """下载平台视频，强制去水印并自动拆分成多个独立单镜放入 bin_dir。"""
    from storyvision.adapters.crawlers.movies import _ytdlp_download

    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        raise CrawlerError("视频链接无效", status_code=422)
    dl_dir = bin_dir / f"_dl_{uuid4().hex[:8]}"
    dl_dir.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": UA}
    plat = (source or "").lower()
    downloaded = None
    if "douyin.com" in url.lower() or "iesdouyin.com" in url.lower() or plat == "douyin":
        # No-login direct route: public share-page resolver + curl_cffi stream
        # download (direct CDN/snssdk play URL, no yt-dlp cookie wall).
        from storyvision.adapters.crawlers import douyin
        from storyvision.adapters.crawlers.net import download_media

        plat = "douyin"
        try:
            card = douyin.resolve_url(url)
            streams = list(card.get("stream_urls") or [])
            if streams:
                downloaded = download_media(
                    streams, dl_dir, prefix="platform",
                    headers={"Referer": "https://www.douyin.com/", "Accept": "*/*"},
                    mobile=True,
                )
        except CrawlerError:
            downloaded = None
    if "bilibili.com" in url.lower() or "b23.tv" in url.lower() or plat == "bilibili":
        headers["Referer"] = "https://www.bilibili.com/"
        fmt = "bv*[height<=720]+ba/b[height<=720]/bv*+ba/b"
        plat = "bilibili"
    elif plat != "douyin":
        fmt = "best[height<=720]/best"
        plat = plat or "platform"
    try:
        if downloaded is None:
            if plat == "douyin":
                fmt = "best[height<=720]/best"
            downloaded = _ytdlp_download(url, dl_dir, fmt=fmt, headers=headers, prefix="platform")
        return split_video_into_shots(
            downloaded, bin_dir, title=title or "平台剪辑视频", platform=plat,
            dewatermark=dewatermark, max_shots=max_shots,
        )
    finally:
        import shutil
        shutil.rmtree(dl_dir, ignore_errors=True)
