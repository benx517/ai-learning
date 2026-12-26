"""P1：把 4 个路由基准的既有抽样合并成单一统一测试集（routing_eval.jsonl）+ manifest.json。

输入（默认）：
  - samples/：12-25 已抽好的 4 份 jsonl（routerbench_100 / routereval_100 / llmrouterbench_100 / routerarena_50）
  - raw/ 与 extracted/：原始基准文件，用于回查完整题面与答案（GT）

规则（与《统一路由测试集与评测方案》一致）：
  - 去 code：剔除 RouterBench mbpp、LLMRouterBench code(humaneval) → 324 条
  - 有矩阵 274 条（RB 89 + RE 100 + LLM 85）tracks=["offline","mock"]；Arena 50 条 tracks=["mock"]
  - 统一 taxonomy 8 类：math/logic/knowledge/language/instruction/tool/affective/other
  - GT 补齐：RB gsm8k/mmlu/hellaswag（albertge 附带 parquet 的 answer 列，prompt 全等匹配）；
             LLM math500/bbh/gpqa/emorynlp 的 record.ground_truth；RouterArena 的 answer_letter
  - ref_matrix 内嵌（models/scores/costs），rets 的 costs 为 null

用法：
  python build_unified_testset.py
  python build_unified_testset.py --samples <dir> --data-root <dir> --out <dir>

默认路径全部相对脚本目录（可用环境变量覆盖，见 paths.py）：
  --data-root  原始基准根（含 raw/、extracted/）= $ROUTING_BENCH_DATA 或 <脚本目录>/data
  --samples    12-25 抽样 jsonl 目录            = $ROUTING_BENCH_SAMPLES 或 <data-root>/samples
  --out        输出目录（routing_eval.jsonl + manifest.json）= $UNIFIED_OUT 或 <脚本目录>/unified

依赖：pandas、numpy、pyarrow（只有构建时需要）。
"""
import argparse
import collections
import hashlib
import json
import pickle
import random
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import BENCH_DATA, default_samples, default_unified_out  # noqa: E402

DEFAULT_DATA = BENCH_DATA
DEFAULT_OUT = default_unified_out()
DEFAULT_SAMPLES = default_samples(DEFAULT_DATA)

SCHEMA_VERSION = "1.0"
SEED = 42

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

LLM_DATASETS = {
    "math": "math500",
    "logic": "bbh",
    "knowledge": "gpqa",
    "affective": "emorynlp",
    "instruction": "arenahard",
    "tool": "tau2",
}

# 原始 type（去 code 后）→ 统一 type
RB_TYPE_MAP = {
    "gsm8k": "math",
    "mmlu": "knowledge",
    "arc": "knowledge",
    "hellaswag": "language",
    "winogrande": "language",
    "chinese": "language",
    "mtbench": "instruction",
    "rag": "instruction",
}
RE_TYPE_MAP = {
    "gsm8k": "math",
    "math": "math",
    "bbh": "logic",
    "musr": "logic",
    "arc": "knowledge",
    "gpqa": "knowledge",
    "mmlu": "knowledge",
    "mmlu_pro": "knowledge",
    "hellaswag": "language",
    "truthfulqa": "language",
    "winogrande": "language",
    "ifeval": "instruction",
}
ARENA_DOMAIN_TYPE = {
    0: "knowledge", 1: "knowledge", 3: "knowledge", 5: "knowledge", 6: "knowledge", 9: "knowledge",
    4: "language", 7: "language", 8: "language",
}
EXCLUDE_TYPES = {"mbpp", "code", "humaneval"}

