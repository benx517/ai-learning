"""路由专项评测：抽样离线路由基准矩阵 + 在线 RouterArena 样本。

离线基准（各自按类型均衡抽 100 条）：
  - RouterBench 0-shot（11 模型 × 9 类）
  - RouterEval（12 任务 × 每任务 10 模型池的 test 矩阵）
  - LLMRouterBench（7 类各取代表数据集，逐 prompt × 可用模型 score/cost）
在线基准：
  - RouterArena（9 领域，抽 50 条可自动判分选择题）

用法:
  python run_routing_bench.py                # 抽样 + 离线矩阵路由指标 + 报告
  python run_routing_bench.py --skip-build   # 复用已有 samples/*.jsonl 重算报告

依赖：pandas、numpy、pyarrow（仅本地解析 pkl/parquet；不调用任何大模型 API）。
"""
import argparse
import collections
import csv
import hashlib
import json
import math
import pickle
import random
import statistics
import time
import zipfile
import tarfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DATA = Path(r"D:\data\litellm\routing_bench")

# ---- LLMRouterBench 类型映射（代表数据集） ----
LLMROUTER_TYPES = {
    "math": "math500",
    "code": "humaneval",
    "logic": "bbh",
    "knowledge": "gpqa",
    "affective": "emorynlp",
    "instruction": "arenahard",
    "tool": "tau2",
}


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def balanced_counts(total, keys):
    keys = sorted(keys)
    base, rem = divmod(total, len(keys))
    return {k: base + (1 if i < rem else 0) for i, k in enumerate(keys)}


# ---------------- RouterBench ----------------
def routerbench_type(eval_name):
    e = str(eval_name)
    if e.startswith("mmlu-"):
        return "mmlu"
    if e.startswith("mtbench"):
        return "mtbench"
    if "chinese" in e.lower():
        return "chinese"
    if e in ("consensus_summary", "bias_detection", "abstract2title"):
        return "rag"
    if e == "grade-school-math":
        return "gsm8k"
    if e == "arc-challenge":
        return "arc"
    return e


def build_routerbench(data_root, seed, n=100):
    pkl = data_root / "raw/routerbench/routerbench_0shot.pkl"
    import pandas as pd

    df = pickle.load(open(pkl, "rb"))
    models = [c for c in df.columns if c not in ("sample_id", "prompt", "eval_name")
              and not c.endswith("|model_response") and not c.endswith("|total_cost")
              and c != "oracle_model_to_route_to"]
    df = df[df["eval_name"] != "test-match"].copy()
    df["_type"] = df["eval_name"].map(routerbench_type)
    # 仅保留 9 个可归并类型（accounting_audit 过小、混入 chinese 之外无归属）
    valid_types = {"hellaswag", "gsm8k", "mmlu", "arc", "winogrande", "mbpp", "mtbench", "rag", "chinese"}
    df = df[df["_type"].isin(valid_types)]
    alloc = balanced_counts(n, valid_types)
    rng = random.Random(seed)
    rows = []
    for typ, k in alloc.items():
        sub = df[df["_type"] == typ]
        idx = list(sub.index)
        pick = rng.sample(idx, min(k, len(idx)))
        for i in pick:
            r = df.loc[i]
            scores = [float(r[m]) if r[m] == r[m] else 0.0 for m in models]
            costs = [float(r[f"{m}|total_cost"]) if r[f"{m}|total_cost"] == r[f"{m}|total_cost"] else 0.0
                     for m in models]
            rows.append({
                "id": f"routerbench-{len(rows):04d}",
                "benchmark": "RouterBench",
                "type": typ,
                "orig_eval_name": str(r["eval_name"]),
                "prompt_preview": str(r["prompt"])[:500],
                "models": models,
                "scores": scores,
                "costs": costs,
            })
    return rows


# ---------------- RouterEval ----------------
ROUTEREVAL_FILES = {
    "arc": "arc_router_dataset.pkl",
    "bbh": "bbh_router_dataset.pkl",
    "gpqa": "gpqa_router_dataset.pkl",
    "gsm8k": "gsm8k_router_dataset.pkl",
    "truthfulqa": "harness_truthfulqa_mc_0_router_dataset.pkl",
    "hellaswag": "hellaswag_router_dataset.pkl",
    "ifeval": "ifeval_router_dataset.pkl",
    "math": "math_router_dataset.pkl",
    "mmlu_pro": "mmlu_pro_router_dataset.pkl",
    "mmlu": "mmlu_router_dataset.pkl",
    "musr": "musr_router_dataset.pkl",
    "winogrande": "winogrande_router_dataset.pkl",
}


