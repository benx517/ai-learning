"""OpenAI 兼容 Mock 上游：按部署路径注入延迟/错误并记录落点。

仅依赖 Python 标准库。每个部署通过 URL 路径区分：
    /deploy/<tag>/v1/chat/completions   (也兼容 /deploy/<tag>/chat/completions)

部署行为编码在部署段中，避免 api_base 查询串与 LiteLLM 路径拼接冲突：
    /deploy/slow__delay_ms=600/v1
    /deploy/bad__fail=429/v1
    /deploy/small__max_input_tokens=100/v1

可用行为键：
    delay_ms=600                  注入固定延迟
    fail=429|500|context_length_exceeded|content_policy
    fail_rate=0.5                 随机失败概率（默认 1.0）
    max_input_tokens=100          prompt 超限时返回 context_length_exceeded
    tokens=32                     返回的 completion_tokens（影响计费）
"""
import json
import os
import random
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DATA_DIR = Path(os.environ.get("BENCH_DATA_DIR", str(Path(__file__).resolve().parent / "datasets")))
HITS_FILE = DATA_DIR / "mock_hits.jsonl"
LOCK = threading.Lock()
COUNTER = {"hits": 0, "by_tag": {}}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _parse(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        parts = [p for p in u.path.split("/") if p]
        seg = parts[1] if len(parts) > 1 and parts[0] == "deploy" else "unknown"
        pieces = seg.split("__")
        tag = pieces[0]
        for kv in pieces[1:]:
            if "=" in kv:
                k, v = kv.split("=", 1)
                q[k] = v
        is_chat = self.path.rstrip("/").endswith("chat/completions")
        return tag, q, is_chat

    def _record(self, tag, prompt_chars, est_tokens, status, injected, behavior):
        rec = {"ts": time.time(), "tag": tag, "behavior": behavior,
               "prompt_chars": prompt_chars,
               "est_tokens": est_tokens, "status": status,
               "injected_error": injected, "id": uuid.uuid4().hex[:12]}
        with LOCK:
            COUNTER["hits"] += 1
            COUNTER["by_tag"][tag] = COUNTER["by_tag"].get(tag, 0) + 1
            with open(HITS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec["id"]

    def do_GET(self):
        if self.path == "/stats":
            with LOCK:
                self._send(200, {"hits": COUNTER["hits"], "by_tag": dict(COUNTER["by_tag"])})
        elif self.path == "/reset":
            with LOCK:
                COUNTER["hits"] = 0
                COUNTER["by_tag"] = {}
                if HITS_FILE.exists():
                    HITS_FILE.write_text("", encoding="utf-8")
            self._send(200, {"reset": True})
        else:
            self._send(404, {"error": {"message": "not found", "type": "invalid_request_error"}})

    def do_POST(self):
        tag, q, is_chat = self._parse()
        behavior = "__".join(f"{k}={v}" for k, v in q.items())
        if not is_chat:
            self._send(404, {"error": {"message": f"unsupported path {self.path}", "type": "invalid_request_error"}})
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            body = {}
        messages = body.get("messages") or []
        prompt = "\n".join(str(m.get("content", "")) if isinstance(m, dict) else str(m) for m in messages)
        est_tokens = max(1, len(prompt) // 4)

        delay_ms = int(q.get("delay_ms", "0"))
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)

        fail = q.get("fail", "")
        fail_rate = float(q.get("fail_rate", "1"))
        max_input = int(q.get("max_input_tokens", "0"))
        injected = ""
        status = 200

        if max_input and est_tokens > max_input:
            status, injected = 400, "context_length_exceeded"
        elif fail and random.random() < fail_rate:
            injected = fail
            status = 429 if fail == "429" else (400 if fail in ("context_length_exceeded", "content_policy") else 500)

        rid = self._record(tag, len(prompt), est_tokens, status, injected, behavior)

        if injected:
            err_map = {
                "429": ("rate_limit_error", "rate_limit_exceeded", "Mock upstream rate limit"),
                "500": ("server_error", "internal_server_error", "Mock upstream internal error"),
                "context_length_exceeded": ("invalid_request_error", "context_length_exceeded",
                                            f"Mock upstream max_input_tokens={max_input}, got={est_tokens}"),
                "content_policy": ("invalid_request_error", "content_policy_violation",
                                   "Mock upstream content policy violation"),
            }
            etype, code, msg = err_map.get(injected, ("server_error", "internal_error", injected))
            self._send(status, {"error": {"message": msg, "type": etype, "param": None, "code": code,
                                          "id": rid}})
            return

        completion_tokens = int(q.get("tokens", "16"))
        content = f"[mock:{tag}] req={rid} prompt_tokens={est_tokens}"
        self._send(200, {
            "id": f"chatcmpl-{rid}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": tag,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": est_tokens,
                      "completion_tokens": completion_tokens,
                      "total_tokens": est_tokens + completion_tokens},
        })


if __name__ == "__main__":
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    HITS_FILE.write_text("", encoding="utf-8")
    srv = ThreadingHTTPServer(("0.0.0.0", 8000), Handler)
    print("[mock_upstream] listening on 0.0.0.0:8000", flush=True)
    srv.serve_forever()
