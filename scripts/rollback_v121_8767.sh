#!/usr/bin/env bash
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PREVIOUS="${1:-22de2eb}"
ROLLBACK_DIR="/tmp/storyvision-rollback-${PREVIOUS}"
CURRENT_PID="$(ps -eo pid,args | awk '$0 ~ /uvicorn storyvision.api.app:app --host 127.0.0.1 --port 8767/ && $0 !~ /awk/ {print $1; exit}')"
if [[ -n "${CURRENT_PID}" ]]; then
  kill -TERM "${CURRENT_PID}" || true
  for _ in $(seq 1 30); do
    kill -0 "${CURRENT_PID}" 2>/dev/null || break
    sleep 1
  done
fi
if [[ ! -d "${ROLLBACK_DIR}" ]]; then
  git -C "${REPO}" worktree add --detach "${ROLLBACK_DIR}" "${PREVIOUS}"
fi
cd "${ROLLBACK_DIR}"
setsid "${REPO}/.venv/bin/python" -m uvicorn storyvision.api.app:app --host 127.0.0.1 --port 8767 --lifespan off </dev/null >/tmp/storyvision-rollback-8767.log 2>&1 &
for _ in $(seq 1 30); do
  curl -fsS http://127.0.0.1:8767/ >/dev/null && exit 0
  sleep 1
done
exit 1
