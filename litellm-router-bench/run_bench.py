"""LiteLLM 路由验证执行器（仅 Python 标准库）。

用法:
    python run_bench.py --all
    python run_bench.py --case T01
    python run_bench.py --case T08 --base-url http://127.0.0.1:4000 --master-key-env LITELLM_MASTER_KEY
    python run_bench.py --all --mode quality        # 接真实上游时启用质量判分
"""
import argparse
import collections
import concurrent.futures
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("LITELLM_BENCH_DATA", str(Path(__file__).resolve().parent / "datasets")))
CONFIGS = HERE / "configs"
ACTIVE = DATA / "active.yaml"
HITS = DATA / "mock_hits.jsonl"
REPORTS = HERE / "reports"
POOL = DATA / "pool.jsonl"
COMPOSE = HERE / "docker-compose.yml"

BENCH_KEY = "sk-ail-routing-bench-0000000000000000000000000000"
BENCH_URL = "http://127.0.0.1:4200"
MOCK_URL = "http://127.0.0.1:4201"


def http_json(url, method="GET", payload=None, key=None, timeout=30):
    headers = {"User-Agent": "litellm-bench/1.0"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}"), dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            body = {}
        return e.code, body, dict(e.headers)
    except Exception as e:
        return 0, {"error": str(e)}, {}


def run_cmd(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"cmd failed ({p.returncode}): {' '.join(cmd)}\n{p.stderr[-500:]}")
    return p.stdout.strip()


