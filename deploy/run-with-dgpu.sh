#!/usr/bin/env bash
# Run any command (e.g. `tela render ...`) with the NVIDIA dGPU pinned.
# Usage: ./deploy/run-with-dgpu.sh tela doctor
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
set -a
# shellcheck disable=SC1091
. "$ROOT/deploy/gpu-offload.env"
set +a

export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export LD_LIBRARY_PATH="$HOME/.local/lib/tela/lib:${LD_LIBRARY_PATH:-}"

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <command> [args...]" >&2
  exit 2
fi
exec "$@"