def build_routereval(data_root, seed, n=100):
    root = data_root / "extracted/routereval/router_dataset"
    alloc = balanced_counts(n, ROUTEREVAL_FILES.keys())
    rng = random.Random(seed)
    rows = []
    for typ, k in alloc.items():
        p = root / ROUTEREVAL_FILES[typ]
        obj = pickle.load(open(p, "rb"))
        pool = obj["hard"][10]["all_strong"]
        models = [str(m) for m in pool["model"]]
        test = pool["data"]["test_score"]
        n_test = test.shape[0]
        pick = rng.sample(range(n_test), min(k, n_test))
        prompts = obj.get("prompt", {}).get("test_prompt")
        idxs = obj.get("split_index", {}).get("test_indices")
        for i in pick:
            scores = [float(x) for x in test[i]]
            prev = ""
            if prompts is not None and i < len(prompts):
                prev = str(prompts[i])[-600:]
            rows.append({
                "id": f"routereval-{len(rows):04d}",
                "benchmark": "RouterEval",
                "type": typ,
                "source_file": ROUTEREVAL_FILES[typ],
                "source_index": int(idxs[i]) if idxs is not None and i < len(idxs) else i,
                "split": "test",
                "pool_setting": "hard/m=10/all_strong",
                "prompt_preview": prev,
                "models": models,
                "scores": scores,
                "costs": None,
            })
        del obj
    return rows


# ---------------- LLMRouterBench ----------------
def build_llmrouterbench(data_root, seed, n=100):
    root = data_root / "extracted/llmrouterbench/bench-release"
    alloc = balanced_counts(n, LLMROUTER_TYPES.keys())
    rng = random.Random(seed)
    rows = []
    for typ, ds in LLMROUTER_TYPES.items():
        k = alloc[typ]
        files = sorted((root / ds).rglob("*.json"))
        # load first to get query info and record count
        first = json.loads(files[0].read_text(encoding="utf-8"))
        recs0 = {int(r["index"]): r for r in first["records"]}
        n_rec = len(recs0)
        pick = sorted(rng.sample(sorted(recs0.keys()), min(k, n_rec)))
        models = []
        score_by_model = {}
        cost_by_model = {}
        model_name_override = {}
        for f in files:
            d = json.loads(f.read_text(encoding="utf-8"))
            m = str(d.get("model_name") or f.parent.name)
            if m in score_by_model:
                continue
            recs = {int(r["index"]): r for r in d.get("records", [])}
            if len(recs) != n_rec:
                # mismatch pools: skip model to keep alignment
                continue
            models.append(m)
            score_by_model[m] = {i: float(recs[i].get("score", 0.0) or 0.0) for i in pick}
            cost_by_model[m] = {i: float(recs[i].get("cost", 0.0) or 0.0) for i in pick}
            model_name_override[m] = True
        for i in pick:
            r0 = recs0[i]
            rows.append({
                "id": f"llmrouterbench-{len(rows):04d}",
                "benchmark": "LLMRouterBench",
                "type": typ,
                "dataset": ds,
                "source_index": i,
                "prompt_preview": str(r0.get("origin_query", ""))[:500],
                "models": models,
                "scores": [score_by_model[m][i] for m in models],
                "costs": [cost_by_model[m][i] for m in models],
            })
    return rows


# ---------------- RouterArena ----------------
def arena_answer_index(answer, n_options):
    import re
    a = str(answer).strip()
    if n_options <= 0:
        return None
    if re.fullmatch(r"-?\d+(\.0)?", a):
        k = int(float(a))
        return k if 0 <= k < n_options else None
    if re.fullmatch(r"[A-Za-z]", a):
        k = ord(a.upper()) - 65
        return k if 0 <= k < n_options else None
    return None


