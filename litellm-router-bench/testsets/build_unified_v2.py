"""构建统一路由测试集 v2（300 条 A 层回放核心，全部带 ref_matrix）。

设计口径（见《统一路由测试集与评测方案》v2 清单）：
  - 300 条全部来自带「模型 × 样本」矩阵的基准：RouterBench 125 + LLMRouterBench 175；
    不含 RouterEval（无 costs）、不含 RouterArena（无矩阵，B 层已取消）。
  - 7 个服务类型 × 3 档难度（easy/medium/hard）× 答案形态（GT 220 / 开放式 80），配额见 PLAN / GRID。
  - 难度：每个源数据集内部按模型池平均通过率排序等分三分位（同分按 prompt sha256 稳定打散），
    记为 matrix_pass_tercile；不跨基准比较绝对通过率。
  - 部署列：每个来源按本地模型池显式选 cheap/mid/flagship 三个真实模型列（TRIADS），
    写进每行 ref_matrix.deployment_cols（deployment id -> 列号）；全量模型池仍保留用于难度计算。
  - 去重：规范化 prompt（strip）sha256 全局唯一，且与 v1 测试集无重叠。

用法：
  python build_unified_v2.py
  python build_unified_v2.py --data-root <routing_bench 根> --out <输出目录> --v1-testset <v1 jsonl>

默认路径：
  --data-root   $ROUTING_BENCH_DATA 或 <脚本目录>/data
  --out         $UNIFIED_V2_OUT 或 <脚本目录>/unified_v2
  --v1-testset  v1 测试集（默认 $UNIFIED_OUT/routing_eval.jsonl），用于排除旧样本重叠

依赖：pandas、numpy、pyarrow（构建时需要）。
"""
from __future__ import annotations

import argparse
import collections
import glob
import hashlib
import json
import pickle
import random
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import BENCH_DATA, default_unified_out  # noqa: E402

SCHEMA_VERSION = "2.0"
SEED = 42
THRESHOLD = 0.5
DIFF_ORDER = ("easy", "medium", "hard")

DEPLOYMENT_IDS = ("mock-gpt-6-luna", "mock-gpt-6.1-sol", "mock-gpt-6.1-aster")
TIER_NAME = {"mock-gpt-6-luna": "luna", "mock-gpt-6.1-sol": "sol", "mock-gpt-6.1-aster": "aster"}

# 每个来源的 cheap / mid / flagship 三列（真实模型名，顺序固定：luna/sol/aster）
TRIADS = {
    # RouterBench：11 个模型全列覆盖，价格阶梯 1 : 10 : 13.5，救回结构 67/14/11/8
    "RouterBench:gsm8k": ("gpt-3.5-turbo-1106", "claude-v2", "gpt-4-1106-preview"),
    "RouterBench:mmlu": ("gpt-3.5-turbo-1106", "claude-v2", "gpt-4-1106-preview"),
    "RouterBench:hellaswag": ("gpt-3.5-turbo-1106", "claude-v2", "gpt-4-1106-preview"),
    "RouterBench:mtbench": ("gpt-3.5-turbo-1106", "claude-v2", "gpt-4-1106-preview"),
    # LLM 小模型组（仅 20 个小模型，无大模型列）
    "LLMRouterBench:math500": ("Llama-3.1-8B-Instruct", "Qwen3-8B", "DeepSeek-R1-0528-Qwen3-8B"),
    "LLMRouterBench:bbh": ("Llama-3.1-8B-Instruct", "Qwen3-8B", "DeepSeek-R1-0528-Qwen3-8B"),
    "LLMRouterBench:emorynlp": ("Llama-3.1-8B-Instruct", "Qwen3-8B", "DeepSeek-R1-0528-Qwen3-8B"),
    # LLM 混合组（33~38 列，含大模型）
    "LLMRouterBench:gpqa": ("Llama-3.1-8B-Instruct", "Qwen3-8B", "gpt-5"),
    "LLMRouterBench:arenahard": ("Llama-3.1-8B-Instruct", "Qwen3-8B", "gpt-5"),
    "LLMRouterBench:arenahard_math": ("Llama-3.1-8B-Instruct", "Qwen3-8B", "gpt-5"),
    "LLMRouterBench:arenahard_creative_writing": ("Llama-3.1-8B-Instruct", "Qwen3-8B", "gpt-5"),
    # tau2：仅 12 个大模型
    "LLMRouterBench:tau2": ("gemini-2.5-flash", "deepseek-v3.1-terminus", "gpt-5"),
}