def wait_ready(base_url, key, expect_model=None, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st, _, _ = http_json(base_url + "/health/liveliness", timeout=3)
        if st == 200:
            if expect_model:
                st2, body, _ = http_json(base_url + "/v1/models", key=key, timeout=5)
                if st2 == 200 and any(m["id"] == expect_model for m in body.get("data", [])):
                    return True
            else:
                return True
        time.sleep(1.5)
    raise TimeoutError(f"gateway not ready: {base_url}")


def apply_config(name, base_url, key, expect_model):
    src = CONFIGS / f"{name}.yaml"
    if not src.exists():
        raise FileNotFoundError(src)
    shutil.copyfile(src, ACTIVE)
    run_cmd(["docker", "restart", "litellm_router_bench"])
    wait_ready(base_url, key, expect_model=expect_model)


def reset_mock():
    http_json(MOCK_URL + "/reset", timeout=5)


def read_hits():
    if not HITS.exists():
        return []
    return [json.loads(l) for l in HITS.read_text(encoding="utf-8").splitlines() if l.strip()]


def query_spendlogs(limit=50):
    try:
        sql = (r'select "model_group", "model_id", "spend", "latency", '
               r'"metadata"->>\'attempted_fallbacks\' from "LiteLLM_SpendLogs" '
               f'order by "startTime" desc limit {limit};')
        out = run_cmd(["docker", "exec", "litellm_router_bench_db", "psql", "-U", "litellm",
                       "-d", "litellm", "-tAF", "|", "-c", sql])
        return [l.split("|") for l in out.splitlines() if l.strip()]
    except Exception:
        return []


def percentile(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def load_pool():
    if not POOL.exists():
        raise FileNotFoundError(f"pool not found: {POOL}; run fetch_datasets.py first")
    return [json.loads(l) for l in POOL.read_text(encoding="utf-8").splitlines() if l.strip()]


class Runner:
    def __init__(self, args):
        self.args = args
        self.pool = load_pool()
        self.base_url = args.base_url or BENCH_URL
        self.key = os.environ.get(args.master_key_env) if args.base_url else BENCH_KEY
        if not self.key:
            raise RuntimeError(f"env {args.master_key_env} is empty")
        self.results = {}
        self.current_config = None
        self.ts = datetime.now().strftime("%Y%m%d-%H%M%S")

    def use_config(self, name, expect_model):
        if self.args.base_url:
            return
        if self.current_config != name:
            apply_config(name, self.base_url, self.key, expect_model)
            self.current_config = name
        reset_mock()

    def chat(self, model, prompt, timeout=30):
        t0 = time.perf_counter()
        st, body, hdrs = http_json(
            self.base_url + "/v1/chat/completions", "POST",
            {"model": model, "messages": [{"role": "user", "content": prompt}]},
            key=self.key, timeout=timeout)
        return st, body, (time.perf_counter() - t0) * 1000, hdrs

    def fanout(self, model, prompts, concurrency=8):
        def one(p):
            st, body, ms, hdrs = self.chat(model, p)
            content = ""
            try:
                content = body.get("choices", [{}])[0].get("message", {}).get("content", "")
            except Exception:
                pass
            return {"status": st, "ms": ms, "content": content,
                    "error": (body.get("error") or {}).get("message", ""),
                    "model_id": hdrs.get("x-litellm-model-id", "")}
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as ex:
            return list(ex.map(one, prompts))

    def prompts(self, n, offset=0, long_mode=False):
        if not long_mode:
            return [self.pool[(offset + i) % len(self.pool)]["prompt"] for i in range(n)]
        # 拼接多条不同领域样本，稳定超过 100 est_tokens（约 400 字符）
        return [("\n".join(self.pool[(offset + i * 3 + j) % len(self.pool)]["prompt"]
                            for j in range(6))) for i in range(n)]

    def record(self, cid, title, passed, metrics, notes=""):
        self.results[cid] = {"title": title, "pass": bool(passed),
                             "metrics": metrics, "notes": notes}
        flag = "PASS" if passed else "FAIL"
        print(f"[{flag}] {cid} {title}: {json.dumps(metrics, ensure_ascii=False)}", flush=True)

    # ---- 用例 ----
    def T01(self):
        self.use_config("01-shuffle", "mock-chat")
        res = self.fanout("mock-chat", self.prompts(120), concurrency=8)
        hits = collections.Counter(h["tag"] for h in read_hits())
        total = sum(hits.values()) or 1
        shares = {k: round(v / total, 3) for k, v in sorted(hits.items())}
        ok = (all(r["status"] == 200 for r in res)
              and len(hits) == 3 and all(abs(v - 1 / 3) <= 0.15 for v in shares.values()))
        self.record("T01", "简单随机负载均衡", ok,
                    {"requests": len(res), "success": sum(r["status"] == 200 for r in res),
                     "hits": dict(hits), "shares": shares,
                     "p50_ms": round(percentile([r["ms"] for r in res], 50), 1)})

    def T02(self):
        self.use_config("02-weighted", "mock-chat")
        self.fanout("mock-chat", self.prompts(100), concurrency=8)
        hits = collections.Counter(h["tag"] for h in read_hits())
        total = sum(hits.values()) or 1
        share_a = hits.get("a", 0) / total
        ok = total >= 100 and share_a >= 0.65
        self.record("T02", "权重路由 4:1", ok,
                    {"requests": total, "hits": dict(hits), "share_a": round(share_a, 3)})

    def T03(self):
        self.use_config("03-fallback", "mock-primary")
        res = self.fanout("mock-primary", self.prompts(30), concurrency=6)
        hits = collections.Counter((h["tag"], h["status"]) for h in read_hits())
        ok = (all(r["status"] == 200 and "[mock:backup]" in r["content"] for r in res)
              and hits.get(("primary", 429), 0) > 0 and hits.get(("backup", 200), 0) >= 30)
        self.record("T03", "跨模型组 429 故障切换", ok,
                    {"requests": len(res), "success": sum(r["status"] == 200 for r in res),
                     "hits": {f"{k[0]}:{k[1]}": v for k, v in hits.items()}},
                    "mock-primary 恒 429，全部应回退至 mock-backup")

    def T04(self):
        self.use_config("04-weighted-failover", "mock-chat")
        res = self.fanout("mock-chat", self.prompts(60), concurrency=6)
        hits = collections.Counter(h["tag"] for h in read_hits())
        ok = (all(r["status"] == 200 and "[mock:bad]" not in r["content"] for r in res)
              and hits.get("bad", 0) > 0 and hits.get("healthy-a", 0) + hits.get("healthy-b", 0) >= 60)
        self.record("T04", "同组加权故障转移 + 冷却", ok,
                    {"requests": len(res), "success": sum(r["status"] == 200 for r in res),
                     "hits": dict(hits)},
                    "bad 恒 500；启用 enable_weighted_failover 与 allowed_fails/cooldown_time")

    def T05(self):
        self.use_config("05-latency", "mock-chat")
        self.fanout("mock-chat", self.prompts(15), concurrency=4)  # 预热延迟观测
        reset_mock()
        self.fanout("mock-chat", self.prompts(60), concurrency=4)
        hits = collections.Counter(h["tag"] for h in read_hits())
        total = sum(hits.values()) or 1
        ok = hits.get("fast", 0) > hits.get("slow", 0) and hits.get("fast", 0) >= total * 0.5
        self.record("T05", "延迟感知路由", ok,
                    {"requests": total, "hits": dict(hits),
                     "share_fast": round(hits.get("fast", 0) / total, 3)},
                    "fast=30ms / mid=200ms / slow=600ms")

    def T06(self):
        self.use_config("06-cost", "mock-chat")
        self.fanout("mock-chat", self.prompts(60), concurrency=6)
        hits = collections.Counter(h["tag"] for h in read_hits())
        total = sum(hits.values()) or 1
        ok = hits.get("cheap", 0) >= total * 0.6
        self.record("T06", "成本感知路由", ok,
                    {"requests": total, "hits": dict(hits),
                     "share_cheap": round(hits.get("cheap", 0) / total, 3)})

    def T07(self):
        self.use_config("07-context-fallback", "mock-small")
        # 短样本严格控制在 120 字符以内，确保 LiteLLM tiktoken 计数 < 100
        short_pool = [r["prompt"] for r in self.pool if r["char_len"] < 120][:20]
        short = self.fanout("mock-small", short_pool, concurrency=5)
        reset_mock()
        longp = self.fanout("mock-small", self.prompts(20, long_mode=True), concurrency=5)
        hits = collections.Counter(h["tag"] for h in read_hits())
        ok = (all(r["status"] == 200 and "[mock:small]" in r["content"] for r in short)
              and all(r["status"] == 200 and "[mock:large]" in r["content"] for r in longp))
        self.record("T07", "上下文窗口回退", ok,
                    {"short_ok": sum(r["status"] == 200 for r in short),
                     "long_ok": sum(r["status"] == 200 for r in longp),
                     "long_hits": dict(hits)},
                    "small 上限 100 input tokens，超长 prompt 经 context_window_fallbacks 转 large")

    def T08(self):
        if not self.args.base_url:
            self.use_config("01-shuffle", "mock-chat")
        n = self.args.load_requests
        t0 = time.perf_counter()
        res = self.fanout("mock-chat", self.prompts(n), concurrency=self.args.concurrency)
        dur = time.perf_counter() - t0
        ms = [r["ms"] for r in res]
        ok = sum(r["status"] == 200 for r in res) / len(res) >= 0.98
        self.record("T08", "并发压测与延迟分布", ok,
                    {"requests": n, "concurrency": self.args.concurrency,
                     "success_rate": round(sum(r["status"] == 200 for r in res) / len(res), 4),
                     "rps": round(n / dur, 1),
                     "p50_ms": round(percentile(ms, 50), 1),
                     "p95_ms": round(percentile(ms, 95), 1),
                     "p99_ms": round(percentile(ms, 99), 1)},
                    "数据集池 prompt 作为真实长度与语言分布负载")

    def T09(self):
        self.use_config("01-shuffle", "mock-chat")
        st, created, _ = http_json(self.base_url + "/key/generate", "POST",
                                   {"models": ["mock-chat"], "max_budget": 0.00001, "rpm_limit": 3},
                                   key=self.key, timeout=20)
        vkey = created.get("key", "")
        if st != 200 or not vkey:
            self.record("T09", "虚拟 Key 预算/RPM 限流", False,
                        {"generate_status": st, "error": created.get("error")})
            return
        codes = []
        try:
            for _ in range(8):
                s, _, _ = http_json(self.base_url + "/v1/chat/completions", "POST",
                                    {"model": "mock-chat",
                                     "messages": [{"role": "user", "content": "budget test"}]},
                                    key=vkey, timeout=20)
                codes.append(s)
        finally:
            http_json(self.base_url + "/key/delete", "POST", {"key": vkey}, key=self.key, timeout=20)
        # 预算超限由 LiteLLM 返回 422 budget_exceeded，RPM 超限返回 429 throttle
        ok = 200 in codes and (429 in codes or 422 in codes)
        self.record("T09", "虚拟 Key 预算/RPM 限流", ok,
                    {"status_sequence": codes, "throttled_429": codes.count(429),
                     "budget_exceeded_422": codes.count(422)},
                    "max_budget=0.00001, rpm_limit=3；预算超限 422 / RPM 超限 429")

    def T10(self):
        self.use_config("08-content-policy", "mock-strict")
        res = self.fanout("mock-strict", self.prompts(20), concurrency=5)
        hits = collections.Counter(h["tag"] for h in read_hits())
        ok = all(r["status"] == 200 and "[mock:relaxed]" in r["content"] for r in res)
        self.record("T10", "内容策略违规回退", ok,
                    {"requests": len(res), "success": sum(r["status"] == 200 for r in res),
                     "hits": dict(hits)})

    def T11(self):
        if self.args.mode != "quality":
            self.record("T11", "模型质量评测（真实上游）", True, {"skipped": True},
                        "纯 mock 无质量意义；--mode quality 且接真实模型时启用")
            return
        # 抽样 30 条做精确匹配 / 选项字母提取
        sample = self.pool[:30]
        res = self.fanout("mock-chat", [r["prompt"] for r in sample], concurrency=4)
        correct = 0
        for r, row in zip(res, sample):
            ans = r["content"].strip().upper()[:1]
            ref = row["reference"].strip().upper()[:1]
            if ans and ans == ref:
                correct += 1
        self.record("T11", "模型质量评测（真实上游）", True,
                    {"samples": len(sample), "exact_or_letter_match": correct,
                     "accuracy": round(correct / len(sample), 3)})

    def write_report(self):
        REPORTS.mkdir(parents=True, exist_ok=True)
        md = REPORTS / f"report_{self.ts}.md"
        js = REPORTS / f"report_{self.ts}.json"
        passed = sum(1 for r in self.results.values() if r["pass"] and not r["metrics"].get("skipped"))
        lines = ["# LiteLLM 路由验证报告", "",
                 f"- 时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                 f"- 网关：{self.base_url}",
                 f"- 结果：{passed}/{len(self.results)} PASS", "",
                 "| 用例 | 维度 | 结论 | 关键指标 |", "|---|---|---|---|"]
        for cid, r in self.results.items():
            m = {k: v for k, v in r["metrics"].items() if k != "skipped"}
            flag = "SKIP" if r["metrics"].get("skipped") else ("PASS" if r["pass"] else "FAIL")
            lines.append(f"| {cid} | {r['title']} | {flag} | `{json.dumps(m, ensure_ascii=False)}` |")
        lines += ["", "## 判据与说明", ""]
        for cid, r in self.results.items():
            if r["notes"]:
                lines.append(f"- **{cid}**：{r['notes']}")
        md.write_text("\n".join(lines) + "\n", encoding="utf-8")
        js.write_text(json.dumps({"ts": self.ts, "base_url": self.base_url,
                                  "results": self.results}, ensure_ascii=False, indent=2),
                      encoding="utf-8")
        print(f"\n[REPORT] {md}\n[REPORT] {js}")
        return 0 if all(r["pass"] for r in self.results.values()) else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--case", help="单个用例，如 T01")
    ap.add_argument("--base-url", help="外部网关地址（只读压测，不切换配置）")
    ap.add_argument("--master-key-env", default="LITELLM_MASTER_KEY")
    ap.add_argument("--mode", choices=["mock", "quality"], default="mock")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--load-requests", type=int, default=120)
    args = ap.parse_args()
    if not args.all and not args.case:
        args.all = True

    r = Runner(args)
    if not args.base_url and not ACTIVE.exists():
        ACTIVE.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CONFIGS / "01-shuffle.yaml", ACTIVE)
    # 初始只等健康检查；目标模型由 use_config/apply_config 切换后校验
    wait_ready(r.base_url, r.key)

    cases = [f"T{i:02d}" for i in range(1, 12)] if args.all else [args.case]
    for cid in cases:
        fn = getattr(r, cid, None)
        if not fn:
            raise ValueError(f"unknown case {cid}")
        fn()
    sys.exit(r.write_report())


if __name__ == "__main__":
    main()