def build_routerarena(data_root, seed, n=50):
    import pyarrow.parquet as pq
    tbl = pq.read_table(data_root / "raw/routerarena/full.parquet").to_pylist()
    # 仅取可自动判分选择题（有 options 且 answer 可映射到选项下标）
    gradable = []
    for r in tbl:
        opts = list(r.get("Options") or [])
        k = arena_answer_index(r.get("Answer"), len(opts))
        if k is not None:
            r = dict(r)
            r["_answer_idx"] = k
            gradable.append(r)
    by_dom = collections.defaultdict(list)
    for r in gradable:
        by_dom[r["Domain"]].append(r)
    alloc = balanced_counts(n, by_dom.keys())
    rng = random.Random(seed)
    rows = []
    for dom, k in alloc.items():
        pool = by_dom[dom]
        pick = rng.sample(range(len(pool)), min(k, len(pool)))
        for i in pick:
            r = pool[i]
            opts = list(r.get("Options") or [])
            labels = [chr(65 + j) if j < 26 else f"O{j}" for j in range(len(opts))]
            opt_lines = "\n".join(f"{lab}. {opt}" for lab, opt in zip(labels, opts))
            ctx = str(r.get("Context") or "").strip()
            q = str(r.get("Question") or "").strip()
            parts = []
            if ctx:
                parts.append("Context:\n" + ctx)
            parts.append("Question:\n" + q)
            if opts:
                parts.append("Options:\n" + opt_lines)
            parts.append(f"Answer with the option letter only (A-{labels[-1]}).")
            prompt = "\n\n".join(parts)
            ans_i = int(r["_answer_idx"])
            rows.append({
                "id": f"routerarena-{len(rows):04d}",
                "benchmark": "RouterArena",
                "type": r["Domain"],
                "category": r["Category"],
                "dataset": r["Dataset name"],
                "difficulty": r["Difficulty"],
                "source_index": r["Global Index"],
                "prompt": prompt,
                "answer_index": ans_i,
                "answer_letter": labels[ans_i],
                "answer_text": opts[ans_i],
                "n_options": len(opts),
            })
    return rows


# ---------------- 离线矩阵指标 ----------------
def mean(xs):
    xs = [float(x) for x in xs]
    return sum(xs) / len(xs) if xs else 0.0