GRADER_BY_TYPE = {
    # (benchmark, orig_type) -> (answer_format, grader)
    ("RouterBench", "gsm8k"): ("numeric", "numeric"),
    ("RouterBench", "mmlu"): ("mcq_letter", "mcq_letter"),
    ("RouterBench", "hellaswag"): ("mcq_letter", "mcq_letter"),
    ("LLMRouterBench", "math"): ("math_expr", "math_expr"),
    ("LLMRouterBench", "logic"): ("exact", "exact"),
    ("LLMRouterBench", "knowledge"): ("mcq_letter", "mcq_letter"),
    ("LLMRouterBench", "affective"): ("mcq_letter", "mcq_letter"),
    ("RouterArena", "*"): ("mcq_letter", "mcq_letter"),
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_jsonl(path: Path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def read_parquet_answers(data_root: Path):
    """albertge 附带子集（mmlu/gsm8k/hellaswag）的 prompt -> answer。"""
    import pandas as pd

    maps = {}
    for name in ("gsm8k", "mmlu", "hellaswag"):
        p = data_root / f"raw/routerbench/{name}.parquet"
        df = pd.read_parquet(p)
        m = {}
        for prompt, ans in zip(df["prompt"].astype(str), df["answer"]):
            m.setdefault(prompt.strip(), ans)
        maps[name] = m
    return maps


def loads_pkl(path: Path):
    with open(path, "rb") as f:
        return pickle.load(f)


def build_rows(data_root: Path, samples_dir: Path):
    rb_samples = load_jsonl(samples_dir / "routerbench_100.jsonl")
    re_samples = load_jsonl(samples_dir / "routereval_100.jsonl")
    llm_samples = load_jsonl(samples_dir / "llmrouterbench_100.jsonl")
    arena_samples = load_jsonl(samples_dir / "routerarena_50.jsonl")

    stats = collections.Counter()
    rows = []

    # ---------- RouterBench ----------
    rb_df = loads_pkl(data_root / "raw/routerbench/routerbench_0shot.pkl")
    rb_prompts = rb_df["prompt"].astype(str).tolist()
    rb_evals = rb_df["eval_name"].astype(str).tolist()
    rb_answers = read_parquet_answers(data_root)

    # 重放 12-25 抽样（seed=42）拿精确行号，避免同模板长 prompt 前缀误匹配
    def _rb_type(eval_name):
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

    valid_types = {"hellaswag", "gsm8k", "mmlu", "arc", "winogrande", "mbpp", "mtbench", "rag", "chinese"}
    df_sel = rb_df[rb_df["eval_name"] != "test-match"].copy()
    df_sel["_utype"] = df_sel["eval_name"].map(_rb_type)
    df_sel = df_sel[df_sel["_utype"].isin(valid_types)]
    keys_sorted = sorted(valid_types)
    # 抽样基数是 100（含 mbpp），重建旧样本时按原参数 100 重放
    base, rem = divmod(100, len(keys_sorted))
    alloc = {k: base + (1 if i < rem else 0) for i, k in enumerate(keys_sorted)}
    rng = random.Random(SEED)
    picked = []
    for typ, k in alloc.items():
        idx_list = list(df_sel[df_sel["_utype"] == typ].index)
        picked.extend((i, typ) for i in rng.sample(idx_list, min(k, len(idx_list))))
    if len(picked) != len(rb_samples):
        raise RuntimeError(f"RouterBench replay length mismatch: {len(picked)} vs {len(rb_samples)}")

    rb_i = 0
    for n, s in enumerate(rb_samples):
        idx, typ = picked[n]
        if s["id"] != f"routerbench-{n:04d}" or s["type"] != typ or s["orig_eval_name"] != rb_evals[idx]:
            raise RuntimeError(f"RouterBench replay mismatch at {n}: {s['id']} {s['type']}/{typ} {s['orig_eval_name']}/{rb_evals[idx]}")
        got_scores = [0.0 if rb_df.iloc[idx][m] != rb_df.iloc[idx][m] else float(rb_df.iloc[idx][m]) for m in s["models"]]
        if any(abs(a - b) > 1e-9 for a, b in zip(got_scores, s["scores"])):
            raise RuntimeError(f"RouterBench score mismatch at {s['id']}")
        stats["rb_replay_verified"] += 1
        orig_type = s["type"]
        if orig_type in EXCLUDE_TYPES:
            stats["excluded_mbpp"] += 1
            continue
        full_prompt = rb_prompts[idx]
        rb_i += 1
        utype = RB_TYPE_MAP[orig_type]
        answer, grader, fmt = build_rb_answer(orig_type, full_prompt, rb_answers, s)
        rows.append(make_row(
            seq=rb_i, prefix="rb", benchmark="RouterBench", split="0shot",
            orig_id=s["id"], orig_type=orig_type, tax_type=utype,
            domain=None, difficulty=None, lang=("zh" if orig_type == "chinese" else "en"),
            prompt=full_prompt, answer=answer, grader=grader, fmt=fmt,
            matrix={"models": s["models"], "scores": s["scores"], "costs": s["costs"]},
            tracks=["offline", "mock"],
            meta={"orig_models": len(s["models"]), "orig_eval_name": s.get("orig_eval_name"),
                  "dataset": None, "source_index": None},
        ))

    # ---------- RouterEval ----------
    re_root = data_root / "extracted/routereval/router_dataset"
    re_cache = {}
    re_i = 0
    for s in re_samples:
        orig_type = s["type"]
        if orig_type in EXCLUDE_TYPES:
            continue
        if orig_type not in re_cache:
            obj = loads_pkl(re_root / ROUTEREVAL_FILES[orig_type])
            test = obj["hard"][10]["all_strong"]["data"]["test_score"]
            tp = obj.get("prompt", {}).get("test_prompt")
            idxs = obj.get("split_index", {}).get("test_indices")
            re_cache[orig_type] = (obj, test.shape[0], tp, idxs)
        obj, n_test, tp, idxs = re_cache[orig_type]
        pos = None
        if idxs is not None:
            for k, v in enumerate(list(idxs)):
                if int(v) == int(s["source_index"]):
                    pos = k
                    break
        if pos is None or tp is None or pos >= len(tp):
            raise RuntimeError(f"RouterEval prompt not found for {s['id']} type={orig_type}")
        full_prompt = str(tp[pos])
        # 抽样时保存的后缀必须一致，防止 index 反查错位
        expect = s.get("prompt_preview", "")
        if expect and not (full_prompt == expect or full_prompt.endswith(expect)):
            raise RuntimeError(f"RouterEval prompt mismatch at {s['id']} type={orig_type}")
        stats["re_prompt_verified"] += 1
        re_i += 1
        utype = RE_TYPE_MAP[orig_type]
        rows.append(make_row(
            seq=re_i, prefix="re", benchmark="RouterEval", split="test",
            orig_id=s["id"], orig_type=orig_type, tax_type=utype,
            domain=None, difficulty=None, lang="en",
            prompt=full_prompt,
            answer={"type": "none"}, grader={"type": "none", "spec": {}}, fmt="none",
            matrix={"models": s["models"], "scores": s["scores"], "costs": None},
            tracks=["offline", "mock"],
            meta={"orig_models": len(s["models"]), "source_file": s.get("source_file"),
                  "source_index": s.get("source_index"), "pool_setting": s.get("pool_setting"),
                  "dataset": None},
        ))

    # ---------- LLMRouterBench ----------
    llm_root = data_root / "extracted/llmrouterbench/bench-release"
    llm_cache = {}
    llm_i = 0
    for s in llm_samples:
        orig_type = s["type"]
        if orig_type in EXCLUDE_TYPES:
            stats["excluded_humaneval"] += 1
            continue
        ds = LLM_DATASETS[orig_type]
        if ds not in llm_cache:
            files = sorted((llm_root / ds).rglob("*.json"))
            d = json.loads(files[0].read_text(encoding="utf-8"))
            llm_cache[ds] = {int(r["index"]): r for r in d.get("records", [])}
        rec = llm_cache[ds].get(int(s["source_index"]))
        if rec is None:
            raise RuntimeError(f"LLM record not found for {s['id']} ds={ds} idx={s['source_index']}")
        full_prompt = str(rec.get("prompt") or rec.get("origin_query") or "")
        # origin_query 是原题面；抽样保存的是它前 500 字符
        prev = s.get("prompt_preview", "")
        if prev and not (prev in full_prompt or full_prompt.startswith(prev[:200])):
            stats["llm_prompt_warn"] += 1
        else:
            stats["llm_prompt_verified"] += 1
        gt = rec.get("ground_truth")
        llm_i += 1
        if orig_type == "math":
            answer = {"type": "math_expr", "value": str(gt) if gt is not None else None}
            grader = {"type": "math_expr", "spec": {"note": "LaTeX/数值表达式，需符号/数值归一化"}}
            fmt = "math_expr"
        elif orig_type == "logic":
            g = str(gt).strip() if gt is not None else None
            answer = {"type": "exact", "value": g, "accept": [g, g.lower()] if g else []}
            grader = {"type": "exact", "spec": {"case_sensitive": False}}
            fmt = "exact"
        elif orig_type in ("knowledge", "affective"):
            letter = str(gt).strip().upper() if gt is not None else None
            answer = {"type": "mcq_letter", "letter": letter, "accept": [letter] if letter else []}
            grader = {"type": "mcq_letter", "spec": {"case_sensitive": False, "accept": [letter] if letter else []}}
            fmt = "mcq_letter"
        else:
            answer = {"type": "none"}
            grader = {"type": "none", "spec": {}}
            fmt = "none"
        rows.append(make_row(
            seq=llm_i, prefix="ll", benchmark="LLMRouterBench", split="release",
            orig_id=s["id"], orig_type=orig_type, tax_type=orig_type,
            domain=None, difficulty=None, lang="en",
            prompt=full_prompt, answer=answer, grader=grader, fmt=fmt,
            matrix={"models": s["models"], "scores": s["scores"], "costs": s["costs"]},
            tracks=["offline", "mock"],
            meta={"orig_models": len(s["models"]), "dataset": s.get("dataset"),
                  "source_index": s.get("source_index")},
        ))

    # ---------- RouterArena ----------
    ar_i = 0
    for s in arena_samples:
        raw_type = str(s["type"])
        dom_id = int(raw_type.split()[0]) if raw_type and raw_type[0].isdigit() else None
        dom_name = raw_type.split(" ", 1)[1].strip() if " " in raw_type else raw_type
        utype = ARENA_DOMAIN_TYPE.get(dom_id)
        if utype is None:
            raise RuntimeError(f"RouterArena unknown domain {raw_type}")
        if s.get("dataset") == "LiveCodeBench":
            stats["excluded_livecodebench"] += 1
            continue
        ar_i += 1
        ans = {
            "type": "mcq_letter",
            "index": s["answer_index"],
            "letter": s["answer_letter"],
            "text": s["answer_text"],
            "n_options": s["n_options"],
            "accept": [s["answer_letter"]],
        }
        grader = {"type": "mcq_letter",
                  "spec": {"case_sensitive": False, "allowed_letters": "A-"
                          + chr(64 + int(s["n_options"])), "accept": [s["answer_letter"]]}}
        rows.append(make_row(
            seq=ar_i, prefix="ar", benchmark="RouterArena", split="full",
            orig_id=s["id"], orig_type=raw_type, tax_type=utype,
            domain={"id": dom_id, "name": dom_name}, difficulty=s.get("difficulty"), lang="en",
            prompt=s["prompt"], answer=ans, grader=grader, fmt="mcq_letter",
            matrix=None, tracks=["mock"],
            meta={"orig_models": 0, "dataset": s.get("dataset"), "category": s.get("category"),
                  "source_index": s.get("source_index")},
        ))
    return rows, stats


def build_rb_answer(orig_type, full_prompt, rb_answers, sample):
    if orig_type == "gsm8k":
        v = rb_answers["gsm8k"].get(full_prompt.strip())
        if v is None:
            return {"type": "none"}, {"type": "none", "spec": {}}, "none"
        try:
            num = float(v)
            num = int(num) if num.is_integer() else num
        except Exception:
            num = str(v)
        return ({"type": "numeric", "value": num, "accept": [str(num)]},
                {"type": "numeric", "spec": {"tolerance": 1e-6}}, "numeric")
    if orig_type in ("mmlu", "hellaswag"):
        v = rb_answers[orig_type].get(full_prompt.strip())
        if v is None:
            return {"type": "none"}, {"type": "none", "spec": {}}, "none"
        letter = str(v).strip().upper()[:1]
        return ({"type": "mcq_letter", "letter": letter, "accept": [letter]},
                {"type": "mcq_letter", "spec": {"case_sensitive": False, "accept": [letter]}},
                "mcq_letter")
    return {"type": "none"}, {"type": "none", "spec": {}}, "none"


def make_row(seq, prefix, benchmark, split, orig_id, orig_type, tax_type, domain, difficulty,
             lang, prompt, answer, grader, fmt, matrix, tracks, meta):
    return {
        "id": f"uni-{prefix}-{seq:04d}",
        "schema_version": SCHEMA_VERSION,
        "source": {
            "benchmark": benchmark,
            "split": split,
            "orig_id": orig_id,
            "orig_type": orig_type,
        },
        "taxonomy": {
            "type": tax_type,
            "domain": domain,
            "difficulty": difficulty,
            "lang": lang,
        },
        "tracks": tracks,
        "prompt": {
            "messages": [{"role": "user", "content": prompt}],
            "answer_format": fmt,
        },
        "answer": answer,
        "grader": grader,
        "ref_matrix": matrix,
        "meta": dict(meta, prompt_chars=len(prompt), sampled_seed=SEED),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default=str(DEFAULT_DATA))
    ap.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    data_root = Path(args.data_root)
    samples_dir = Path(args.samples)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    rows, stats = build_rows(data_root, samples_dir)
    # 稳定按 id 排序
    rows.sort(key=lambda r: r["id"])

    jsonl_path = out_dir / "routing_eval.jsonl"
    body = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
    jsonl_path.write_bytes(body.encode("utf-8"))

    by_bench = collections.Counter(r["source"]["benchmark"] for r in rows)
    by_type = collections.Counter(r["taxonomy"]["type"] for r in rows)
    by_grader = collections.Counter(r["grader"]["type"] for r in rows)
    matrix_n = sum(1 for r in rows if r.get("ref_matrix"))
    gt_n = sum(1 for r in rows if r["answer"].get("type") not in (None, "none"))
    tracks_cnt = collections.Counter(tuple(r["tracks"]) for r in rows)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "name": "routing_eval",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "seed": SEED,
        "total": len(rows),
        "by_benchmark": dict(sorted(by_bench.items())),
        "by_type": dict(sorted(by_type.items())),
        "by_grader": dict(sorted(by_grader.items())),
        "tracks": {"+".join(k): v for k, v in tracks_cnt.items()},
        "matrix_rows": matrix_n,
        "matrix_rows_with_cost": sum(1 for r in rows if r.get("ref_matrix") and r["ref_matrix"].get("costs")),
        "gt_rows": gt_n,
        "no_gt_rows": len(rows) - gt_n,
        "file": jsonl_path.name,
        "bytes": len(body.encode("utf-8")),
        "sha256": sha256_bytes(body.encode("utf-8")),
        "build_stats": dict(stats),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[unified] rows={len(rows)} matrix={matrix_n} gt={gt_n} bytes={manifest['bytes']} -> {jsonl_path}")
    print(" by_benchmark:", dict(sorted(by_bench.items())))
    print(" by_type:", dict(sorted(by_type.items())))
    print(" by_grader:", dict(sorted(by_grader.items())))
    print(" tracks:", manifest["tracks"])
    print(" build_stats:", dict(stats))


if __name__ == "__main__":
    main()
