"""LiteLLM 真实上游质量评测（仅 Python 标准库）。

走生产 LiteLLM 网关（默认 http://127.0.0.1:4000），按数据集抽样发送真实问题，
根据 reference 自动判分：
  - gsm8k          数值精确匹配（reference 的 #### N 与回答提取的最终数字）
  - mmlu_pro/cmmlu/ceval  选项字母匹配
  - ifeval / humaneval    暂不计分（规则/执行判分需额外评测器）

用法:
  python run_quality.py                       # 默认 3 组 × 4 数据集 × 10 条
  python run_quality.py --per-dataset 20 --datasets gsm8k,mmlu_pro
  python run_quality.py --models glm-free --concurrency 4

密钥默认从 D:/data/litellm/litellm.env 读取 LITELLM_MASTER_KEY（不打印、不入库）。
报告写入 D:/data/litellm/quality/report_<ts>.{md,json}（可用 --output-dir 覆盖）。
"""
import argparse
import collections
import concurrent.futures
import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_ENV = Path(r"D:\data\litellm\litellm.env")
# 自包含副本（同目录含 datasets/）默认写回自身 reports/；home-infra 版写仓库外数据目录
DEFAULT_OUT = (Path(os.environ["LITELLM_QUALITY_OUT"]) if os.environ.get("LITELLM_QUALITY_OUT")
               else (HERE / "reports" if (HERE / "datasets").exists()
                     else Path(r"D:\data\litellm\quality")))

MCQ_DATASETS = {"mmlu_pro", "cmmlu", "ceval", "mmlu"}
SKIP_DATASETS = {"ifeval", "humaneval"}

INSTRUCTIONS = {
    "gsm8k": "\nSolve step by step and put the final answer after ####.",
    "mcq": "\nFinal answer: <option letter>.",
}


def find_pool():
    candidates = [
        HERE / "datasets" / "pool.jsonl",
        HERE.parent / "datasets" / "pool.jsonl",
        Path(os.environ.get("LITELLM_BENCH_DATA", r"D:\data\litellm\bench")) / "pool.jsonl",
    ]
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError("pool.jsonl not found: " + ", ".join(str(p) for p in candidates))


