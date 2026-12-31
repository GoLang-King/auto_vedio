"""Browser-compatible previews, independent from full-resolution downloads."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import tempfile
import threading
import urllib.parse
from contextlib import closing
from pathlib import Path

SITES = {"douyin": ("douyin.com", "iesdouyin.com"), "bilibili": ("bilibili.com", "b23.tv"),
         "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com")}
_LOCKS = [threading.Lock() for _ in range(16)]


def history_bin(root: Path, scope: str, ids=(), restore=False):
    """Tombstones only. A project ID is never used as a filesystem path."""
    if scope not in {"novel", "materials", "production", "episodes"}:
        raise ValueError("未知工作台")
    if any(not isinstance(i, str) or not 0 < len(i) <= 180 for i in ids):
        raise ValueError("项目编号无效")
    with closing(sqlite3.connect(root / "history.sqlite")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS trash (scope TEXT, id TEXT, PRIMARY KEY(scope,id))")
        sql = "DELETE FROM trash WHERE scope=? AND id=?" if restore else "INSERT OR IGNORE INTO trash VALUES (?,?)"
        db.executemany(sql, [(scope, item) for item in ids])
        return {"ids": [r[0] for r in db.execute("SELECT id FROM trash WHERE scope=? ORDER BY id", (scope,))]}


def validate_site(url, provider):
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    if (parsed.scheme not in {"http", "https"} or parsed.username is not None or parsed.port not in {None, 80, 443}
            or not any(host == root or host.endswith("." + root) for root in SITES.get(provider, ()))):
        raise ValueError("请使用勾选平台的有效视频页面链接")


def encode_preview(source: Path, dest: Path):
    """Never serve a partial file. Re-encode even WebM/AV1 into seekable AVC."""
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-y", "-protocol_whitelist", "file,pipe",
                    "-i", str(source), "-t", "90", "-map", "0:v:0", "-map", "0:a:0?", "-vf",
                    "scale=w='min(854,iw)':h='min(854,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
                    "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                    "-c:a", "aac", "-movflags", "+faststart", str(dest)],
                   check=True, timeout=150, capture_output=True)
    meta = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(dest)], timeout=10))
    if not any(s.get("codec_name") == "h264" and float(s.get("duration", 0)) > 0 for s in meta["streams"]):
        raise ValueError("上游没有返回可播放画面")


def prepare_preview(cache: Path, provider: str, url: str, stream_url: str) -> Path:
    from storyvision.v16.sourcing_extraction import PROXY_URL, validate_external_url_safe
    validate_site(url, provider)
    validate_external_url_safe(url)
    key = hashlib.sha256(f"{provider}:{url}".encode()).hexdigest()
    cache.mkdir(exist_ok=True, parents=True)
    target = cache / f"avc_{key}.mp4"
    with _LOCKS[int(key[0], 16)]:
        if target.is_file() and target.stat().st_size:
            return target
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            root = Path(tmp)
            out = root / "preview.mp4"
            if provider == "douyin":
                import requests
                from storyvision.adapters.crawlers import douyin
                candidates = [stream_url] if stream_url else []
                for phase in range(2):
                    if phase:
                        candidates = list(douyin.resolve_url(url).get("stream_urls") or [])
                    for link in candidates[:3]:
                        try:
                            with requests.Session() as client:
                                client.trust_env = False
                                for _ in range(5):
                                    validate_external_url_safe(link)
                                    host = urllib.parse.urlsplit(link).hostname or ""
                                    if not any(host == d or host.endswith("." + d) for d in
                                               ("douyin.com","douyinvod.com","bytecdn.cn","zjcdn.com","byteimg.com","snssdk.com","ibytedtos.com","bytedance.com")):
                                        raise ValueError("非抖音视频源")
                                    with client.get(link, stream=True, allow_redirects=False, timeout=15,
                                                    headers={"Referer":"https://www.douyin.com/","User-Agent":"Mozilla/5.0 (Linux; Android 13)"}) as r:
                                        if r.is_redirect:
                                            link = urllib.parse.urljoin(link, r.headers["Location"])
                                            continue
                                        r.raise_for_status()
                                        with (root / "source").open("wb") as f:
                                            for chunk in r.iter_content(262144):
                                                if f.tell()+len(chunk)>256*1024*1024:
                                                    raise ValueError("视频过大，请用仅下载")
                                                f.write(chunk)
                                        encode_preview(root / "source", out)
                                        out.replace(target)
                                        return target
                        except (requests.RequestException, ValueError, subprocess.SubprocessError):
                            continue
                raise ValueError("抖音预览失败，请更新分享链接或检查登录状态")
            import yt_dlp
            from yt_dlp.utils import download_range_func
            options = dict(format="bv[height<=480]+ba/b[height<=480]/bv+ba/b", noplaylist=True,
                           outtmpl=str(root / "source.%(ext)s"), merge_output_format="mkv",
                           socket_timeout=18, retries=1, quiet=True, no_warnings=True,
                           download_ranges=download_range_func(None, [(0, 90)]))
            if provider == "youtube" and PROXY_URL:
                options["proxy"] = PROXY_URL
            if provider == "bilibili":
                options["http_headers"] = {"Referer": "https://www.bilibili.com/"}
            with yt_dlp.YoutubeDL(options) as ydl:
                ydl.download([url])
            sources = [p for p in root.glob("source.*") if p.suffix in {".mp4",".webm",".mkv",".mov",".flv"}]
            if not sources:
                raise ValueError("平台未返回有效视频")
            encode_preview(max(sources, key=lambda p:p.stat().st_size), out)
            out.replace(target)
            return target
