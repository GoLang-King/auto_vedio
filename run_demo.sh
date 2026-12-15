#!/usr/bin/env bash
# Run from a checkout. Installs project dependencies only if the local environment is missing.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
PY="${STORYVISION_PYTHON:-.venv/bin/python}"
if ! "$PY" -c 'import storyvision,fastapi,uvicorn' 2>/dev/null; then
  if [[ "$PY" == .venv/bin/python && ! -x "$PY" ]]; then python3 -m venv .venv; fi
  "$PY" -m pip install -e '.[web]'
fi
command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null || {
  echo "需要 FFmpeg 和 ffprobe。Ubuntu: sudo apt install ffmpeg" >&2
  exit 1
}
export LD_LIBRARY_PATH="$HOME/.local/lib/tela/lib:${LD_LIBRARY_PATH:-}"
case "${1:-web}" in
  web)
    shift || true
    exec "$PY" -m uvicorn storyvision.api.app:app --host 127.0.0.1 --port "${STORYVISION_WEB_PORT:-8767}" "$@"
    ;;
  novel)
    shift
    exec "$PY" -m storyvision.cli.main produce "${1:-examples/lighthouse.txt}" \
      --workdir "${2:-artifacts/demo-novel}" --title "${3:-灯塔的第一束光}" --profile 480p
    ;;
  material)
    shift
    exec "$PY" -m storyvision.cli.main material-edit "${1:-瀑布}" --workdir "${2:-artifacts/demo-material}"
    ;;
  *)
    echo '用法：./run_demo.sh [web|novel [原文] [制作目录] [片名]|material [主题] [输出目录]]' >&2
    exit 2
    ;;
esac
