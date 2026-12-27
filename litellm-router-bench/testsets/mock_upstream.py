"""Mock 上游 v2：按统一测试集 + ref_matrix 逐样本/逐部署模拟对错。

仅依赖 Python 标准库。供统一路由评测（run_unified_eval.py --mode mock）使用，
由本机 :4000 网关调用（同机 127.0.0.1 访问本端口）。

URL 约定（与旧 mock_upstream.py 兼容）：
    /deploy/<tag>/v1/chat/completions
    /deploy/<tag>__delay_ms=30__fail=429/v1/chat/completions
    /v1/chat/completions            （tag=unknown）

行为键（URL 段 kv）：
    delay_ms=30                    注入固定延迟
    fail=429|500|context_length_exceeded|content_policy
    fail_rate=0.5                  失败概率（默认 1.0）
    max_input_tokens=100           prompt 估算 token 超限返回 context_length_exceeded
    tokens=32                      返回的 completion_tokens（默认 8）

模拟对错规则（确定性，无随机）：
    1. 定位样本：优先请求体 `user` 字段 = 统一测试集 id；否则按 messages 文本 sha256 精确匹配。
    2. 部署（如 mock-gpt-6-luna / mock-gpt-6.1-sol / mock-gpt-6.1-aster）的分数 =
       该样本 ref_matrix.scores[部署列号]（列号取 ref_matrix.deployment_cols[部署 id]）；
       score >= 0.5 判对。
    3. 无 ref_matrix 的样本：按 md5(sample_id+tag) 的 70% 门限占位，
       仅用于跑通链路，报告标注 placeholder，不计入模拟质量对比。
    4. 回答内容：
       - 判对且有 ground truth：返回纯正确答案（mcq 字母 / 数值 / exact / math 表达式）；
       - 判错且有 ground truth：返回错误答案（不同字母 / 数值+1 / True<->False / 0）；
       - 无 ground truth：返回 "[mock:<部署标识>][mock-correct|mock-wrong]" 标记文本。

GET /stats  /reset  /health
记录落点：--hits 指定的 jsonl（每请求一行）。
"""
import argparse
import collections
import hashlib
import json
import os
import random
import sys
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from paths import EVAL_HOME, default_testset  # noqa: E402
from deployments import DEPLOYMENTS, resolve_dep, ref_slot  # noqa: E402

DEFAULT_TESTSET = default_testset() or (EVAL_HOME / "unified" / "routing_eval.jsonl")
DEFAULT_HITS = EVAL_HOME / "mock_hits.jsonl"

STATE = {
    "by_id": {},
    "by_prompt_sha": {},
    "hits_file": DEFAULT_HITS,
    "lock": threading.Lock(),
    "hits": 0,
    "by_tag": collections.Counter(),
    "by_correct": collections.Counter(),
}
THRESHOLD = 0.5


def load_testset(path: Path):
    by_id, by_sha = {}, {}
    if not path.exists():
        print(f"[mock] WARN testset not found: {path}; running in generic mode", flush=True)
        return by_id, by_sha
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            sid = row["id"]
            by_id[sid] = row
            prompt = "\n".join(m.get("content", "") for m in row["prompt"]["messages"])
            by_sha[hashlib.sha256(prompt.encode("utf-8")).hexdigest()] = sid
    return by_id, by_sha


def parse_deploy(path: str):
    """从 /deploy/<tag>[__k=v...]/v1/... 解析 tag 与行为参数。"""
    u = urllib.parse.urlparse(path)
    parts = [p for p in u.path.split("/") if p]
    seg = parts[1] if len(parts) > 1 and parts[0] == "deploy" else "unknown"
    pieces = seg.split("__")
    tag = pieces[0]
    q = {}
    for kv in pieces[1:]:
        if "=" in kv:
            k, v = kv.split("=", 1)
            q[k] = v
    return tag, q, u.path


def pick_correct(row: dict, tag: str):
    """返回 (correct: bool|None, score: float|None, placeholder: bool)。"""
    rm = row.get("ref_matrix") or {}
    scores = rm.get("scores") or []
    if scores:
        dep = resolve_dep(tag) or DEPLOYMENTS[0]
        k = ref_slot(row, dep)
        s = float(scores[k])
        return s >= THRESHOLD, s, False
    # 无矩阵样本：占位规则（当前 300 条全部有矩阵，不会走到这里）
    h = int(hashlib.md5(f"{row['id']}|{tag}".encode()).hexdigest()[:8], 16)
    return (h % 100) < 70, None, True