# 目标配额 (type, form, (easy, medium, hard), [(source_key, 条数)])
PLAN = [
    ("math", "gt", (15, 15, 15), [("RouterBench:gsm8k", 25), ("LLMRouterBench:math500", 20)]),
    ("math", "open", (2, 2, 1), [("LLMRouterBench:arenahard_math", 5)]),
    ("logic", "gt", (13, 13, 14), [("LLMRouterBench:bbh", 40)]),
    ("knowledge", "gt", (19, 18, 18), [("RouterBench:mmlu", 40), ("LLMRouterBench:gpqa", 15)]),
    ("language", "gt", (13, 14, 13), [("RouterBench:hellaswag", 40)]),
    ("language", "open", (2, 1, 2), [("LLMRouterBench:arenahard_creative_writing", 5)]),
    ("instruction", "open", (13, 14, 13), [("RouterBench:mtbench", 20), ("LLMRouterBench:arenahard", 20)]),
    ("tool", "open", (10, 10, 10), [("LLMRouterBench:tau2", 30)]),
    ("affective", "gt", (13, 13, 14), [("LLMRouterBench:emorynlp", 40)]),
]

RB_GROUPS = {
    "gsm8k": {"type": "math", "form": "gt", "split": "0shot",
              "match": lambda e: e == "grade-school-math"},
    "mmlu": {"type": "knowledge", "form": "gt", "split": "0shot",
             "match": lambda e: e.startswith("mmlu-")},
    "hellaswag": {"type": "language", "form": "gt", "split": "0shot",
                  "match": lambda e: e == "hellaswag"},
    "mtbench": {"type": "instruction", "form": "open", "split": "0shot",
                "match": lambda e: e.startswith("mtbench")},
}

LLM_SPECS = {
    "math500": {"type": "math", "form": "gt", "split": "release"},
    "bbh": {"type": "logic", "form": "gt", "split": "release"},
    "gpqa": {"type": "knowledge", "form": "gt", "split": "release"},
    "emorynlp": {"type": "affective", "form": "gt", "split": "release"},
    "arenahard": {"type": "instruction", "form": "open", "split": "release"},
    "arenahard_math": {"type": "math", "form": "open", "split": "release"},
    "arenahard_creative_writing": {"type": "language", "form": "open", "split": "release"},
    "tau2": {"type": "tool", "form": "open", "split": "release"},
}

