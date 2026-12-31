#!/usr/bin/env bash
# Only retire the seven reviewed tips. Reject stale snapshots and partial pushes.
set -euo pipefail
remote=$(git remote get-url --push origin)
case "$remote" in
  https://github.com/GoLang-King/auto_vedio|https://github.com/GoLang-King/auto_vedio.git|git@github.com:GoLang-King/auto_vedio.git) ;;
  *) echo '请在 GoLang-King/auto_vedio 原仓库运行' >&2; exit 1 ;;
esac
git fetch --prune origin
tip=$(git rev-parse refs/remotes/origin/develop)
git merge-base --is-ancestor e3d4c0cfc44c4410e7e3cac0acbe7a745c78b415 "$tip"
leases=()
deletes=()
while read -r name expected; do
  if ! git show-ref --verify --quiet "refs/remotes/origin/$name"; then continue; fi
  current=$(git rev-parse "refs/remotes/origin/$name")
  if [[ "$current" != "$expected" ]] || ! git merge-base --is-ancestor "$current" "$tip"; then
    echo "停止，分支已变化或未完整合入 $name" >&2
    exit 1
  fi
  leases+=("--force-with-lease=refs/heads/$name:$current")
  deletes+=(":refs/heads/$name")
done <<'TIPS'
feature/v14-environment-realism 64075701bdebbdd3665aeffd610cc21a37fd81fb
feature/v15-cinematic-production cfbe8c64764cf19295cf39e4f1123052e5a41404
storyvision/v14-quality 64c03f27d4d9a8661d5129b619e1b0716efe81be
storyvision/v14.1-cinema cfeb73d14e41d53e85d8d0dcf67e92521195b7e8
storyvision/v15.1-product-production 172936021ba06b2cabb8864a503bd3368deec840
storyvision/v15.2-content-quality 39895768e4cc5ad70bf19bb1fb288649c6d9be8f
storyvision/v16-agent-studio e49a62382eff6e9ccce75e8c34cc656410300196
TIPS
if (( ${#deletes[@]} )); then
  git push --atomic "${leases[@]}" origin "${deletes[@]}"
fi
git ls-remote --heads origin
