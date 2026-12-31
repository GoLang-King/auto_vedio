#!/usr/bin/env bash
# Run on the StoryVision host from a clean, fast-forwarded develop checkout.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
[[ $(git branch --show-current) == develop && -z $(git status --porcelain --untracked-files=no) ]] || { echo '请先保存本地修改并同步 develop';exit 1; }
command -v ss >/dev/null
test "$(systemctl --user show -p WorkingDirectory --value storyvision-web.service)" = "$root" || { echo '服务工作目录不一致，未切换';exit 1; }
old="${root}_v16"
statedir=artifacts/v16/studio_state
if [[ -d "$old/$statedir" && -d "$statedir" && ! "$old/$statedir" -ef "$statedir" ]]; then
  echo '发现两套独立剧集数据，已停止以免覆盖，请合并数据后重试';exit 1
fi
for port in 8767 8768; do
  if ss -ltnH "sport = :$port" | grep -q .; then
    .venv/bin/python - "$port" <<'PYTHON'
import json,sys,urllib.error,urllib.request
base="http://127.0.0.1:"+sys.argv[1]
for endpoint in ["/api/tasks","/api/v16/jobs"]:
    try:
        with urllib.request.urlopen(base+endpoint,timeout=8) as res:
            jobs=json.load(res)
    except urllib.error.HTTPError as e:
        if sys.argv[1]=="8767" and endpoint=="/api/v16/jobs" and e.code==404:
            continue # Pre-V16 installation
        raise
    if any(job.get("status") in {"queued","running","waiting_resources"} for job in jobs):
        sys.exit(f"{base} 存在活动任务，未更新")
PYTHON
  fi
done
bash deploy/install-face-models.sh
.venv/bin/python -m pip install -e '.[web]'
(cd frontend && npm ci && npm test && npm run build)
.venv/bin/python -c 'from storyvision.api.app import app; from storyvision.visual_quality.identity_sface import SFaceIdentityEvaluator; SFaceIdentityEvaluator()'
if [[ -d "$old/$statedir" && ! -e "$statedir" ]]; then
  mkdir -p artifacts/v16
  ln -s "$old/$statedir" "$statedir"
fi
systemctl --user restart storyvision-web.service
curl --retry 12 --retry-connrefused --retry-delay 1 --max-time 12 -fsS http://127.0.0.1:8767/api/v16/sources | .venv/bin/python -c '
import sys,json
if {s["provider_id"] for s in json.load(sys.stdin)}!={"douyin","bilibili","youtube"}: sys.exit("来源未更新")'
for route in / /materials /novel /production /studio/media;do
  curl -fsS "http://127.0.0.1:8767$route" | grep -q 'id="root"'
done
# Retire only a standalone uvicorn from the specified retired checkout. Never kill by port alone.
if ss -ltnH 'sport = :8768' | grep -q .; then
  .venv/bin/python - "$old" <<'PY'
import os,pathlib,re,signal,subprocess,sys
out=subprocess.check_output(["ss","-ltnpH","sport = :8768"],text=True)
ids=set(re.findall(r'pid=(\d+)',out))
if len(ids)!=1: sys.exit("8768 进程不明确，已保留")
pid=int(ids.pop())
d=pathlib.Path("/proc",str(pid))
args=(d/"cmdline").read_bytes().decode().split("\0")
if (d/"cwd").resolve()!=pathlib.Path(sys.argv[1]).resolve() or "storyvision.api.app:app" not in args or "8768" not in args or d.stat().st_uid!=os.getuid():
    sys.exit("8768 进程不属于旧工作室，已保留")
os.kill(pid, signal.SIGTERM)
PY
  sleep 5
  if ss -ltnH 'sport = :8768' | grep -q .; then echo '旧服务仍在监听，请核查对应服务管理器';exit 1;fi
fi
echo '单工作室入口 http://127.0.0.1:8767/'