def load_env(path):
    env = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def chat(base_url, key, model, prompt, max_tokens, timeout):
    """返回 (status, content, reasoning, headers_lower, error, elapsed_ms)."""
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a helpful assistant. Answer concisely."},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": max_tokens,
        "temperature": 0,
    }
    req = urllib.request.Request(
        base_url.rstrip("/") + "/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                 "User-Agent": "litellm-quality/1.0"},
        method="POST",
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8") or "{}")
            hdrs = {k.lower(): v for k, v in r.headers.items()}
            msg = (data.get("choices") or [{}])[0].get("message") or {}
            return r.status, msg.get("content") or "", msg.get("reasoning_content") or "", hdrs, "", int((time.time() - t0) * 1000)
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", errors="replace")
            err = raw[:500]
        except Exception:
            err = str(e)
        return e.code, "", "", {}, err, int((time.time() - t0) * 1000)
    except Exception as e:
        return 0, "", "", {}, str(e)[:500], int((time.time() - t0) * 1000)


NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def gsm8k_ref_number(reference):
    m = re.search(r"####\s*([\-0-9\.,]+)", reference)
    if m:
        return m.group(1)
    nums = NUM_RE.findall(reference.replace("<<", " ").replace(">>", " "))
    return nums[-1] if nums else ""


def gsm8k_answer_number(content):
    m = re.findall(r"####\s*([\-0-9\.,]+)", content)
    if m:
        return m[-1]
    nums = NUM_RE.findall(content)
    return nums[-1] if nums else ""


def to_float(s):
    try:
        return float(str(s).replace(",", "").strip().rstrip("."))
    except Exception:
        return None


def grade_gsm8k(content, reference):
    got = to_float(gsm8k_answer_number(content))
    ref = to_float(gsm8k_ref_number(reference))
    return got is not None and ref is not None and abs(got - ref) < 1e-4


def extract_choice(content):
    t = content.strip()
    m = re.findall(
        r"(?:final\s+answer|answer|答案|正确答案|选项|选择)\s*(?:is|为|是|[:：])?\s*[\*\(\[【]*\s*([A-J])(?![A-Za-z])",
        t, re.I)
    if m:
        return m[-1].upper()
    m = re.match(r"^[\s\*#\-\(\[【]*([A-J])(?:[\s\)\]】\.。:：\*]|$)", t)
    if m:
        return m.group(1)
    cands = re.findall(r"(?<![A-Za-z])([A-J])(?![A-Za-z])", t)
    if cands:
        return cands[-1]
    return ""


def grade_mcq(content, reference):
    ref = reference.strip().upper()[:1]
    return bool(ref) and extract_choice(content) == ref


def sample_pool(pool_path, datasets, per_dataset, seed):
    rows = [json.loads(l) for l in Path(pool_path).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_ds = collections.defaultdict(list)
    for r in rows:
        by_ds[r["dataset"]].append(r)
    rng = random.Random(seed)
    picked = []
    for ds in datasets:
        items = by_ds.get(ds, [])
        if not items:
            continue
        k = min(per_dataset, len(items))
        picked.extend(rng.sample(items, k))
    return picked


def build_prompt(row):
    ds = row["dataset"]
    if ds in MCQ_DATASETS:
        return row["prompt"].rstrip() + INSTRUCTIONS["mcq"]
    if ds == "gsm8k":
        return row["prompt"].rstrip() + INSTRUCTIONS["gsm8k"]
    return row["prompt"]


def judge(row, content):
    ds = row["dataset"]
    if ds == "gsm8k":
        return grade_gsm8k(content, row["reference"])
    if ds in MCQ_DATASETS:
        return grade_mcq(content, row["reference"])
    return None


def evaluate_group(group, sample, base_url, key, args):
    def task(pair):
        idx, row = pair
        prompt = build_prompt(row)
        status, content, reasoning, hdrs, err, ms = chat(
            base_url, key, group, prompt, args.max_tokens, args.timeout)
        correct = judge(row, content) if status == 200 else False
        # 空 content 但只有 reasoning（推理模型 max_tokens 不足）单独标记
        empty = status == 200 and not content.strip()
        return {
            "id": row["id"], "dataset": row["dataset"], "dataset_category": row.get("category"),
            "lang": row.get("lang"), "status": status, "correct": bool(correct),
            "empty_content": empty, "error": err[:300] if err else "",
            "served_model": hdrs.get("x-litellm-model-name", ""),
            "served_group": hdrs.get("x-litellm-model-group", ""),
            "attempted_retries": hdrs.get("x-litellm-attempted-retries", ""),
            "attempted_fallbacks": hdrs.get("x-litellm-attempted-fallbacks", ""),
            "latency_ms": ms, "reference": str(row.get("reference", ""))[:200],
            "extracted": (extract_choice(content) if row["dataset"] in MCQ_DATASETS
                          else (gsm8k_answer_number(content) if row["dataset"] == "gsm8k" else "")),
            "answer_preview": (content or reasoning)[:400],
        }

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as ex:
        for i, res in enumerate(ex.map(task, enumerate(sample)), 1):
            results.append(res)
            flag = "OK " if res["correct"] else ("ERR" if res["status"] != 200 else "MISS")
            print(f"[{group}] {i:>3}/{len(sample)} {flag} {res['dataset']:<8} {res['id']:<16} "
                  f"{res['latency_ms']:>6}ms {res['served_model'][:38]:<38} {res['extracted']!r}",
                  flush=True)
    return results


def summarize(results):
    summary = {}
    for group in dict.fromkeys(r["group"] for r in results):
        grows = [r for r in results if r["group"] == group]
        gsum = {}
        for ds in dict.fromkeys(r["dataset"] for r in grows):
            rows = [r for r in grows if r["dataset"] == ds]
            n = len(rows)
            ok = sum(1 for r in rows if r["correct"])
            errs = sum(1 for r in rows if r["status"] != 200)
            empty = sum(1 for r in rows if r["empty_content"])
            lat = sorted(r["latency_ms"] for r in rows)
            models = collections.Counter(r["served_model"] for r in rows)
            gsum[ds] = {
                "n": n, "correct": ok, "accuracy": round(ok / n, 3) if n else None,
                "http_errors": errs, "empty_content": empty,
                "avg_latency_ms": int(sum(lat) / n) if n else 0,
                "p95_latency_ms": lat[int(0.95 * (n - 1))] if n else 0,
                "served_models": dict(models),
            }
        scored = [r for r in grows if r["dataset"] not in SKIP_DATASETS]
        n = len(scored)
        ok = sum(1 for r in scored if r["correct"])
        answered = [r for r in scored if r["status"] == 200 and not r["empty_content"]]
        aok = sum(1 for r in answered if r["correct"])
        gsum["_overall"] = {
            "n": n, "correct": ok, "accuracy": round(ok / n, 3) if n else None,
            "answered_n": len(answered), "answered_correct": aok,
            "answered_accuracy": round(aok / len(answered), 3) if answered else None,
            "empty_content": sum(1 for r in scored if r["empty_content"]),
            "http_errors": sum(1 for r in scored if r["status"] != 200),
            "timeouts": sum(1 for r in scored if r["status"] == 0 and "timed out" in r["error"]),
            "fallback_requests": sum(1 for r in scored if str(r["attempted_fallbacks"]) not in ("", "0")),
        }
        summary[group] = gsum
    return summary


def write_report(results, summary, args, ts, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"report_{ts}.md"
    js_path = out_dir / f"report_{ts}.json"
    lines = [
        "# LiteLLM 真实上游质量评测",
        "",
        f"- 时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 网关：{args.base_url}",
        f"- 样本：数据集 `{','.join(args.datasets)}`，每集 {args.per_dataset} 条，模型组 `{','.join(args.models)}`",
        f"- 参数：max_tokens={args.max_tokens}、timeout={args.timeout}s、并发={args.concurrency}、temperature=0、seed={args.seed}",
        "- 判分：GSM8K 数值精确匹配；MMLU-Pro/C-MMLU/C-Eval 选项字母匹配（IFEval/HumanEval 未计分）",
        "",
        "## 总览（计分数据集合计）",
        "",
        "| 模型组 | 样本 | 正确 | 原始准确率 | 有效作答 | 有效准确率 | 空答 | HTTP错误/超时 | 发生回退 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for group, gsum in summary.items():
        o = gsum["_overall"]
        acc = "-" if o["accuracy"] is None else f"{o['accuracy'] * 100:.1f}%"
        eacc = "-" if o["answered_accuracy"] is None else f"{o['answered_accuracy'] * 100:.1f}%"
        lines.append(f"| {group} | {o['n']} | {o['correct']} | {acc} | {o['answered_correct']}/{o['answered_n']} | "
                     f"{eacc} | {o['empty_content']} | {o['http_errors']}（超时 {o['timeouts']}） | {o['fallback_requests']} |")

    lines += ["", "## 分数据集准确率", "", "| 模型组 | 数据集 | 样本 | 正确 | 准确率 | 空答 | 平均延迟 ms | P95 ms | 实际服务模型分布 |", "|---|---|---|---|---|---|---|---|---|"]
    for group, gsum in summary.items():
        for ds, s in gsum.items():
            if ds == "_overall":
                continue
            acc = "-" if s["accuracy"] is None else f"{s['accuracy'] * 100:.1f}%"
            models = ", ".join(f"{(k.split('/')[-1] or '(超时/失败)')}×{v}" for k, v in s["served_models"].items())
            lines.append(f"| {group} | {ds} | {s['n']} | {s['correct']} | {acc} | {s['empty_content']} | "
                         f"{s['avg_latency_ms']} | {s['p95_latency_ms']} | {models} |")

    lines += ["", "## 按实际服务模型统计（跨组汇总）", "", "| 服务模型 | 样本 | 正确 | 准确率 | 平均延迟 ms |", "|---|---|---|---|---|"]
    by_model = collections.defaultdict(list)
    for r in results:
        if r["dataset"] in SKIP_DATASETS or r["status"] != 200:
            continue
        by_model[r["served_model"] or "(unknown)"].append(r)
    for m, rows in sorted(by_model.items(), key=lambda kv: -len(kv[1])):
        ok = sum(1 for r in rows if r["correct"])
        avg = int(sum(r["latency_ms"] for r in rows) / len(rows))
        lines.append(f"| {m} | {len(rows)} | {ok} | {ok / len(rows) * 100:.1f}% | {avg} |")

    # 错误样例：HTTP 失败 / 判错
    lines += ["", "## 失败与判错样例（每种组最多 8 条）", ""]
    for group in summary:
        bad = [r for r in results if r["group"] == group and r["dataset"] not in SKIP_DATASETS and not r["correct"]]
        lines.append(f"### {group}（{len(bad)} 条）")
        lines.append("")
        if not bad:
            lines.append("- 无")
        for r in bad[:8]:
            reason = f"HTTP {r['status']} {r['error']}" if r["status"] != 200 else f"提取={r['extracted']!r} 参考={r['reference']!r}"
            lines.append(f"- `{r['id']}` {reason}；模型={r['served_model']}；回答片段：{r['answer_preview'][:160]!r}")
        lines.append("")

    lines += [
        "## 口径说明",
        "",
        "- 每个请求通过生产 LiteLLM 网关按模型组路由（simple-shuffle），因此同组内会分布到多个底层模型；回退时 `served_group` 可能不同。",
        "- 准确率是小样本抽检（每数据集 10 条左右），仅用于粗看质量量级，不等同于官方完整 benchmark 分数。",
        "- `glm-free` 内推理模型输出 reasoning 会消耗 completion token；出现空答时主要因 max_tokens 不足。",
        "- IFEval / HumanEval 因需规则引擎与代码执行器判分，本次只收集不计分。",
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    js_path.write_text(json.dumps({
        "ts": ts, "args": vars(args), "summary": summary,
        "results": [{k: v for k, v in r.items() if k != "group"} | {"group": r["group"]} for r in results],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return md_path, js_path


def main():
    ap = argparse.ArgumentParser(description="LiteLLM 真实上游质量评测")
    ap.add_argument("--base-url", default="http://127.0.0.1:4000")
    ap.add_argument("--env-file", default=str(DEFAULT_ENV))
    ap.add_argument("--master-key-env", default="LITELLM_MASTER_KEY")
    ap.add_argument("--master-key", default="")
    ap.add_argument("--pool", default="")
    ap.add_argument("--datasets", default="gsm8k,mmlu_pro,cmmlu,ceval")
    ap.add_argument("--models", default="glm-free,sf-free,ms-free")
    ap.add_argument("--per-dataset", type=int, default=10)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--output-dir", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    key = args.master_key or os.environ.get(args.master_key_env)
    if not key:
        env = load_env(args.env_file)
        key = env.get(args.master_key_env, "")
    if not key:
        raise SystemExit(f"missing master key: {args.master_key_env} (env or {args.env_file})")

    pool = Path(args.pool) if args.pool else find_pool()
    args.datasets = [d.strip() for d in args.datasets.split(",") if d.strip()]
    args.models = [m.strip() for m in args.models.split(",") if m.strip()]
    sample = sample_pool(pool, args.datasets, args.per_dataset, args.seed)
    print(f"[pool] {pool} sampled={len(sample)} ({dict(collections.Counter(r['dataset'] for r in sample))})")

    all_results = []
    for group in args.models:
        print(f"\n=== {group} ===", flush=True)
        t0 = time.time()
        res = evaluate_group(group, sample, args.base_url, key, args)
        for r in res:
            r["group"] = group
        all_results.extend(res)
        ok = sum(1 for r in res if r["correct"])
        print(f"=== {group} done: {ok}/{len(res)} correct in {int(time.time() - t0)}s ===", flush=True)

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    summary = summarize(all_results)
    md_path, js_path = write_report(all_results, summary, args, ts, Path(args.output_dir))
    print("\n" + "=" * 60)
    for group, gsum in summary.items():
        o = gsum["_overall"]
        acc = "-" if o["accuracy"] is None else f"{o['accuracy'] * 100:.1f}%"
        eacc = "-" if o["answered_accuracy"] is None else f"{o['answered_accuracy'] * 100:.1f}%"
        print(f"{group:<10} raw {o['correct']}/{o['n']} = {acc}  answered {o['answered_correct']}/{o['answered_n']} = {eacc}  "
              f"empty={o['empty_content']} errors={o['http_errors']} fallbacks={o['fallback_requests']}")
        for ds, s in gsum.items():
            if ds == "_overall":
                continue
            a = "-" if s["accuracy"] is None else f"{s['accuracy'] * 100:.1f}%"
            print(f"  {ds:<10} {s['correct']}/{s['n']} = {a}  empty={s['empty_content']} avg={s['avg_latency_ms']}ms")
    print(f"[REPORT] {md_path}\n[REPORT] {js_path}")


if __name__ == "__main__":
    main()
