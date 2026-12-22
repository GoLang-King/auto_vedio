"""Media sourcing adapters: curated wrappers around mature open-source crawlers.

Grounded in well-known community projects instead of bespoke scrapers:
- go-music-dl (guohuiyuan/go-music-dl) for NetEase / QQ / Soda / Bilibili music
- go-novel-dl (guohuiyuan/go-novel-dl) for multi-source novel search & chapters
- yt-dlp (yt-dlp/yt-dlp) for full movies and platform clips
- QQ Music direct search/vkey endpoint as a fallback when go-music-dl's QQ source is stale
"""
from .base import CrawlerError  # noqa: F401