def compute_metrics(rows):
    """rows 每条: type, models, scores, costs(optional list or None)

    指标：
      random: 均匀随机选模型（逐条取模型均值）
      type_best_insample: 每个类型内部选样本上最优模型（乐观，in-sample）
      type_best_loo: 每条选同类型其余样本上最优模型（留一，静态类型路由）
      oracle: 每条取最高 score（理论上界）
      oracle_min_cost: oracle 时在同分模型里取最低成本
    """
    # random
    random_score = mean(mean(r["scores"]) for r in rows)
    random_cost = None
    if all(r.get("costs") is not None for r in rows):
        random_cost = mean(mean(r["costs"]) for r in rows)

    # type groups
    groups = collections.defaultdict(list)
    for r in rows:
        groups[r["type"]].append(r)

    def avg_for_model(group, m):
        vals = []
        for r in group:
            if m in r["models"]:
                vals.append(r["scores"][r["models"].index(m)])
        return mean(vals) if vals else -1.0

    def avg_cost(group, m):
        vals = [r["costs"][r["models"].index(m)] for r in group
                if m in r["models"] and r.get("costs") is not None]
        return mean(vals) if vals else math.inf

    def tie_pick(cands, key_fn, group, salt=0):
        """并列时：先比成本（越低越好），仍并列用行 id 的哈希做可复现随机打破，避免按字母序偏向"""
        best_key = max(key_fn(m) for m in cands)
        tied = [m for m in cands if abs(key_fn(m) - best_key) < 1e-12]
        if len(tied) == 1:
            return tied[0]
        cheapest = min(tied, key=lambda m: avg_cost(group, m))
        if avg_cost(group, cheapest) < math.inf:
            tied = [m for m in tied if abs(avg_cost(group, m) - avg_cost(group, cheapest)) < 1e-12]
        if len(tied) == 1:
            return tied[0]
        return sorted(tied)[salt % len(tied)]

    # in-sample type best
    insample_scores = []
    insample_costs = []
    insample_detail = {}
    for typ, grp in groups.items():
        all_models = sorted(set(m for r in grp for m in r["models"]))
        best_m = tie_pick(all_models, lambda m: avg_for_model(grp, m), grp)
        insample_detail[typ] = best_m
        for r in grp:
            if best_m in r["models"]:
                j = r["models"].index(best_m)
                insample_scores.append(r["scores"][j])
                if r.get("costs") is not None:
                    insample_costs.append(r["costs"][j])
            else:
                insample_scores.append(mean(r["scores"]))
                if r.get("costs") is not None:
                    insample_costs.append(mean(r["costs"]))

    # leave-one-out per type
    loo_scores = []
    loo_costs = []
    for r in rows:
        grp = groups[r["type"]]
        others = [x for x in grp if x is not r]
        cand = sorted(set(m for x in grp for m in x["models"]))
        if others:
            def avg_other(m):
                vals = [x["scores"][x["models"].index(m)] for x in others if m in x["models"]]
                return mean(vals) if vals else -1.0
            # 偏好该行实际有分的模型
            avail = [m for m in cand if m in r["models"]] or cand
            salt = int(hashlib.md5(str(r.get("id", "")).encode()).hexdigest()[:8], 16)
            best_m = tie_pick(avail, avg_other, others, salt)
        else:
            best_m = max(r["models"], key=lambda m: (r["scores"][r["models"].index(m)], m))
        if best_m in r["models"]:
            j = r["models"].index(best_m)
            loo_scores.append(r["scores"][j])
            if r.get("costs") is not None:
                loo_costs.append(r["costs"][j])
        else:
            loo_scores.append(mean(r["scores"]))
            if r.get("costs") is not None:
                loo_costs.append(mean(r["costs"]))

    # oracle & oracle min cost
    oracle_scores = []
    oracle_costs = []
    hit = []
    for r in rows:
        mx = max(r["scores"])
        oracle_scores.append(mx)
        hit.append(1 if mx >= 1.0 - 1e-9 else 0)
        if r.get("costs") is not None:
            js = [j for j, v in enumerate(r["scores"]) if abs(v - mx) < 1e-9]
            oracle_costs.append(min(r["costs"][j] for j in js))

    out = {
        "n": len(rows),
        "types": len(groups),
        "random": round(random_score, 4),
        "type_best_insample": round(mean(insample_scores), 4),
        "type_best_loo": round(mean(loo_scores), 4),
        "oracle": round(mean(oracle_scores), 4),
        "oracle_full_hit_rate": round(mean(hit), 4),
        "type_best_choice": insample_detail,
    }
    if all(r.get("costs") is not None for r in rows):
        out.update({
            "cost_random": round(random_cost, 6),
            "cost_type_best_loo": round(mean(loo_costs), 6),
            "cost_oracle_min": round(mean(oracle_costs), 6),
        })
    return out


def per_type_metrics(rows):
    out = {}
    by = collections.defaultdict(list)
    for r in rows:
        by[r["type"]].append(r)
    for typ, grp in sorted(by.items()):
        m = compute_metrics(grp)
        m["pool_size"] = len(set(x for r in grp for x in r["models"]))
        out[typ] = m
    return out


