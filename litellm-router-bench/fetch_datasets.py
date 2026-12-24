"""从 ModelScope 收集路由验证样本集，SHA-256 校验后规范化为 pool.jsonl。

用法:
    python fetch_datasets.py                 # 下载 + 转换，每数据集默认 100 条
    python fetch_datasets.py --limit 50      # 每数据集 50 条
    python fetch_datasets.py --download-only # 仅下载并校验原始文件
"""
import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(os.environ.get("LITELLM_BENCH_DATA", str(Path(__file__).resolve().parent / "datasets")))
RAW = ROOT / "raw"
POOL = ROOT / "pool.jsonl"
MANIFEST = ROOT / "datasets_manifest.json"
ARIA2 = r"D:\tools\aria2\aria2c.exe"
MS_API = "https://www.modelscope.cn/api/v1/datasets"
MS_DL = "https://www.modelscope.cn/datasets"

# (name, category, lang, modelscope_id, remote_path, format)
DATASETS = [
    ("gsm8k", "math", "en", "AI-ModelScope/gsm8k", "main/test-00000-of-00001.parquet", "parquet"),
    ("mmlu_pro", "knowledge", "en", "modelscope/MMLU-Pro", "data/validation-00000-of-00001.parquet", "parquet"),
    ("cmmlu", "knowledge_zh", "zh", "modelscope/cmmlu", "cmmlu_v1_0_1.zip", "zip"),
    ("ceval", "exam_zh", "zh", "opencompass/ceval-exam", "ceval-exam.zip", "zip"),
    ("ifeval", "instruction", "en", "opencompass/ifeval", "ifeval_input_data.jsonl", "jsonl"),
    ("humaneval", "coding", "en", "opencompass/humaneval", "openai_humaneval/test-00000-of-00001.parquet", "parquet"),
]


def api_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "litellm-bench/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, dst, expect_sha=None):
    if dst.exists() and (not expect_sha or sha256_file(dst) == expect_sha):
        return "cached"
    dst.parent.mkdir(parents=True, exist_ok=True)
    if os.path.exists(ARIA2):
        cmd = [ARIA2, "-c", "-x", "16", "-s", "16", "-k", "1M",
               "--min-split-size=1M", "--retry-wait=3", "--max-tries=5",
               "--file-allocation=none", "-q", "-d", str(dst.parent),
               "-o", dst.name, url]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"aria2 failed ({p.returncode}): {p.stderr[-400:]}")
    else:
        req = urllib.request.Request(url, headers={"User-Agent": "litellm-bench/1.0"})
        with urllib.request.urlopen(req, timeout=120) as r, open(dst, "wb") as f:
            shutil.copyfileobj(r, f)
    got = sha256_file(dst)
    if expect_sha and got.lower() != expect_sha.lower():
        raise RuntimeError(f"SHA-256 mismatch for {dst.name}: {got} != {expect_sha}")
    return got


def norm_text(s):
    return " ".join(str(s or "").split())


def load_records(path, fmt):
    if fmt == "parquet":
        import pyarrow.parquet as pq
        return pq.read_table(path).to_pylist()
    if fmt == "jsonl":
        out = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out
    if fmt == "zip":
        out = []
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if not name.lower().endswith(".csv"):
                    continue
                with z.open(name) as f:
                    text = f.read().decode("utf-8-sig", errors="replace")
                    for row in csv.DictReader(io.StringIO(text)):
                        row["_csv_file"] = name
                        out.append(row)
        return out
    raise ValueError(fmt)