DATASET_ORDER = ["gsm8k", "mmlu", "hellaswag", "mtbench",
                 "math500", "bbh", "gpqa", "emorynlp",
                 "arenahard", "arenahard_math", "arenahard_creative_writing", "tau2"]


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def load_jsonl(path: Path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def read_parquet_answers(data_root: Path):
    """RouterBench 附带 parquet（gsm8k/mmlu/hellaswag）的 prompt -> answer。"""
    import pandas as pd

    maps = {}
    for name in ("gsm8k", "mmlu", "hellaswag"):
        df = pd.read_parquet(data_root / f"raw/routerbench/{name}.parquet")
        m = {}
        for prompt, ans in zip(df["prompt"].astype(str), df["answer"]):
            m.setdefault(prompt.strip(), ans)
        maps[name] = m
    return maps


def rb_answer(ds: str, prompt: str, answers: dict):
    """返回 (answer, grader, fmt)。"""
    if ds == "gsm8k":
        v = answers["gsm8k"].get(prompt.strip())
        if v is None:
            return {"type": "none"}, {"type": "none", "spec": {}}, "none"
        try:
            num = float(v)
            num = int(num) if num.is_integer() else num
        except Exception:
            num = str(v)
        return ({"type": "numeric", "value": num, "accept": [str(num)]},
                {"type": "numeric", "spec": {"tolerance": 1e-6}}, "numeric")
    if ds in ("mmlu", "hellaswag"):
        v = answers[ds].get(prompt.strip())
        if v is None:
            return {"type": "none"}, {"type": "none", "spec": {}}, "none"
        letter = str(v).strip().upper()[:1]
        return ({"type": "mcq_letter", "letter": letter, "accept": [letter]},
                {"type": "mcq_letter", "spec": {"case_sensitive": False, "accept": [letter]}},
                "mcq_letter")
    return {"type": "none"}, {"type": "none", "spec": {}}, "none"


def llm_answer(ds: str, gt):
    if ds == "math500":
        return ({"type": "math_expr", "value": str(gt) if gt is not None else None},
                {"type": "math_expr", "spec": {"note": "LaTeX/数值表达式，需符号/数值归一化"}},
                "math_expr")
    if ds == "bbh":
        g = str(gt).strip() if gt is not None else None
        return ({"type": "exact", "value": g, "accept": [g, g.lower()] if g else []},
                {"type": "exact", "spec": {"case_sensitive": False}}, "exact")
    if ds in ("gpqa", "emorynlp"):
        letter = str(gt).strip().upper() if gt is not None else None
        return ({"type": "mcq_letter", "letter": letter, "accept": [letter] if letter else []},
                {"type": "mcq_letter", "spec": {"case_sensitive": False, "accept": [letter] if letter else []}},
                "mcq_letter")
    return {"type": "none"}, {"type": "none", "spec": {}}, "none"


def load_routerbench(data_root: Path):
    df = pickle.load(open(data_root / "raw/routerbench/routerbench_0shot.pkl", "rb"))
    models = sorted([c for c in df.columns
                     if "|" not in c and c not in ("sample_id", "prompt", "eval_name", "oracle_model_to_route_to")],
                    key=str.lower)
    answers = read_parquet_answers(data_root)
    pools = {}
    stats = collections.Counter()
    for ds, spec in RB_GROUPS.items():
        sel = df[df["eval_name"].map(spec["match"])]
        seen = set()
        rows = []
        trio = TRIADS[f"RouterBench:{ds}"]
        for m in trio:
            if m not in models:
                raise RuntimeError(f"triad model {m} not in RouterBench models {models}")
        for idx, r in sel.iterrows():
            prompt = str(r["prompt"])
            h = sha256_text(prompt.strip())
            if h in seen:
                stats["rb_dup_dropped"] += 1
                continue
            seen.add(h)
            scores = [0.0 if r[m] != r[m] else float(r[m]) for m in models]
            costs = []
            for m in models:
                c = r[m + "|total_cost"]
                costs.append(0.0 if c != c else float(c))
            ans, grader, fmt = rb_answer(ds, prompt, answers)
            form = "open" if fmt == "none" else "gt"
            if form != spec["form"]:
                raise RuntimeError(f"RB {ds} form mismatch {form} vs {spec['form']}")
            rows.append({
                "key": f"RouterBench:{ds}", "benchmark": "RouterBench", "dataset": ds,
                "split": spec["split"], "type": spec["type"], "form": form,
                "orig_id": str(r["sample_id"]), "orig_type": ds,
                "orig_index": int(idx), "orig_eval_name": str(r["eval_name"]),
                "prompt": prompt, "prompt_sha": h,
                "scores": scores, "costs": costs,
                "pass_rate": sum(scores) / len(scores),
                "answer": ans, "grader": grader, "fmt": fmt,
            })
        pools[f"RouterBench:{ds}"] = {
            "key": f"RouterBench:{ds}", "benchmark": "RouterBench", "dataset": ds, "split": spec["split"],
            "type": spec["type"], "form": spec["form"], "models": models, "rows": rows,
            "triad": trio,
        }
        stats[f"pool_rows_{ds}"] = len(rows)
    return pools, stats


def load_llm(data_root: Path):
    root = data_root / "extracted/llmrouterbench/bench-release"
    pools = {}
    stats = collections.Counter()
    for ds, spec in LLM_SPECS.items():
        files = sorted(glob.glob(str(root / ds / "**" / "*.json"), recursive=True))
        if not files:
            raise RuntimeError(f"no files for LLM dataset {ds} under {root}")
        model_data = {}
        meta_recs = None
        for f in files:
            obj = json.loads(Path(f).read_text(encoding="utf-8"))
            mname = obj.get("model_name") or Path(f).parent.name
            recs = obj.get("records") or []
            d = {}
            for r in recs:
                d[int(r["index"])] = (float(r.get("score") or 0.0), float(r.get("cost") or 0.0))
            model_data[mname] = d
            if meta_recs is None:
                meta_recs = {int(r["index"]): r for r in recs}
        models = sorted(model_data, key=str.lower)
        idxs = sorted(meta_recs)
        for m in models:
            if set(model_data[m]) != set(idxs):
                raise RuntimeError(f"LLM {ds} model {m} record index set differs")
        trio = TRIADS[f"LLMRouterBench:{ds}"]
        for m in trio:
            if m not in model_data:
                raise RuntimeError(f"triad model {m} not in {ds} models")
        rows = []
        for i in idxs:
            rec = meta_recs[i]
            prompt = str(rec.get("prompt") or rec.get("origin_query") or "")
            h = sha256_text(prompt.strip())
            scores = [model_data[m][i][0] for m in models]
            costs = [model_data[m][i][1] for m in models]
            gt = rec.get("ground_truth")
            gt_ok = gt not in (None, "", "None")
            ans, grader, fmt = llm_answer(ds, gt) if gt_ok else ({"type": "none"}, {"type": "none", "spec": {}}, "none")
            form = "open" if fmt == "none" else "gt"
            if form != spec["form"]:
                raise RuntimeError(f"LLM {ds} form mismatch {form} vs {spec['form']} (idx={i}, gt={gt!r})")
            rows.append({
                "key": f"LLMRouterBench:{ds}", "benchmark": "LLMRouterBench", "dataset": ds,
                "split": spec["split"], "type": spec["type"], "form": form,
                "orig_id": f"{ds}-{i}", "orig_type": ds,
                "orig_index": i, "orig_eval_name": None,
                "prompt": prompt, "prompt_sha": h,
                "scores": scores, "costs": costs,
                "pass_rate": sum(scores) / len(scores),
                "answer": ans, "grader": grader, "fmt": fmt,
            })
        # 同一来源内 prompt 去重（保留 record index 最小者）
        rows.sort(key=lambda r: r["orig_index"])
        seen = set()
        dedup = []
        for r in rows:
            if r["prompt_sha"] in seen:
                stats[f"llm_dup_dropped_{ds}"] += 1
                continue
            seen.add(r["prompt_sha"])
            dedup.append(r)
        pools[f"LLMRouterBench:{ds}"] = {
            "key": f"LLMRouterBench:{ds}", "benchmark": "LLMRouterBench", "dataset": ds, "split": spec["split"],
            "type": spec["type"], "form": spec["form"], "models": models, "rows": dedup,
            "triad": trio,
        }
        stats[f"pool_rows_{ds}"] = len(dedup)
    return pools, stats


def assign_difficulty_and_eligibility(pools, v1_shas):
    """每个源数据集内部按 pass_rate 升序三等分（同分按 prompt sha256 打散）；标记是否可抽（不与 v1 重叠）。"""
    stats = collections.Counter()
    for pkey, pool in pools.items():
        recs = pool["rows"]
        order = sorted(range(len(recs)), key=lambda i: (recs[i]["pass_rate"], recs[i]["prompt_sha"]))
        n = len(recs)
        nh = n // 3
        nm = n // 3
        for rank, i in enumerate(order):
            recs[i]["difficulty"] = "hard" if rank < nh else ("medium" if rank < nh + nm else "easy")
        for rec in recs:
            eligible = rec["prompt_sha"] not in v1_shas
            rec["eligible"] = eligible
            if not eligible:
                stats[f"v1_overlap_excluded_{pool['dataset']}"] += 1
        # 统计各档可用量（排除 v1 重叠后）
        avail = collections.Counter(r["difficulty"] for r in recs if r["eligible"])
        for d in DIFF_ORDER:
            stats[f"eligible_{pkey}_{d}"] = avail.get(d, 0)
    return stats


def allocate(amount: int, deficits):
    """按 deficits 比例拆分 amount（最大余数法）。"""
    tot = sum(deficits)
    if tot <= 0:
        raise RuntimeError("deficits exhausted")
    raw = [amount * d / tot for d in deficits]
    base = [int(x) for x in raw]
    rem = amount - sum(base)
    order = sorted(range(len(deficits)), key=lambda j: (-(raw[j] - base[j]), j))
    out = base[:]
    for j in order[:rem]:
        out[j] += 1
    for j in range(len(out)):
        if out[j] > deficits[j]:
            raise RuntimeError(f"allocate overflow: out={out} deficits={deficits} amount={amount}")
    return out


def sample_rows(pools):
    picked = []
    rng_stats = collections.Counter()
    for typ, form, targets, sources in PLAN:
        deficits = list(targets)
        for pkey, amount in sources:
            pool = pools[pkey]
            if pool["type"] != typ or pool["form"] != form:
                raise RuntimeError(f"plan mismatch for {pkey}: {pool['type']}/{pool['form']} vs {typ}/{form}")
            alloc = allocate(amount, deficits)
            for j, diff in enumerate(DIFF_ORDER):
                k = alloc[j]
                if not k:
                    continue
                cands = [r for r in pool["rows"] if r["eligible"] and r["difficulty"] == diff]
                cands.sort(key=lambda r: (r["orig_index"], r["prompt_sha"]))
                if len(cands) < k:
                    raise RuntimeError(
                        f"pool too small: {pkey} {diff} need {k} have {len(cands)}")
                seed_int = int(sha256_text(f"{SEED}:{pkey}:{diff}")[:16], 16)
                rng = random.Random(seed_int)
                chosen = rng.sample(cands, k)
                chosen.sort(key=lambda r: r["orig_index"])
                picked.extend((pkey, rec) for rec in chosen)
                deficits[j] -= k
                rng_stats[f"picked_{pkey}_{diff}"] += k
        if any(deficits):
            raise RuntimeError(f"unfilled deficits for {typ}/{form}: {deficits}")
    return picked, rng_stats


def deployment_cols_for(pool):
    trio = pool["triad"]
    models = pool["models"]
    lower = {m.lower(): i for i, m in enumerate(models)}
    idxs = []
    for m in trio:
        if m.lower() not in lower:
            raise RuntimeError(f"triad model {m} missing in pool models for {pool['key']}")
        idxs.append(lower[m.lower()])
    return {dep: idxs[k] for k, dep in enumerate(DEPLOYMENT_IDS)}


def min_tier_needed(scores, cols):
    simp = [scores[cols[dep]] >= THRESHOLD for dep in DEPLOYMENT_IDS]
    if simp[0]:
        return "luna_ok"
    if simp[1]:
        return "need_sol"
    if simp[2]:
        return "need_aster"
    return "unsolved"


def build_rows(picked, pools):
    bench_order = {"RouterBench": 0, "LLMRouterBench": 1}
    ds_order = {d: i for i, d in enumerate(DATASET_ORDER)}
    diff_order = {d: i for i, d in enumerate(DIFF_ORDER)}
    items = []
    for pkey, rec in picked:
        pool = pools[pkey]
        cols = deployment_cols_for(pool)
        items.append((bench_order[pool["benchmark"]], ds_order[pool["dataset"]], diff_order[rec["difficulty"]],
                      rec["orig_index"], pool, rec, cols))
    items.sort(key=lambda x: x[:4])
    rows = []
    seq = collections.Counter()
    for _, _, _, _, pool, rec, cols in items:
        prefix = "rb" if pool["benchmark"] == "RouterBench" else "ll"
        seq[prefix] += 1
        row_id = f"v2-{prefix}-{seq[prefix]:04d}"
        meta = {
            "dataset": pool["dataset"],
            "source_index": rec["orig_index"],
            "orig_models": len(pool["models"]),
            "prompt_chars": len(rec["prompt"]),
            "sampled_seed": SEED,
            "pool_pass_rate": round(rec["pass_rate"], 4),
        }
        if rec.get("orig_eval_name"):
            meta["orig_eval_name"] = rec["orig_eval_name"]
        rows.append({
            "id": row_id,
            "schema_version": SCHEMA_VERSION,
            "source": {
                "benchmark": pool["benchmark"],
                "split": pool["split"],
                "orig_id": rec["orig_id"],
                "orig_type": rec["orig_type"],
                "dataset": pool["dataset"],
            },
            "taxonomy": {
                "type": pool["type"],
                "domain": None,
                "category": pool["dataset"],
                "difficulty": rec["difficulty"],
                "difficulty_method": "matrix_pass_tercile",
                "difficulty_scope": pool["key"],
                "difficulty_pass_rate": round(rec["pass_rate"], 4),
                "min_tier_needed": min_tier_needed(rec["scores"], cols),
                "lang": "en",
            },
            "tracks": ["offline", "mock"],
            "prompt": {
                "messages": [{"role": "user", "content": rec["prompt"]}],
                "answer_format": rec["fmt"],
            },
            "answer": rec["answer"],
            "grader": rec["grader"],
            "ref_matrix": {
                "models": list(pool["models"]),
                "scores": rec["scores"],
                "costs": rec["costs"],
                "deployment_cols": cols,
            },
            "meta": meta,
        })
    return rows


def expected_grid():
    grid = {}
    for typ, form, targets, _ in PLAN:
        for j, diff in enumerate(DIFF_ORDER):
            grid[(typ, form, diff)] = targets[j]
    return grid


def validate(rows, pools, v1_shas, v1_path):
    checks = []

    def chk(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})

    grid = expected_grid()
    got = collections.Counter((r["taxonomy"]["type"], "gt" if r["answer"]["type"] not in (None, "none") else "open",
                               r["taxonomy"]["difficulty"]) for r in rows)
    chk("total==300", len(rows) == 300, len(rows))
    missing = {f"{k[0]}/{k[1]}/{k[2]}": (grid[k], got.get(k, 0)) for k in grid if got.get(k, 0) != grid[k]}
    extra = {f"{k[0]}/{k[1]}/{k[2]}": v for k, v in got.items() if k not in grid}
    chk("quota grid (type,form,difficulty) exact", not missing and not extra, {"missing": missing, "extra": extra})

    by_diff = collections.Counter(r["taxonomy"]["difficulty"] for r in rows)
    chk("difficulty 100/100/100", all(by_diff.get(d, 0) == 100 for d in DIFF_ORDER), dict(by_diff))
    by_form = collections.Counter("gt" if r["answer"]["type"] not in (None, "none") else "open" for r in rows)
    chk("gt=220 open=80", by_form.get("gt", 0) == 220 and by_form.get("open", 0) == 80, dict(by_form))
    bench = collections.Counter(r["source"]["benchmark"] for r in rows)
    ds_cnt = collections.Counter(r["source"]["dataset"] for r in rows)
    chk("RouterBench=125 LLMRouterBench=175", bench.get("RouterBench", 0) == 125 and bench.get("LLMRouterBench", 0) == 175, dict(bench))
    want_ds = {"gsm8k": 25, "mmlu": 40, "hellaswag": 40, "mtbench": 20,
               "math500": 20, "bbh": 40, "gpqa": 15, "emorynlp": 40,
               "arenahard": 20, "arenahard_math": 5, "arenahard_creative_writing": 5, "tau2": 30}
    chk("per-source counts", dict(ds_cnt) == want_ds, dict(ds_cnt))

    # GT / open 与 grader 一致性
    bad_gt = [r["id"] for r in rows
              if (r["answer"]["type"] not in (None, "none")) != (r["grader"]["type"] != "none")]
    chk("answer/grader consistency", not bad_gt, bad_gt[:5])

    # 矩阵与部署列
    bad_mx = []
    for r in rows:
        rm = r["ref_matrix"]
        if not rm.get("scores") or len(rm["scores"]) != len(rm["models"]) or len(rm.get("costs") or []) != len(rm["models"]):
            bad_mx.append((r["id"], "shape"))
            continue
        if not all(isinstance(x, (int, float)) and 0.0 <= float(x) <= 1.0 for x in rm["scores"]):
            bad_mx.append((r["id"], "score-range"))
            continue
        if not all(c is not None and float(c) >= 0.0 for c in rm["costs"]):
            bad_mx.append((r["id"], "cost"))
            continue
        dc = rm.get("deployment_cols") or {}
        if set(dc) != set(DEPLOYMENT_IDS):
            bad_mx.append((r["id"], "deployment_cols"))
            continue
        key = r["taxonomy"]["difficulty_scope"]
        if key not in pools:
            bad_mx.append((r["id"], "scope"))
            continue
        pool = pools[key]
        for k, dep in enumerate(DEPLOYMENT_IDS):
            i = dc[dep]
            if not (0 <= i < len(rm["models"])) or rm["models"][i] != pool["triad"][k]:
                bad_mx.append((r["id"], f"triad-{dep}"))
        # min_tier_needed 与 triad 分数一致
        if r["taxonomy"]["min_tier_needed"] != min_tier_needed(rm["scores"], dc):
            bad_mx.append((r["id"], "min_tier"))
    chk("ref_matrix shape/cost/deployment_cols/min_tier", not bad_mx, bad_mx[:5])

    # 去重与 v1 重叠
    shas = [sha256_text(r["prompt"]["messages"][0]["content"].strip()) for r in rows]
    chk("prompt unique (global)", len(set(shas)) == len(shas), f"{len(set(shas))}/{len(shas)}")
    overlap_v1 = [r["id"] for r, h in zip(rows, shas) if h in v1_shas]
    chk("no overlap with v1", not overlap_v1, {"v1": str(v1_path), "overlap": overlap_v1[:5]})

    # 字段完整性
    bad_tax = [r["id"] for r in rows if r["taxonomy"]["type"] not in
               {"math", "logic", "knowledge", "language", "instruction", "tool", "affective"}
               or r["taxonomy"]["difficulty"] not in DIFF_ORDER
               or r["taxonomy"]["difficulty_method"] != "matrix_pass_tercile"
               or r["taxonomy"]["min_tier_needed"] not in {"luna_ok", "need_sol", "need_aster", "unsolved"}
               or not r["prompt"]["messages"][0]["content"].strip()]
    chk("taxonomy/prompt fields complete", not bad_tax, bad_tax[:5])
    chk("all rows have matrix", all((r.get("ref_matrix") or {}).get("scores") for r in rows), len(rows))

    passed = all(c["ok"] for c in checks)
    return {"passed": passed, "checks": checks}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default=str(BENCH_DATA))
    ap.add_argument("--out", default=str(default_unified_out().parent / "unified_v2"))
    ap.add_argument("--v1-testset", default=str(default_unified_out() / "routing_eval.jsonl"))
    args = ap.parse_args()

    data_root = Path(args.data_root)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    v1_path = Path(args.v1_testset)
    v1_shas = set()
    if v1_path.exists():
        for r in load_jsonl(v1_path):
            txt = "\n".join(m.get("content", "") for m in r["prompt"]["messages"]).strip()
            v1_shas.add(sha256_text(txt))
    print(f"[v2] data_root={data_root} out={out_dir} v1_testset={v1_path} (v1_prompts={len(v1_shas)})")

    pools, stats1 = load_routerbench(data_root)
    pools2, stats2 = load_llm(data_root)
    pools.update(pools2)
    stats = stats1 + stats2

    stats += assign_difficulty_and_eligibility(pools, v1_shas)
    picked, pick_stats = sample_rows(pools)
    rows = build_rows(picked, pools)
    ac = validate(rows, pools, v1_shas, v1_path)

    body = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
    jsonl_path = out_dir / "routing_eval.jsonl"
    jsonl_path.write_bytes(body.encode("utf-8"))

    by_type = collections.Counter(r["taxonomy"]["type"] for r in rows)
    by_diff = collections.Counter(r["taxonomy"]["difficulty"] for r in rows)
    by_form = collections.Counter("gt" if r["answer"]["type"] not in (None, "none") else "open" for r in rows)
    by_bench = collections.Counter(r["source"]["benchmark"] for r in rows)
    by_ds = collections.Counter(r["source"]["dataset"] for r in rows)
    by_min_tier = collections.Counter(r["taxonomy"]["min_tier_needed"] for r in rows)
    grid = collections.Counter((r["taxonomy"]["type"], "gt" if r["answer"]["type"] not in (None, "none") else "open",
                                r["taxonomy"]["difficulty"]) for r in rows)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "name": "routing_eval_v2",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "seed": SEED,
        "total": len(rows),
        "matrix_rows": sum(1 for r in rows if (r.get("ref_matrix") or {}).get("scores")),
        "matrix_rows_with_cost": sum(1 for r in rows if (r.get("ref_matrix") or {}).get("costs")),
        "gt_rows": by_form.get("gt", 0),
        "open_rows": by_form.get("open", 0),
        "by_benchmark": dict(sorted(by_bench.items())),
        "by_source_dataset": dict(sorted(by_ds.items())),
        "by_type": dict(sorted(by_type.items())),
        "by_form": dict(sorted(by_form.items())),
        "by_difficulty": {d: by_diff.get(d, 0) for d in DIFF_ORDER},
        "by_min_tier_needed": dict(sorted(by_min_tier.items())),
        "quota_grid": {f"{t}/{f}/{d}": v for (t, f, d), v in sorted(grid.items())},
        "difficulty_method": "matrix_pass_tercile（每个源数据集内按模型池平均通过率升序三等分；easy=高通过率段）",
        "deployment_triads": {
            k: {"deployment_luna": DEPLOYMENT_IDS[0], "luna_model": v[0],
                "deployment_sol": DEPLOYMENT_IDS[1], "sol_model": v[1],
                "deployment_aster": DEPLOYMENT_IDS[2], "aster_model": v[2]}
            for k, v in TRIADS.items()
        },
        "v1_testset": {"path": str(v1_path), "exists": v1_path.exists(), "prompts": len(v1_shas)},
        "acceptance": ac,
        "file": jsonl_path.name,
        "bytes": len(body.encode("utf-8")),
        "sha256": sha256_text(body),
        "build_stats": dict(sorted(stats.items())) | {"picks": dict(sorted(pick_stats.items()))},
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 打印验收报告 ----
    print(f"\n[built] rows={len(rows)} -> {jsonl_path}")
    print(f"by_benchmark={dict(by_bench)}")
    print(f"by_form={dict(by_form)} by_difficulty={dict(by_diff)}")
    print(f"by_type={dict(sorted(by_type.items()))}")
    print(f"by_source_dataset={dict(sorted(by_ds.items()))}")
    print(f"by_min_tier_needed={dict(sorted(by_min_tier.items()))}")
    print("\n配额网格（type × form × difficulty）：")
    for typ in ("math", "logic", "knowledge", "language", "instruction", "tool", "affective"):
        for form in ("gt", "open"):
            cells = [grid.get((typ, form, d), 0) for d in DIFF_ORDER]
            if sum(cells):
                print(f"  {typ:11s} {form:4s} easy={cells[0]:2d} medium={cells[1]:2d} hard={cells[2]:2d} 合计={sum(cells)}")
    print("\n验收结果：", "PASS" if ac["passed"] else "FAIL")
    for c in ac["checks"]:
        print(f"  [{'OK' if c['ok'] else 'FAIL'}] {c['name']} {c['detail'] if not c['ok'] else ''}")
    if not ac["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
