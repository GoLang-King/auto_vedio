# Third-party notices

## a_bogus / SM3 signing code

`src/storyvision/adapters/crawlers/abogus.py` and
`src/storyvision/adapters/crawlers/_sm3.py` are adapted from:

- `Evil0ctal/Douyin_TikTok_Download_API` (`src/dtk/signing/native/abogus.py`,
  `sm3.py`) — Apache License 2.0, <https://github.com/Evil0ctal/Douyin_TikTok_Download_API>
- `SeaWork-Labs/douyin-downloader` (`scripts/aBogus.py`, `scripts/sm3.py`) —
  interface adaptation, Apache License 2.0

The signing algorithm is unchanged; this project only adjusts imports and
integrates it with the StoryVision crawler. Apache License 2.0 text:
<https://www.apache.org/licenses/LICENSE-2.0>
