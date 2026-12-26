# V12.1 正式部署报告

部署时间：2026-12-26（Asia/Shanghai）

- 正式工作台 `8767` 已重启并返回 HTTP 200。
- `/api/v12/strategies` 返回 `tela_ref2va_int4`、`minimax-h3-ref2va-int4.safetensors`、6 steps。
- Tela 常驻服务实际版本为 0.5.21，加载 MiniMax H3 Ref2VA INT4 和 Pika H3 Flex Ref2VA LoRA。
- 隔离工作台 `8768` HTTP 项目列表和策略接口返回 200。
- Chrome 通过 Python Playwright + Google Chrome headless 完成三个工作台页面、图片/视频/配乐搜索冒烟。搜索结果、授权字段和平台暂无试听提示均被记录。

## 回滚

```sh
cd /home/user/projects/pyproject/auto_vedio
PREVIOUS=22de2eb
CURRENT_PID=$(ps -eo pid,args | awk '$0 ~ /uvicorn storyvision.api.app:app --host 127.0.0.1 --port 8767/ && $0 !~ /awk/ {print $1; exit}')
kill -TERM "$CURRENT_PID" || true
for i in $(seq 1 30); do kill -0 "$CURRENT_PID" 2>/dev/null || break; sleep 1; done
git checkout "$PREVIOUS" -- frontend src tests docs scripts
setsid .venv/bin/python -m uvicorn storyvision.api.app:app --host 127.0.0.1 --port 8767 --lifespan off </dev/null >/tmp/storyvision-rollback-8767.log 2>&1 &
```

回滚目标是已推送的 `22de2eb`。`master` 没有参与部署。
