#!/usr/bin/env bash
# StoryVision 一键生产：故事文本 → 成片 + QC
#
#   ./run_demo.sh [故事文件] [产物目录]
#
# 依赖：tela（~/.local/bin）、ffmpeg/ffprobe、edge-tts（.venv 内）、
#       本地 LLM relay（127.0.0.1:8899）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STORY="${1:-$ROOT/artifacts/overnight_demo/input/story.txt}"
WORKDIR="${2:-$ROOT/artifacts/overnight_demo}"

cd "$ROOT"

# tela 依赖自带的 CUDA 运行时库
export LD_LIBRARY_PATH="$HOME/.local/lib/tela/lib:${LD_LIBRARY_PATH:-}"

echo "== 环境自检 =="
"$ROOT/.venv/bin/python" - <<'PY'
from storyvision.plugins import autoload_plugins, registry
from storyvision.plugins.tts_edge import EdgeTTSBackend
autoload_plugins()
print("  video:", registry.names("video_backend"))
print("  image:", registry.names("image_backend"))
print("  tts  :", registry.names("tts_backend"))
img = registry.get("image_backend", "tela")()
print("  tela 可执行:", img.health(), img.tela_bin)
print("  edge-tts 可用:", EdgeTTSBackend().health())
PY

echo "== 开始生产 =="
exec "$ROOT/.venv/bin/storyvision" produce "$STORY" \
  --title "老宅的灯" \
  --workdir "$WORKDIR" \
  --task-id overnight \
  --width 480 --height 864 \
  --image-steps 6