def answer_text(row: dict, correct: bool) -> str:
    ans = row.get("answer") or {}
    typ = ans.get("type", "none")
    if typ == "mcq_letter":
        letter = str(ans.get("letter") or "A").upper()
        if correct:
            return letter
        return "A" if letter != "A" else "B"
    if typ == "numeric":
        v = ans.get("value")
        if correct:
            return str(v)
        try:
            return str(int(v) + 1 if float(v).is_integer() else float(v) + 1)
        except Exception:
            return "0"
    if typ == "exact":
        v = str(ans.get("value") or "")
        if correct:
            return v or "True"
        if v.strip().lower() == "true":
            return "False"
        if v.strip().lower() == "false":
            return "True"
        return "[mock-wrong]"
    if typ == "math_expr":
        v = str(ans.get("value") or "")
        if correct:
            return (v if v else "0")
        return "1" if v.strip() in ("0", "0.0", "$0$") else "0"
    return "[mock-correct]" if correct else "[mock-wrong]"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj, extra_headers=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _record(self, rec):
        rec["id"] = uuid.uuid4().hex[:12]
        with STATE["lock"]:
            STATE["hits"] += 1
            STATE["by_tag"][rec["tag"]] += 1
            if rec.get("correct") is not None:
                STATE["by_correct"][str(rec["correct"]).lower()] += 1
            try:
                with open(STATE["hits_file"], "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except Exception:
                pass
        return rec["id"]

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/stats":
            with STATE["lock"]:
                self._send(200, {"hits": STATE["hits"], "by_tag": dict(STATE["by_tag"]),
                                 "by_correct": dict(STATE["by_correct"])})
        elif u.path == "/reset":
            with STATE["lock"]:
                STATE["hits"] = 0
                STATE["by_tag"].clear()
                STATE["by_correct"].clear()
                try:
                    Path(STATE["hits_file"]).write_text("", encoding="utf-8")
                except Exception:
                    pass
            self._send(200, {"reset": True})
        elif u.path == "/health":
            self._send(200, {"ok": True, "samples": len(STATE["by_id"])})
        else:
            self._send(404, {"error": {"message": "not found", "type": "invalid_request_error"}})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if not u.path.rstrip("/").endswith("chat/completions"):
            self._send(404, {"error": {"message": f"unsupported path {u.path}",
                                       "type": "invalid_request_error", "code": "not_found"}})
            return
        tag, q, _ = parse_deploy(self.path)

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            body = {}
        messages = body.get("messages") or []
        prompt = "\n".join(str(m.get("content", "")) if isinstance(m, dict) else str(m) for m in messages)
        est_tokens = max(1, len(prompt) // 4)

        # ---- 行为注入（与旧 mock 一致）----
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

        # ---- 样本与对错 ----
        sid = body.get("user") if isinstance(body.get("user"), str) else None
        row = STATE["by_id"].get(sid) if sid else None
        if row is None:
            sid2 = STATE["by_prompt_sha"].get(hashlib.sha256(prompt.encode("utf-8")).hexdigest())
            if sid2:
                sid, row = sid2, STATE["by_id"][sid2]
        if row is None:
            sid = None
            correct, score, placeholder = None, None, False
        else:
            correct, score, placeholder = pick_correct(row, tag)
            if placeholder:
                placeholder = True

        completion_tokens = int(q.get("tokens", "8"))
        rec = {"ts": time.time(), "tag": tag, "sample_id": sid, "correct": correct,
               "score": score, "placeholder": placeholder, "status": status,
               "injected": injected, "behavior": "__".join(f"{k}={v}" for k, v in q.items()),
               "prompt_tokens": est_tokens, "completion_tokens": completion_tokens,
               "prompt_chars": len(prompt)}
        rid = self._record(rec)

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
            self._send(status, {"error": {"message": msg, "type": etype, "param": None, "code": code, "id": rid}})
            return

        if row is None:
            content = f"[mock:{tag}] req={rid} prompt_tokens={est_tokens}"
        else:
            content = answer_text(row, bool(correct))
            if row.get("answer", {}).get("type") in (None, "none"):
                content = f"[mock:{tag}] {'[mock-correct]' if correct else '[mock-wrong]'} req={rid}"

        self._send(200, {
            "id": f"chatcmpl-{rid}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": tag,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": est_tokens, "completion_tokens": completion_tokens,
                      "total_tokens": est_tokens + completion_tokens},
        }, extra_headers={
            "x-mock-tag": tag,
            "x-mock-sample": sid or "",
            "x-mock-correct": "" if correct is None else str(bool(correct)).lower(),
        })


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=4120)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--testset", default=str(DEFAULT_TESTSET))
    ap.add_argument("--hits", default=str(DEFAULT_HITS))
    args = ap.parse_args()

    by_id, by_sha = load_testset(Path(args.testset))
    STATE["by_id"] = by_id
    STATE["by_prompt_sha"] = by_sha
    STATE["hits_file"] = Path(args.hits)
    Path(args.hits).parent.mkdir(parents=True, exist_ok=True)
    Path(args.hits).write_text("", encoding="utf-8")

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[mock_upstream] listening on {args.host}:{args.port} samples={len(by_id)} testset={args.testset}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
