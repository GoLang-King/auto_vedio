#!/usr/bin/env bash
# Boot/user-service entry point: StoryVision web workbench with dGPU pinning & duplicate-process guard.
# Single formal workbench on 127.0.0.1:8767.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

set -a
# shellcheck disable=SC1091
. "$ROOT/deploy/gpu-offload.env"
set +a

export HOME="${HOME:-/home/user}"
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
export PYTHONUNBUFFERED=1
export STORYVISION_WEB_PORT="${STORYVISION_WEB_PORT:-8767}"
export STORYVISION_GPU_IDLE_UNLOAD_S="${STORYVISION_GPU_IDLE_UNLOAD_S:-180}"
export STORYVISION_AUTO_EFFECTS="${STORYVISION_AUTO_EFFECTS:-0}"

LOCK_DIR="$HOME/.cache/storyvision"
mkdir -p "$LOCK_DIR"
LOCK_FILE="$LOCK_DIR/storyvision-web-${STORYVISION_WEB_PORT}.lock"

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "[start-storyvision] ERROR: 端口 ${STORYVISION_WEB_PORT} 的 StoryVision 工作台实例已在运行，拒绝启动重复进程。" >&2
  exit 1
fi

echo "[start-storyvision] Launching single formal workbench on 127.0.0.1:${STORYVISION_WEB_PORT} (idle GPU unload=${STORYVISION_GPU_IDLE_UNLOAD_S}s)"
exec "$ROOT/run_demo.sh" web
