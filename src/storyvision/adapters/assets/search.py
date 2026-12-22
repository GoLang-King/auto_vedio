"""Read-only lookup of the local library and Wikimedia Commons' public API."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
from urllib.parse import urlencode, urlparse
from urllib.request import Request, HTTPRedirectHandler, build_opener

AGENT = "StoryVision/0.2 (https://github.com/JavaKing84/auto_vedio)"
COMMONS = "https://commons.wikimedia.org/w/api.php"
VIDEO = {".mp4", ".webm", ".ogv", ".mov", ".mkv"}
IMAGE = {".jpg", ".jpeg", ".png", ".webp"}
MAX_BYTES = 48 * 1024**2
LICENSES = {
    "cc0": "CC0-1.0", "public domain": "Public Domain",
    **{f"cc by {v}": f"CC-BY-{v}" for v in ("2.0", "2.5", "3.0", "4.0")},
}


@dataclass(frozen=True)
class Asset:
    title: str
    provider: str
    kind: str
    license: str
    page: str = ""
    author: str = ""
    license_url: str = ""
    url: str = ""
    path: Path | None = None
    width: int = 0
    height: int = 0
    duration: float = 0
    keywords: str = ""


def _text(value: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", value)).split())


def _trusted_url(url: str) -> bool:
    p = urlparse(url)
    return p.scheme == "https" and p.netloc in {"commons.wikimedia.org", "upload.wikimedia.org"}


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _trusted_url(newurl):
            raise ValueError("素材地址跳转到非 Wikimedia 域")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    if not _trusted_url(url):
        raise ValueError("素材地址不在 Wikimedia 域")
    return build_opener(_Redirect()).open(Request(url, headers={"User-Agent": AGENT}), timeout=20)


class CommonsSearchBusy(ValueError):
    """The upstream search backend has reported temporary overload."""


def commons_search(query: str, *, limit: int = 8, kind: str = "video") -> list[Asset]:
    props = "url|mime|extmetadata|size"
    params = dict(action="query", format="json", formatversion=2,
                  generator="search", gsrsearch=f"{query} filetype:{kind if kind == 'video' else 'bitmap'}",
                  gsrnamespace=6, gsrlimit=limit, prop="imageinfo", iiprop=props)
    if kind == "image":
        params["iiurlwidth"] = 960
    with _open(COMMONS + "?" + urlencode(params)) as response:
        payload = json.loads(response.read(3_000_000))
    if payload.get("error", {}).get("code") == "cirrussearch-too-busy-error":
        raise CommonsSearchBusy("cirrussearch-too-busy-error")
    if "error" in payload:
        raise ValueError(f"Wikimedia 检索失败：{payload['error'].get('code', 'unknown')}")
    candidates = []
    for entry in sorted(payload.get("query", {}).get("pages", []), key=lambda x: x.get("index", 0)):
        for info in entry.get("imageinfo", [])[:1]:
            meta = info.get("extmetadata", {})
            def field(key):
                return _text(str(meta.get(key, {}).get("value", "")))
            lic = LICENSES.get(field("LicenseShortName").lower())
            # 保守选择可改编且无需另行处理同方式共享的子集；未知、NC、ND、SA 跳过。
            if not lic or field("Restrictions"):
                continue
            mime = info.get("mime", "")
            if not mime.startswith(kind + "/"):
                continue
            url = info.get("thumburl", info.get("url", "")) if kind == "image" else info.get("url", "")
            if not _trusted_url(url) or (kind == "video" and info.get("size", MAX_BYTES + 1) > MAX_BYTES):
                continue
            page = info.get("descriptionurl", "")
            author = field("Artist")
            lic_url = field("LicenseUrl")
            if not _trusted_url(page):
                continue
            if lic.startswith("CC-BY-") and (
                not author or not lic_url.startswith(("https://creativecommons.org/licenses/by/",
                                                      "http://creativecommons.org/licenses/by/"))
            ):
                continue
            if lic == "CC0-1.0" and not lic_url:
                lic_url = "https://creativecommons.org/publicdomain/zero/1.0/"
            title = entry["title"].removeprefix("File:")
            candidates.append(Asset(title, "wikimedia", kind, lic, page, author, lic_url, url,
                                    width=int(info.get("width") or 0), height=int(info.get("height") or 0),
                                    duration=float(info.get("duration") or 0),
                                    keywords=field("ImageDescription")[:500]))
    return candidates



def openverse_images(query: str, *, limit: int = 8) -> list[Asset]:
    """Search indexed image attribution pages; never fetch upstream media."""
    params = urlencode(dict(q=query, page_size=limit, license="cc0,pdm,by",
                            mature="false"))
    req = Request("https://api.openverse.org/v1/images/?" + params, headers={"User-Agent": AGENT})
    # Do not follow the index to third-party asset hosts server-side.
    with build_opener(_Redirect()).open(req, timeout=12) as response:
        payload = json.loads(response.read(1_000_000))
    rows = []
    for item in payload.get("results", []):
        license_code = item.get("license")
        version = item.get("license_version")
        if license_code == "by" and version in ("2.0", "2.5", "3.0", "4.0"):
            license_name = LICENSES[f"cc by {version}"]
            license_url = f"https://creativecommons.org/licenses/by/{version}/"
        elif license_code == "cc0" and version == "1.0":
            license_name, license_url = "CC0-1.0", "https://creativecommons.org/publicdomain/zero/1.0/"
        elif license_code == "pdm" and version == "1.0":
            license_name, license_url = "Public Domain Mark", "https://creativecommons.org/publicdomain/mark/1.0/"
        else:
            continue
        title = item.get("title") or ""
        author = item.get("creator") or ""
        page = item.get("foreign_landing_url") or ""
        parsed = urlparse(page)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or
                not title.strip() or (license_code == "by" and not author.strip())):
            continue
        rows.append(Asset(_text(title), "openverse", "image", license_name, page,
                          _text(author), license_url))
    return rows

def local_assets(root: Path, *, own: bool = False) -> list[Asset]:
    root = root.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("本地素材入口必须是目录")
    index = root / "assets.json"
    declared = json.loads(index.read_text("utf-8")) if index.is_file() else {}
    result = []
    for path in sorted(root.rglob("*")):
        if len(result) >= 1000:
            break
        suffix = path.suffix.lower()
        if not path.is_file() or not path.resolve().is_relative_to(root) or suffix not in VIDEO | IMAGE:
            continue
        name = path.relative_to(root).as_posix()
        meta = declared.get(name, {})
        if not own and meta.get("license") not in {*LICENSES.values(), "user-owned"}:
            continue
        law = meta.get("license") or "user-owned"
        if law.startswith("CC-BY-") and not all(meta.get(k) for k in ("author", "source", "license_url")):
            continue
        result.append(Asset(meta.get("title", path.stem), "local", "video" if suffix in VIDEO else "image",
                            law, meta.get("source", ""), meta.get("author", ""), meta.get("license_url", ""),
                            path=path, keywords=meta.get("keywords", "")))
    return result


def materialize(asset: Asset, folder: Path) -> Path:
    if asset.path:
        return asset.path
    suffix = Path(urlparse(asset.url).path).suffix.lower()
    if suffix not in VIDEO | IMAGE:
        suffix = ".jpg" if asset.kind == "image" else ".webm"
    folder.mkdir(parents=True, exist_ok=True)
    name = folder / (sha256(asset.url.encode()).hexdigest()[:24] + suffix)
    if name.is_file() and 0 < name.stat().st_size <= MAX_BYTES:
        return name
    part = name.with_name(name.name + ".part")
    try:
        with _open(asset.url) as response, part.open("wb") as out:
            size = 0
            for data in iter(lambda: response.read(256 * 1024), b""):
                size += len(data)
                if size > MAX_BYTES:
                    raise ValueError("素材超过单个 48 MiB 下载上限")
                out.write(data)
            if size == 0:
                raise ValueError("素材响应无数据")
        part.replace(name)
    finally:
        part.unlink(missing_ok=True)
    return name