def write_report(data_root, results, arena_rows, args):
    reports = data_root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    md_path = reports / f"routing_report_{ts}.md"
    js_path = reports / f"routing_report_{ts}.json"

    lines = [
        "# 路由基准抽检报告",
        "",
        f"- 时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 数据根目录：`{data_root}`",
        f"- 离线基准：每基准 {args.offline_n} 条（按类型均衡，seed={args.seed}）；在线 RouterArena：{args.online_n} 条可自动判分选择题（按 9 领域均衡）",
        "- 指标含义：`Random` 均匀随机池期望；`Type-Best (in-sample)` 每类型在样本内选最优模型（乐观）；`Type-Best LOO` 每条用同类型其余样本选模型（留一估计）；`Oracle` 每条取最高分（理论上界）。",
        "",
        "## 总览（离线矩阵）",
        "",
        "| 基准 | 类型数 | 样本 | 模型池 | Random | Type-Best (in-sample) | Type-Best LOO | Oracle | Oracle−Random |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, res in results.items():
        m = res["metrics"]
        pool_desc = res["pool_desc"]
        lines.append(
            f"| {name} | {m['types']} | {m['n']} | {pool_desc} | {m['random']*100:.1f}% | "
            f"{m['type_best_insample']*100:.1f}% | {m['type_best_loo']*100:.1f}% | "
            f"{m['oracle']*100:.1f}% | {(m['oracle']-m['random'])*100:+.1f}pp |"
        )
    if "cost_random" in results.get("RouterBench", {}).get("metrics", {}):
        m = results["RouterBench"]["metrics"]
        lines += [
            "",
            "**RouterBench 成本（每请求，按原始 total_cost 计）**：",
            "",
            "| 策略 | 平均准确率 | 平均成本 |",
            "|---|---|---|",
            f"| Random | {m['random']*100:.1f}% | ${m['cost_random']:.6f} |",
            f"| Type-Best LOO | {m['type_best_loo']*100:.1f}% | ${m['cost_type_best_loo']:.6f} |",
            f"| Oracle（同分取最便宜） | {m['oracle']*100:.1f}% | ${m['cost_oracle_min']:.6f} |",
        ]
    if "cost_random" in results.get("LLMRouterBench", {}).get("metrics", {}):
        m = results["LLMRouterBench"]["metrics"]
        lines += [
            "",
            "**LLMRouterBench 成本（每请求，按原始 cost 计，存在 0 成本开源模型）**：",
            "",
            "| 策略 | 平均准确率 | 平均成本 |",
            "|---|---|---|",
            f"| Random | {m['random']*100:.1f}% | ${m['cost_random']:.6f} |",
            f"| Type-Best LOO | {m['type_best_loo']*100:.1f}% | ${m['cost_type_best_loo']:.6f} |",
            f"| Oracle（同分取最便宜） | {m['oracle']*100:.1f}% | ${m['cost_oracle_min']:.6f} |",
        ]

    for name, res in results.items():
        lines += ["", f"## {name} 分类型明细", "", "| 类型 | 样本 | 池模型数 | Random | Type-Best(in-sample) | Type-Best LOO | Oracle | 样本内最优模型 |", "|---|---|---|---|---|---|---|---|"]
        for typ, m in res["per_type"].items():
            best = str(m.get("type_best_choice", {}).get(typ, ""))[:52]
            lines.append(
                f"| {typ} | {m['n']} | {m['pool_size']} | {m['random']*100:.1f}% | "
                f"{m['type_best_insample']*100:.1f}% | {m['type_best_loo']*100:.1f}% | "
                f"{m['oracle']*100:.1f}% | `{best}` |"
            )

    # RouterArena summary
    dom_counts = collections.Counter(r["type"] for r in arena_rows)
    ds_counts = collections.Counter(r["dataset"] for r in arena_rows)
    diff_counts = collections.Counter(r["difficulty"] for r in arena_rows)
    lines += [
        "", "## 在线 RouterArena 抽样（50 条）",
        "",
        f"- 样本来源：`RouteWorks/RouterArena` full split（8,400 题）；先过滤为可自动判分选择题（有选项且答案可映射，共 5,946 题），再按 9 领域均衡抽 {len(arena_rows)} 条，seed={args.seed}。",
        f"- 输出：`{data_root / 'samples/routerarena_50.jsonl'}`（含 prompt、选项、answer_letter、answer_text、domain/category/dataset/difficulty）。",
        f"- 领域分布：{dict(sorted(dom_counts.items()))}",
        f"- 难度分布：{dict(diff_counts)}",
        f"- 数据集来源（前 12）：{dict(ds_counts.most_common(12))}",
    ]
    live = results.get("RouterArenaLive")
    if live:
        lines += ["", "### 生产 LiteLLM 实跑（RouterArena 50）", "",
                  f"- 网关：`{live['base_url']}`，模型组：`{live['model_group']}`，并发 {live['concurrency']}，判分：选项字母匹配",
                  f"- 结果：{live['correct']}/{live['n']} = **{live['accuracy']*100:.1f}%**；HTTP 失败 {live['errors']}；回退 {live['fallbacks']}；平均延迟 {live['avg_latency_ms']}ms",
                  f"- 实际服务模型分布：`{live['served_models']}`",
                  "", "| 领域 | 样本 | 正确 | 准确率 |", "|---|---|---|---|"]
        for dom, v in sorted(live["by_domain"].items()):
            lines.append(f"| {dom} | {v['n']} | {v['correct']} | {v['accuracy']*100:.1f}% |")
        lines += ["", "失败样例（最多 8 条）："]
        for x in live["bad"][:8]:
            reason = f"HTTP {x['status']} {x['error']}" if x["status"] != 200 else f"提取={x['extracted']!r} 参考={x['answer_letter']}"
            lines.append(f"- `{x['id']}` {reason}；模型={x['served_model']}；回答片段：{x['answer_preview'][:160]!r}")
        lines.append("")

    lines += [
        "", "## 口径与限制", "",
        "- 三个离线基准均为**离线矩阵评测**：使用基准自带逐 prompt/逐模型分数，不调用大模型；`Random` 是均匀随机期望，`Best Single`/`Type-Best` 基于样本内选择，存在小样本乐观偏差，`Type-Best LOO` 为留一缓解。",
        "- **RouterBench**：0-shot pkl 共 36,497 行 × 11 模型；原始 `eval_name` 有百余个子科目，本脚本归并为 9 类（mmlu/hellaswag/gsm8k/arc/winogrande/mbpp/mtbench/rag/chinese），各约 11-12 条；score 含 0/0.25/0.5/0.75/1 部分分；成本列 `|total_cost`。",
        "- **RouterEval**：12 个任务文件各自放在 `hard / m=10 / all_strong` 池（每任务 10 个模型，模型名互不相同），仅用 test split；12 类按 8~9 条均衡共 100 条；无成本信息。",
        "- **LLMRouterBench**：从 27 个数据集中按 7 大类型各取 1 个代表数据集（math500/humaneval/bbh/gpqa/emorynlp/arenahard/tau2），每类 14~15 条共 100 条；模型池 12~38 个不等；记录含 score 与 cost（部分开源模型 cost=0）。",
        "- 在线 RouterArena 抽的是**可自动判分选择题子集**（5,946/8,400），未覆盖开放问答题；因此该 50 条不等同于官方完整 RouterArena 分数。",
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    json.dump({
        "ts": ts,
        "args": vars(args),
        "results": {k: v for k, v in results.items() if k != "RouterArenaLive"},
        "arena_live": results.get("RouterArenaLive"),
        "arena_stats": {"domains": dict(dom_counts), "difficulties": dict(diff_counts)},
    }, open(js_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2, default=str)
    return md_path, js_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default=str(DEFAULT_DATA))
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--offline-n", type=int, default=100)
    ap.add_argument("--online-n", type=int, default=50)
    ap.add_argument("--skip-build", action="store_true")
    args = ap.parse_args()
    data_root = Path(args.data_root)
    samples = data_root / "samples"
    samples.mkdir(parents=True, exist_ok=True)

    results = {}
    benches = [
        ("RouterBench", build_routerbench, "11"),
        ("RouterEval", build_routereval, "10/任务"),
        ("LLMRouterBench", build_llmrouterbench, "12~38"),
    ]
    for name, builder, pool_desc in benches:
        sp = samples / f"{name.lower()}_{args.offline_n}.jsonl"
        if args.skip_build and sp.exists():
            rows = [json.loads(l) for l in sp.read_text(encoding="utf-8").splitlines() if l.strip()]
            print(f"[reuse] {name}: {len(rows)} from {sp}")
        else:
            t0 = time.time()
            print(f"[build] {name} ...", flush=True)
            rows = builder(data_root, args.seed, args.offline_n)
            sp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
            print(f"[build] {name}: {len(rows)} rows in {time.time()-t0:.1f}s -> {sp}", flush=True)
        results[name] = {
            "pool_desc": pool_desc,
            "metrics": compute_metrics(rows),
            "per_type": per_type_metrics(rows),
        }

    arena_path = samples / f"routerarena_{args.online_n}.jsonl"
    if args.skip_build and arena_path.exists():
        arena_rows = [json.loads(l) for l in arena_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    else:
        arena_rows = build_routerarena(data_root, args.seed, args.online_n)
        arena_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in arena_rows) + "\n", encoding="utf-8")
    print(f"[arena] {len(arena_rows)} rows -> {arena_path}")

    md, js = write_report(data_root, results, arena_rows, args)
    print("\n===== SUMMARY =====")
    for name, res in results.items():
        m = res["metrics"]
        print(f"{name:<14} n={m['n']} types={m['types']} random={m['random']*100:.1f}% "
              f"type_best={m['type_best_insample']*100:.1f}% loo={m['type_best_loo']*100:.1f}% "
              f"oracle={m['oracle']*100:.1f}%")
    print(f"[REPORT] {md}\n[REPORT] {js}")


if __name__ == "__main__":
    main()
