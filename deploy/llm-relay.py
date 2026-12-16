#!/usr/bin/env python3
"""Local OpenAI-compatible relay for StoryVision LLM calls.

Listens on 127.0.0.1:8899 (matching ``llm.base_url`` in storyvision.yaml) and
forwards ``/v1/chat/completions`` to the campus vLLM endpoint, rewriting the
model name to qwen4-35b-a3b and disabling the thinking chain so the reply is
plain JSON in ``choices[0].message.content``.

Config (environment):
  QWEN4_COLLEGE_API_KEY        required upstream bearer token
  STORYVISION_RELAY_HOST       default 127.0.0.1
  STORYVISION_RELAY_PORT       default 8899
  STORYVISION_RELAY_UPSTREAM   default http://202.204.64.234:11434
  STORYVISION_RELAY_MODEL      default qwen4-35b-a3b
  STORYVISION_RELAY_TIMEOUT    default 600 seconds
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.environ.get("STORYVISION_RELAY_HOST", "127.0.0.1")
PORT = int(os.environ.get("STORYVISION_RELAY_PORT", "8899"))
UPSTREAM = os.environ.get("STORYVISION_RELAY_UPSTREAM", "http://202.204.64.234:11434").rstrip("/")
MODEL = os.environ.get("STORYVISION_RELAY_MODEL", "qwen4-35b-a3b")
TIMEOUT = float(os.environ.get("STORYVISION_RELAY_TIMEOUT", "600"))
API_KEY = os.environ.get("QWEN4_COLLEGE_API_KEY", "").strip()

# Ignore HTTP(S)_PROXY for the upstream call: campus vLLM is directly reachable.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


class RelayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # quieter default access log
        _log("%s %s" % (self.address_string(), fmt % args))

    def _send_json(self, status: int, payload: dict | bytes) -> None:
        body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length > 0 else b""

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/healthz", "/readyz", "/health"):
            self._send_json(200, {"ok": True, "upstream": UPSTREAM, "model": MODEL})
            return
        # Pass through read-only OpenAI endpoints (e.g. /v1/models).
        url = UPSTREAM + path
        req = urllib.request.Request(url, method="GET")
        if API_KEY:
            req.add_header("Authorization", f"Bearer {API_KEY}")
        try:
            with _OPENER.open(req, timeout=30) as resp:
                self._send_json(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            self._send_json(exc.code, exc.read())
        except Exception as exc:  # noqa: BLE001
            self._send_json(502, {"error": {"message": f"relay upstream error: {exc}"}})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path not in ("/v1/chat/completions", "/chat/completions"):
            self._send_json(404, {"error": {"message": f"unknown path {path}"}})
            return
        raw = self._read_body()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(payload, dict):
                payload = {}
        except Exception as exc:  # noqa: BLE001
            self._send_json(400, {"error": {"message": f"invalid JSON body: {exc}"}})
            return
        # Rewrite to the single upstream model and close the thinking chain.
        payload["model"] = MODEL
        opts = payload.get("chat_template_kwargs")
        if not isinstance(opts, dict):
            opts = {}
        opts["enable_thinking"] = False
        payload["chat_template_kwargs"] = opts
        payload.pop("thinking", None)
        payload.pop("reasoning_effort", None)
        payload["stream"] = False
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(UPSTREAM + "/v1/chat/completions", data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if API_KEY:
            req.add_header("Authorization", f"Bearer {API_KEY}")
        started = time.time()
        try:
            with _OPENER.open(req, timeout=TIMEOUT) as resp:
                self._send_json(resp.status, resp.read())
            _log(f"POST /v1/chat/completions ok in {time.time() - started:.1f}s")
        except urllib.error.HTTPError as exc:
            detail = exc.read()
            self._send_json(exc.code, detail)
            _log(f"POST /v1/chat/completions upstream HTTP {exc.code}: {detail[:200]!r}")
        except Exception as exc:  # noqa: BLE001
            self._send_json(502, {"error": {"message": f"relay upstream error: {exc}"}})
            _log(f"POST /v1/chat/completions failed: {exc}")


def main() -> int:
    if not API_KEY:
        _log("WARN QWEN4_COLLEGE_API_KEY is empty; upstream may reject requests")
    server = ThreadingHTTPServer((HOST, PORT), RelayHandler)
    server.daemon_threads = True
    _log(f"StoryVision LLM relay listening on http://{HOST}:{PORT} -> {UPSTREAM} ({MODEL})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _log("shutting down")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