def extract(row, name):
    """从原始行抽取 (prompt, reference)。"""
    if name == "gsm8k":
        return norm_text(row.get("question")), norm_text(row.get("answer"))
    if name == "mmlu_pro":
        q = norm_text(row.get("question"))
        opts = row.get("options")
        if isinstance(opts, (list, tuple)):
            opts = "\n".join(f"{chr(65+i)}. {norm_text(o)}" for i, o in enumerate(opts))
        elif isinstance(opts, str):
            try:
                ol = json.loads(opts.replace("'", '"'))
                opts = "\n".join(f"{chr(65+i)}. {norm_text(o)}" for i, o in enumerate(ol))
            except Exception:
                opts = norm_text(opts)
        cat = norm_text(row.get("category"))
        prompt = f"[{cat}] {q}\n{opts}\nAnswer with the option letter." if cat else f"{q}\n{opts}"
        return prompt, norm_text(row.get("answer"))
    if name == "cmmlu":
        q = norm_text(row.get("Question") or row.get("question"))
        parts = [norm_text(row.get(k)) for k in ("A", "B", "C", "D")]
        prompt = f"{q}\n" + "\n".join(f"{chr(65+i)}. {v}" for i, v in enumerate(parts))
        return prompt, norm_text(row.get("Answer") or row.get("answer"))
    if name == "ceval":
        q = norm_text(row.get("question"))
        parts = [norm_text(row.get(k)) for k in ("A", "B", "C", "D")]
        prompt = f"{q}\n" + "\n".join(f"{chr(65+i)}. {v}" for i, v in enumerate(parts))
        return prompt, norm_text(row.get("answer"))
    if name == "ifeval":
        msgs = row.get("prompt") or []
        if isinstance(msgs, list):
            prompt = "\n".join(norm_text(m.get("content")) for m in msgs if isinstance(m, dict))
        else:
            prompt = norm_text(msgs)
        return prompt, norm_text(row.get("instruction_id_list"))
    if name == "humaneval":
        return norm_text(row.get("prompt")), norm_text(row.get("canonical_solution"))
    raise ValueError(name)


def find_entry(ds_id, remote):
    """逐级展开 ModelScope 目录树，定位目标文件元信息。"""
    prefix = ""
    hit = None
    for i in range(len(remote.split("/"))):
        name = "/".join(remote.split("/")[:i + 1])
        tree = api_json(f"{MS_API}/{ds_id}/repo/tree?Revision=master&Root={prefix}")
        if tree.get("Code") != 200:
            raise RuntimeError(f"tree failed for {ds_id} root={prefix}: {tree.get('Message')}")
        hit = next((f for f in tree["Data"]["Files"] if f["Path"] == name), None)
        if not hit:
            return None
        prefix = name
    return hit


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100, help="每个数据集保留条数")
    ap.add_argument("--download-only", action="store_true")
    args = ap.parse_args()

    RAW.mkdir(parents=True, exist_ok=True)
    manifest = {"source": "ModelScope", "datasets": [], "pool": str(POOL)}
    pool = []

    for name, category, lang, ds_id, remote, fmt in DATASETS:
        entry = find_entry(ds_id, remote)
        if not entry:
            raise RuntimeError(f"file {remote} not found in {ds_id}")
        url = f"{MS_DL}/{ds_id}/resolve/master/{remote}"
        dst = RAW / name / Path(remote).name
        digest = download(url, dst, entry.get("Sha256"))
        info = {"name": name, "category": category, "lang": lang,
                "modelscope_id": ds_id, "file": remote, "bytes": dst.stat().st_size,
                "sha256": digest, "url": url}
        print(f"[OK] {name:10s} {dst.stat().st_size:>9,} B  sha256={digest[:16]}", flush=True)

        if args.download_only:
            manifest["datasets"].append(info)
            continue

        rows = load_records(dst, fmt)
        kept = []
        for r in rows:
            prompt, ref = extract(r, name)
            if len(prompt) < 12:
                continue
            kept.append({"id": f"{name}-{len(kept):04d}", "dataset": name,
                         "category": category, "lang": lang, "prompt": prompt,
                         "reference": ref, "char_len": len(prompt),
                         "est_tokens": max(1, len(prompt) // 3 if lang == "zh" else len(prompt) // 4)})
            if len(kept) >= args.limit:
                break
        info["source_rows"] = len(rows)
        info["kept_rows"] = len(kept)
        manifest["datasets"].append(info)
        pool.extend(kept)
        print(f"     -> {len(kept)} samples (from {len(rows)} rows)", flush=True)

    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.download_only:
        with open(POOL, "w", encoding="utf-8") as f:
            for item in pool:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
        print(f"[DONE] pool={POOL} rows={len(pool)} manifest={MANIFEST}")


if __name__ == "__main__":
    main()
