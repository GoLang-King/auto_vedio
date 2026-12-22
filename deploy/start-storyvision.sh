#!/usr/bin/env bash
# Boot/user-service entry point: StoryVision web workbench with dGPU pinning.
# Uses the project's documented ./run_demo.sh web entry (uvicorn on 127.0.0.1:8767).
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

exec "$ROOT/run_demo.sh" web
