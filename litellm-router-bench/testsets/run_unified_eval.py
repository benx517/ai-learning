"""统一路由评测运行器：offline 离线矩阵回放 + mock 网关实跑（本机 pip litellm 进程）。

用法（脚本不写死绝对路径，整个目录复制到任意位置即可运行）：
  python run_unified_eval.py --mode offline
  python run_unified_eval.py --mode mock
  python run_unified_eval.py --mode mock --configs single,shuffle --limit 30 --concurrency 4
  python run_unified_eval.py --mode all
  python run_unified_eval.py --mode mock --gateway-backend process --configs single --reuse-gateway
    （先用 `python gateway_ctl.py start --config-id single` 单独起网关，可反复跑，不切配置/不重启/不停网关）

路径/地址解析（CLI > 环境变量 > 目录相对位置，详见 paths.py）：
  --testset    统一测试集，默认 <脚本目录>/unified/routing_eval.jsonl（或 $UNIFIED_TESTSET）
  --out-dir    报告/记录/日志输出目录，默认 <脚本目录>（或 $LITELLM_EVAL_HOME）
  --config     网关基础 config.yaml（仅用于定位 env；评测不会改动它）
  --env-file   网关 env 文件（含 LITELLM_MASTER_KEY），默认与 config 同目录或脚本目录
  configs/     每个评测配置渲染为一个固定 yaml（configs/<配置 id>.yaml），直接以该文件启动网关
  --gateway    网关地址（默认 http://127.0.0.1:4000，或 $LITELLM_GATEWAY）
  --gateway-bin litellm 可执行文件（默认 <脚本目录>/.venv/.../litellm.exe 或 PATH，或 $LITELLM_GATEWAY_BIN）
  --mock-port  mock 上游端口（默认 4120，或 $LITELLM_MOCK_PORT）
  --mock-host  网关访问 mock 上游的地址（默认 127.0.0.1，或 $LITELLM_MOCK_HOST）

要点：
  - mock 模式不会修改 `config.yaml`：每个配置直接渲染到 `<EVAL_HOME>/configs/<配置 id>.yaml`，再用
    `--gateway-bin --config configs/<id>.yaml --port ...` 拉起/重启本机 litellm 进程（env 取自 `--env-file`，
    日志写 <out-dir>/gateway.log）。结束后（含异常）只需停止网关进程（`--keep-gateway` 可保留）。
    mock 上游由本脚本自动拉起（默认端口 4120），网关经 <mock-host>:<mock-port> 访问。
  - 所有质量指标均为模拟口径（mode=mock, simulated_quality=true）：
    300 条样本均有 ref_matrix，按落点部署对应列 `scores[列号] >= 0.5` 判定（列号取 ref_matrix.deployment_cols）。
  - 不调用任何真实 LLM 上游；不读取上游 API Key（只用 master key 调本地网关管理接口）。
"""
import argparse
import collections
import concurrent.futures
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from graders import grade  # noqa: E402
from deployments import DEPLOYMENTS, DEP_BY_ID, resolve_dep, ref_slot  # noqa: E402
from paths import (  # noqa: E402
    CONFIGS_DIR,
    EVAL_HOME,
    default_config,
    default_env_file,
    default_testset,
)

TESTSET = default_testset()
OUT_DIR = EVAL_HOME
REPORT_DIR = OUT_DIR / "reports"
MOCK_HITS = OUT_DIR / "mock_hits.jsonl"
CONFIG_PATH = default_config()
ENV_PATH = default_env_file(CONFIG_PATH)
LAUNCH_CONFIG = CONFIG_PATH
GATEWAY = os.environ.get("LITELLM_GATEWAY", "http://127.0.0.1:4000").rstrip("/")
MOCK_PORT = int(os.environ.get("LITELLM_MOCK_PORT", "4120"))
MOCK_HOST = os.environ.get("LITELLM_MOCK_HOST", "")
GATEWAY_BACKEND = "process"
GATEWAY_BIN = os.environ.get("LITELLM_GATEWAY_BIN", "")
DEPLOY_BASE = f"http://{MOCK_HOST or '127.0.0.1'}:{MOCK_PORT}/deploy"
GATEWAY_PROC = None
GATEWAY_LOG_FH = None
REAL_GROUPS = ["glm-free", "sf-free", "ms-free"]
EXCLUDE_TYPES = {"mbpp", "code", "humaneval"}

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ----------------------------------------------------------------------------- io/http
def http_json(url, method="GET", payload=None, key=None, timeout=30):
    headers = {"User-Agent": "unified-eval/1.0"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace") or "{}"
            try:
                body = json.loads(raw)
            except Exception:
                body = {"_raw": raw[:500]}
            return r.status, body, {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw or "{}")
        except Exception:
            body = {"_raw": raw[:500]}
        return e.code, body, {k.lower(): v for k, v in e.headers.items()}
    except Exception as e:
        return 0, {"error": str(e)}, {}


def read_env_file(path: Path):
    out = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def percentile(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * p / 100.0
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def _shield_signals():
    """清理阶段忽略二次 Ctrl+C / Ctrl+Break，保证网关能收尾。"""
    for name in ("SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, signal.SIG_IGN)
            except Exception:
                pass


def _ignore_interrupt_during_mock():
    """mock 评测期间忽略控制台中断信号。

    部分 Windows 终端/管控环境会在启动约 1 分钟时向控制台进程组自动投递 Ctrl+C/Ctrl+Break，
    Python 默认转成 KeyboardInterrupt 会打断等待中的网关启动；改捕获取而代之继续运行。
    确需中止请关闭窗口或 taskkill 整个进程树。
    """
    def _handler(signum, _frame):
        print(f"[signal] 忽略控制台中断信号 {signum}，评测继续（如确需中止请关闭窗口或结束本进程）", flush=True)

    for name in ("SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handler)
            except Exception:
                pass


def wait_gateway(key, expect_groups=None, timeout=180):
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        if GATEWAY_PROC is not None and GATEWAY_PROC.poll() is not None:
            return False, f"gateway process exited rc={GATEWAY_PROC.returncode}；见 {OUT_DIR / 'gateway.log'} 末尾"
        st, _, _ = http_json(GATEWAY + "/health/liveliness", timeout=3)
        if st == 200:
            if not expect_groups:
                return True, ""
            st2, body, _ = http_json(GATEWAY + "/v1/models", key=key, timeout=5)
            if st2 == 200:
                ids = {m.get("id") for m in (body.get("data") or []) if isinstance(m, dict)}
                if set(expect_groups) <= ids:
                    return True, ""
                last = f"models missing: {sorted(set(expect_groups) - ids)}"
            else:
                last = f"/v1/models status={st2}"
        else:
            last = f"health status={st}"
        time.sleep(1.0)
    return False, last


def read_gateway_meta():
    """读取 gateway_ctl.py 写入的独立网关状态（<EVAL_HOME>/.gateway/meta.json）；不存在返回 {}。"""
    try:
        return json.loads((EVAL_HOME / ".gateway" / "meta.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _default_gateway_bin():
    if GATEWAY_BIN:
        return Path(GATEWAY_BIN)
    suffix = ".exe" if os.name == "nt" else ""
    for cand in (HERE / ".venv" / "Scripts" / f"litellm{suffix}", HERE / ".venv" / "bin" / "litellm"):
        if cand.exists():
            return cand
    return Path("litellm")


def _gateway_port():
    from urllib.parse import urlparse
    u = urlparse(GATEWAY)
    if u.port:
        return u.port
    return 443 if u.scheme == "https" else 80


def stop_gateway_process():
    """停止 process 模式拉起的 litellm 网关进程（含子进程树）。"""
    global GATEWAY_PROC, GATEWAY_LOG_FH
    p, GATEWAY_PROC = GATEWAY_PROC, None
    if p is not None and p.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                               capture_output=True, timeout=20)
            else:
                p.terminate()
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
        try:
            p.wait(timeout=15)
        except Exception:
            pass
    if GATEWAY_LOG_FH is not None:
        try:
            GATEWAY_LOG_FH.close()
        except Exception:
            pass
        GATEWAY_LOG_FH = None


def start_gateway_process():
    """以本机进程方式启动 litellm 网关（pip 安装）。"""
    global GATEWAY_PROC, GATEWAY_LOG_FH
    exe = _default_gateway_bin()
    exe_s = str(exe)
    if os.sep in exe_s or (os.altsep and os.altsep in exe_s):
        if not exe.exists():
            return 1, f"gateway bin not found: {exe}（先运行 local_env.py setup 或用 --gateway-bin 指定）"
        cmd_bin = exe_s
    else:
        found = shutil.which(exe_s)
        if not found:
            return 1, f"litellm executable not found: {exe_s}（先运行 local_env.py setup 或用 --gateway-bin 指定）"
        cmd_bin = found
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    GATEWAY_LOG_FH = open(OUT_DIR / "gateway.log", "a", encoding="utf-8")
    GATEWAY_LOG_FH.write(
        f"\n===== {datetime.now().isoformat(timespec='seconds')} start config={LAUNCH_CONFIG} port={_gateway_port()} =====\n")
    GATEWAY_LOG_FH.flush()
    proc_env = dict(os.environ)
    proc_env.update(read_env_file(ENV_PATH))
    # 保证配置里的 UTF-8 中文注释在 GBK 默认 locale 的 Windows 上也能被 litellm 读取
    proc_env["PYTHONUTF8"] = "1"
    # 保证同目录的 prisma CLI 等可被网关调用（Windows 下 .venv/Scripts）
    proc_env["PATH"] = str(Path(cmd_bin).parent) + os.pathsep + proc_env.get("PATH", "")
    cmd = [cmd_bin, "--config", str(LAUNCH_CONFIG), "--host", "127.0.0.1", "--port", str(_gateway_port())]
    kw = {}
    if os.name == "nt":
        # 隐藏控制台 + 独立进程组：不弹窗，且控制台 Ctrl+C/Break 不会波及网关
        kw["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    try:
        # stdin 用 PIPE 并保持打开（litellm supervisor 以 stdin EOF 作为退出信号，不能给 DEVNULL）
        GATEWAY_PROC = subprocess.Popen(cmd, env=proc_env, cwd=str(LAUNCH_CONFIG.parent),
                                        stdin=subprocess.PIPE, stdout=GATEWAY_LOG_FH, stderr=subprocess.STDOUT, **kw)
    except Exception as e:
        return 1, f"failed to start gateway: {e}"
    return 0, f"pid={GATEWAY_PROC.pid}"


def restart_gateway():
    stop_gateway_process()
    return start_gateway_process()


# ----------------------------------------------------------------------------- configs
def _dep(group, dep, params="", price=True, timeout=30):
    """生成一条 deployment 条目；dep 为 deployments.py 中的部署标识（或短名/模型名）。"""
    d = resolve_dep(dep)
    if d is None:
        raise ValueError(f"unknown deployment: {dep}")
    seg = d["id"] + ("__" + params if params else "")
    entry = {
        "model_name": group,
        "litellm_params": {
            "model": d["model"],
            "api_base": f"{DEPLOY_BASE}/{seg}/v1",
            "api_key": "mock-key",
            "timeout": timeout,
        },
        "model_info": {"id": d["id"]},
    }
    if price:
        entry["model_info"]["input_cost_per_token"] = round(1e-6 * d["price_mult"], 12)
        entry["model_info"]["output_cost_per_token"] = round(2e-6 * d["price_mult"], 12)
    return entry


def _plan(pid, title, mode, groups, model_list, router_settings, notes="", prices=True):
    prices_map = {}
    if prices:
        for d in DEPLOYMENTS:
            prices_map[d["id"]] = (1e-6 * d["price_mult"], 2e-6 * d["price_mult"])
    return {"id": pid, "title": title, "mode": mode, "groups": groups,
            "model_list": model_list, "router_settings": router_settings,
            "notes": notes, "prices": prices_map}


def build_plans():
    plans = []
    luna, sol, aster = DEPLOYMENTS
    # 0. 单部署基线：每个模型单独成组，各跑全部样本
    single_groups = [f"single-{d['short']}" for d in DEPLOYMENTS]
    ml = [_dep(f"single-{d['short']}", d) for d in DEPLOYMENTS]
    plans.append(_plan("single", "单部署基线（single-luna / single-sol / single-aster，每部署各全量）", "single_all",
                       single_groups, ml,
                       {"routing_strategy": "simple-shuffle", "num_retries": 0},
                       "每个模型单独成组，验证模拟质量/延迟/成本基线"))
    # 1. simple-shuffle
    ml = [_dep("mock-pool", d) for d in DEPLOYMENTS]
    plans.append(_plan("shuffle", "负载均衡 simple-shuffle（mock-pool：mock-gpt-6-luna / mock-gpt-6.1-sol / mock-gpt-6.1-aster）",
                       "fixed", ["mock-pool"], ml,
                       {"routing_strategy": "simple-shuffle", "num_retries": 0},
                       "均匀随机落点，作为 mock 路由对照基线"))
    # 2. least-busy
    plans.append(_plan("least_busy", "负载均衡 least-busy（mock-pool：mock-gpt-6-luna / mock-gpt-6.1-sol / mock-gpt-6.1-aster）",
                       "fixed", ["mock-pool"], [_dep("mock-pool", d) for d in DEPLOYMENTS],
                       {"routing_strategy": "least-busy", "num_retries": 0},
                       "按在途并发/最短队列选部署"))
    # 3. latency-based：按部署注入递增延迟
    ml = [_dep("mock-pool", d, params=f"delay_ms={d['delay_ms']}") for d in DEPLOYMENTS]
    plans.append(_plan("latency",
                       "延迟感知 latency-based-routing（luna 5ms → sol 80ms → aster 250ms）", "fixed",
                       ["mock-pool"], ml,
                       {"routing_strategy": "latency-based-routing", "num_retries": 0},
                       "部署延迟经 URL 参数 delay_ms 注入；延迟路由需若干请求预热"))
    # 4. cost-based：虚拟定价按部署档次递增
    ml = [_dep("mock-pool", d) for d in DEPLOYMENTS]
    plans.append(_plan("cost", "成本感知 cost-based-routing（luna 1x → sol 4x → aster 10x）", "fixed",
                       ["mock-pool"], ml,
                       {"routing_strategy": "cost-based-routing", "num_retries": 0},
                       "虚拟定价：input=1e-6*price_mult, output=2e-6*price_mult；luna=1x, sol=4x, aster=10x"))
    # 6. fallback：主部署必 429 → 回退到备用部署
    ml = [_dep("sol-primary", sol, params="fail=429"),
          _dep("luna-backup", luna)]
    plans.append(_plan("fallback", "可靠性 fallback（sol-primary 固定 429 → luna-backup）", "fixed",
                       ["sol-primary"], ml,
                       {"routing_strategy": "simple-shuffle", "num_retries": 0,
                        "fallbacks": [{"sol-primary": ["luna-backup"]}]},
                       "主组固定 429，验证跨组 fallback 成功率与归因"))
    # 7. complexity_router（heuristic，本地规则，无 embedding）：fast / capable / flagship + auto
    ml = [
        _dep("fast", luna),
        _dep("capable", sol),
        _dep("flagship", aster),
        {"model_name": "auto",
         "litellm_params": {
             "model": "auto_router/complexity_router",
             "complexity_router_config": {
                 "classifier_type": "heuristic",
                 "tiers": {"SIMPLE": "fast", "MEDIUM": "fast",
                           "COMPLEX": "capable", "REASONING": "flagship"},
                 "return_raw_model_name": True,
             },
             "complexity_router_default_model": "capable",
         }},
    ]
    plans.append(_plan("complexity",
                       "auto 分类器 complexity_router（fast=mock-gpt-6-luna，capable=mock-gpt-6.1-sol，flagship=mock-gpt-6.1-aster）", "fixed",
                       ["auto"], ml,
                       {"routing_strategy": "simple-shuffle", "num_retries": 0},
                       "heuristic 本地规则；SIMPLE/MEDIUM→fast，COMPLEX→capable，REASONING→flagship，分类失败默认 capable"))
    return plans


def render_config(plan):
    cfg = {
        "model_list": plan["model_list"],
        "router_settings": plan["router_settings"],
        "litellm_settings": {"drop_params": True},
    }
    return yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)


# ----------------------------------------------------------------------------- offline
def _dep_score(row, dep):
    d = resolve_dep(dep)
    return float(row["ref_matrix"]["scores"][ref_slot(row, d)])


def _dep_cost(row, dep):
    d = resolve_dep(dep)
    cs = (row.get("ref_matrix") or {}).get("costs")
    if not cs:
        return None
    return float(cs[ref_slot(row, d)])


def _choose_dep(rows_subset, use_cost=False):
    best = None
    for d in DEPLOYMENTS:
        vals = [_dep_score(r, d) for r in rows_subset]
        m = sum(vals) / len(vals) if vals else 0.0
        cost = math.inf
        if use_cost:
            cs = [_dep_cost(r, d) for r in rows_subset]
            if cs and all(c is not None for c in cs):
                cost = sum(cs) / len(cs)
        key = (-m, cost, DEPLOYMENTS.index(d))
        if best is None or key < best[0]:
            best = (key, d["id"])
    return best[1]


def evaluate_rows(rows, label=""):
    n = len(rows)
    if n == 0:
        return None
    has_cost = all(r["ref_matrix"].get("costs") for r in rows)

    def mean(xs):
        xs = list(xs)
        return sum(xs) / len(xs) if xs else 0.0

    random_acc = mean(mean(_dep_score(r, d) for d in DEPLOYMENTS) for r in rows)
    oracle_acc = mean(max(_dep_score(r, d) for d in DEPLOYMENTS) for r in rows)

    # best single（固定某一个部署）
    single_accs = {d["id"]: mean(_dep_score(r, d) for r in rows) for d in DEPLOYMENTS}
    best_single_id = max(DEPLOYMENTS, key=lambda d: (single_accs[d["id"]], -DEPLOYMENTS.index(d)))["id"]
    best_single = single_accs[best_single_id]

    groups = collections.defaultdict(list)
    for r in rows:
        groups[r["taxonomy"]["type"]].append(r)
    type_choice = {}
    for t, grp in sorted(groups.items()):
        type_choice[t] = _choose_dep(grp, use_cost=has_cost)

    insample = mean(_dep_score(r, type_choice[r["taxonomy"]["type"]]) for r in rows)

    # leave-one-out
    loo_vals = []
    for r in rows:
        grp = groups[r["taxonomy"]["type"]]
        others = [x for x in grp if x is not r]
        if others:
            dep_id = _choose_dep(others, use_cost=has_cost)
        else:
            dep_id = max(DEPLOYMENTS, key=lambda d: (_dep_score(r, d), -DEPLOYMENTS.index(d)))["id"]
        loo_vals.append(_dep_score(r, dep_id))
    loo = mean(loo_vals)

    out = {
        "label": label, "n": n, "types": len(groups),
        "random": round(random_acc, 4),
        "best_single": round(best_single, 4), "best_single_id": best_single_id,
        "type_best_insample": round(insample, 4),
        "type_best_loo": round(loo, 4),
        "oracle": round(oracle_acc, 4),
        "type_best_choice": type_choice,
        "groups_n": {t: len(g) for t, g in sorted(groups.items())},
    }
    if has_cost:
        # 成本：random / loo / oracle(同分取最便宜)
        c_random = mean(mean(_dep_cost(r, d) for d in DEPLOYMENTS) for r in rows)

        def loo_cost(x):
            grp = groups[x["taxonomy"]["type"]]
            others = [y for y in grp if y is not x]
            if others:
                dep_id = _choose_dep(others, use_cost=True)
            else:
                dep_id = min(DEPLOYMENTS, key=lambda d: (-_dep_score(x, d), _dep_cost(x, d) or math.inf))["id"]
            return _dep_cost(x, dep_id)

        c_loo = mean(loo_cost(r) for r in rows)

        def oracle_cost(x):
            smax = max(_dep_score(x, d) for d in DEPLOYMENTS)
            cands = [_dep_cost(x, d) for d in DEPLOYMENTS if abs(_dep_score(x, d) - smax) < 1e-9]
            cands = [c for c in cands if c is not None]
            return min(cands) if cands else 0.0

        c_oracle = mean(oracle_cost(r) for r in rows)
        out["cost"] = {
            "random": round(c_random, 6),
            "type_best_loo": round(c_loo, 6),
            "oracle_min": round(c_oracle, 6),
        }
    return out


def run_offline(rows):
    matrix = [r for r in rows if (r.get("ref_matrix") or {}).get("scores")]
    res = {"overall": evaluate_rows(matrix, "全部有矩阵样本")}
    cost_rows = [r for r in matrix if r["ref_matrix"].get("costs")]
    res["cost_subset"] = evaluate_rows(cost_rows, "带成本子集(RB+LLM)") if cost_rows else None
    per_bench = {}
    for b in ("RouterBench", "LLMRouterBench"):
        sub = [r for r in matrix if r["source"]["benchmark"] == b]
        if sub:
            per_bench[b] = evaluate_rows(sub, b)
    res["per_benchmark"] = per_bench
    # per type
    per_type = {}
    groups = collections.defaultdict(list)
    for r in matrix:
        groups[r["taxonomy"]["type"]].append(r)
    for t, grp in sorted(groups.items()):
        best_id = res["overall"]["type_best_choice"].get(t)
        per_type[t] = {
            "n": len(grp),
            "random": round(sum(sum(_dep_score(r, d) for d in DEPLOYMENTS) / len(DEPLOYMENTS) for r in grp) / len(grp), 4),
            "type_best_dep": best_id,
            "type_best_acc": round(sum(_dep_score(r, best_id) for r in grp) / len(grp), 4) if best_id is not None else None,
        }
    res["per_type"] = per_type
    # 分难度模拟准确率（按各部署 >=0.5 判对；验证难度分档与单部署判对口径一致）
    per_diff = {}
    for lvl in ("easy", "medium", "hard"):
        sub = [r for r in matrix if r["taxonomy"].get("difficulty") == lvl]
        if not sub:
            continue
        per_diff[lvl] = {"n": len(sub)}
        for d in DEPLOYMENTS:
            acc = sum(1.0 if _dep_score(r, d) >= 0.5 else 0.0 for r in sub) / len(sub)
            per_diff[lvl][d["id"]] = round(acc, 4)
    res["per_difficulty"] = per_diff
    res["deployments"] = [
        {k: d[k] for k in ("id", "short", "model", "tier", "price_mult", "delay_ms", "note")}
        for d in DEPLOYMENTS
    ]
    return res


# ----------------------------------------------------------------------------- mock run
def ensure_mock(proc_holder):
    st, body, _ = http_json(f"http://127.0.0.1:{MOCK_PORT}/health", timeout=3)
    if st == 200:
        return None
    log = open(OUT_DIR / "mock_upstream.log", "w", encoding="utf-8")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    p = subprocess.Popen(
        [sys.executable, str(HERE / "mock_upstream.py"), "--port", str(MOCK_PORT),
         "--testset", str(TESTSET), "--hits", str(MOCK_HITS)],
        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **kw)
    proc_holder.append(p)
    deadline = time.time() + 20
    while time.time() < deadline:
        st, _, _ = http_json(f"http://127.0.0.1:{MOCK_PORT}/health", timeout=2)
        if st == 200:
            return p
        time.sleep(0.5)
    raise RuntimeError("mock upstream not ready on port %d" % MOCK_PORT)


def parse_dep(res):
    """从响应头 / api_base / mock 内容解析落点部署 id。"""
    for f in ("served", "api_base"):
        d = resolve_dep(str(res.get(f) or ""))
        if d is not None:
            return d["id"]
    s = str(res.get("content") or "")
    m = re.search(r"\[mock:([^\]]+)\]", s)
    if m:
        d = resolve_dep(m.group(1))
        if d is not None:
            return d["id"]
    d = resolve_dep(s)
    return d["id"] if d is not None else None


def sim_correct_for(row, dep):
    rm = row.get("ref_matrix") or {}
    sc = rm.get("scores") or []
    d = resolve_dep(dep)
    if not sc or d is None:
        return None
    return 1 if float(sc[ref_slot(row, d)]) >= 0.5 else 0


def _one_request(pair, key, timeout):
    model, row = pair
    payload = {"model": model, "messages": row["prompt"]["messages"], "user": row["id"]}
    t0 = time.perf_counter()
    st, body, hdrs = http_json(GATEWAY + "/v1/chat/completions", "POST", payload, key, timeout=timeout)
    ms = (time.perf_counter() - t0) * 1000.0
    content, usage = "", {}
    if isinstance(body, dict):
        try:
            content = body["choices"][0]["message"]["content"]
        except Exception:
            content = ""
        usage = body.get("usage") or {}
        err = ""
        if st != 200:
            e = body.get("error")
            err = json.dumps(e, ensure_ascii=False)[:200] if e is not None else str(body)[:200]
    else:
        err = str(body)[:200]
    res = {"model": model, "id": row["id"], "status": st, "ms": ms, "content": content[:400],
           "error": err, "served": hdrs.get("x-litellm-model-id", ""),
           "api_base": hdrs.get("x-litellm-model-api-base", ""),
           "pt": int(usage.get("prompt_tokens") or 0),
           "ct": int(usage.get("completion_tokens") or 0)}
    res["k"] = parse_dep(res)
    return res


def run_plan_tasks(plan, rows, key, concurrency, timeout, limit=None):
    tasks = build_tasks(plan, rows, limit)
    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, concurrency)) as ex:
        results = list(ex.map(lambda pair: _one_request(pair, key, timeout), tasks))
    elapsed = time.perf_counter() - t0
    return results, elapsed


def build_tasks(plan, rows, limit=None):
    rs = rows[:limit] if limit else rows
    tasks = []
    if plan["mode"] == "single_all":
        for g in plan["groups"]:
            for r in rs:
                tasks.append((g, r))
    elif plan["mode"] == "fixed":
        g = plan["groups"][0]
        for r in rs:
            tasks.append((g, r))
    else:
        raise ValueError(plan["mode"])
    return tasks


def summarize(plan, results, elapsed, rows):
    by_id = {r["id"]: r for r in rows}
    n = len(results)
    ok = [x for x in results if x["status"] == 200]
    err = n - len(ok)

    matrix = [x for x in results if (by_id[x["id"]].get("ref_matrix") or {}).get("scores")]
    arena = [x for x in results if x not in matrix]

    sim_vals = []
    per_type_ok = collections.defaultdict(lambda: [0, 0])
    per_diff_ok = collections.defaultdict(lambda: [0, 0])
    per_diff_served = collections.defaultdict(collections.Counter)
    link_ok = link_n = 0
    served = collections.Counter()
    served_rec = collections.defaultdict(lambda: [0, 0, 0])  # 落点部署 -> [请求数, 答对题数, 计入模拟准确率的样本数]
    cost_rows = []
    prices = plan.get("prices") or {}

    for x in results:
        r = by_id[x["id"]]
        sv = str(x.get("served") or "?")
        served[sv] += 1
        served_rec[sv][0] += 1
        d_lvl = r["taxonomy"].get("difficulty")
        if d_lvl:
            per_diff_served[d_lvl][str(x.get("served") or "?")] += 1
        k = x.get("k")
        sc = sim_correct_for(r, k) if x["status"] == 200 else None
        if (r.get("ref_matrix") or {}).get("scores"):
            v = 1 if sc == 1 else 0
            sim_vals.append(v)
            served_rec[sv][1] += v
            served_rec[sv][2] += 1
            t = r["taxonomy"]["type"]
            per_type_ok[t][0] += v
            per_type_ok[t][1] += 1
            if d_lvl:
                per_diff_ok[d_lvl][0] += v
                per_diff_ok[d_lvl][1] += 1
        if x["status"] == 200:
            g = grade(r, x["content"])
            exp = sim_correct_for(r, k)
            if g["graded"] and exp is not None:
                link_n += 1
                link_ok += int(int(g["correct"]) == int(exp))
            if k is not None and k in prices:
                ic, oc = prices[k]
                c = x["pt"] * ic + x["ct"] * oc
                cost_rows.append(c)

    lat = [x["ms"] for x in ok]
    sim_acc = sum(sim_vals) / len(sim_vals) if sim_vals else None
    cost_total = sum(cost_rows)
    cost_req = (cost_total / len(cost_rows)) if cost_rows else None
    sim_correct_cnt = sum(sim_vals)

    arena_ok = [x for x in arena if x["status"] == 200]
    arena_placeholder_acc = None
    if arena_ok:
        vals = []
        for x in arena_ok:
            vals.append(1 if x["content"] and x["content"] != "" else 0)
        # 占位口径：mock 上游按 md5 门限判对错，内容非空即视为返回；真实占位正确率见 mock_hits
        arena_placeholder_acc = None

    out = {
        "id": plan["id"], "title": plan["title"], "notes": plan.get("notes", ""),
        "strategy": plan["router_settings"].get("routing_strategy"),
        "requests": n, "ok": len(ok), "errors": err,
        "error_rate": round(err / n, 4) if n else None,
        "elapsed_s": round(elapsed, 2),
        "rps": round(len(ok) / elapsed, 1) if elapsed > 0 else None,
        "p50_ms": round(percentile(lat, 50), 1), "p95_ms": round(percentile(lat, 95), 1),
        "p99_ms": round(percentile(lat, 99), 1),
        "sim_n": len(sim_vals), "sim_accuracy": (round(sim_acc, 4) if sim_acc is not None else None),
        "sim_correct": sim_correct_cnt,
        "cost_per_req": (round(cost_req, 8) if cost_req is not None else None),
        "link_check": {"n": link_n, "agree": link_ok,
                       "rate": round(link_ok / link_n, 4) if link_n else None},
        "served": dict(served.most_common(12)),
        "served_stats": {k: {"requests": v[0], "sim_correct": v[1], "sim_n": v[2]}
                         for k, v in sorted(served_rec.items(), key=lambda kv: (-kv[1][0], kv[0]))},
        "served_distinct": len(served),
        "per_type_sim": {t: {"n": v[1], "acc": round(v[0] / v[1], 4) if v[1] else None}
                         for t, v in sorted(per_type_ok.items())},
        "per_difficulty": {
            lvl: {"n": per_diff_ok[lvl][1],
                  "acc": round(per_diff_ok[lvl][0] / per_diff_ok[lvl][1], 4) if per_diff_ok[lvl][1] else None,
                  "served": dict(per_diff_served[lvl].most_common(6))}
            for lvl in ("easy", "medium", "hard") if per_diff_ok[lvl][1]
        },
        "sample_errors": [{"id": x["id"], "model": x["model"], "status": x["status"], "error": x["error"]}
                          for x in results if x["status"] != 200][:5],
        "arena_placeholder_n": len(arena),
    }

    if plan["mode"] == "single_all":
        by_group = collections.defaultdict(list)
        for x in results:
            by_group[x["model"]].append(x)
        per_group = {}
        for g, xs in by_group.items():
            sub_ok = [x for x in xs if x["status"] == 200]
            sims = []
            link_g_n = link_g_ok = 0
            cost_g = []
            pd_g = collections.defaultdict(lambda: [0, 0])
            for x in xs:
                r = by_id[x["id"]]
                if (r.get("ref_matrix") or {}).get("scores"):
                    exp = sim_correct_for(r, x.get("k")) if x["status"] == 200 else None
                    v = 1 if (x["status"] == 200 and exp == 1) else 0
                    sims.append(v)
                    dl = r["taxonomy"].get("difficulty")
                    if dl:
                        pd_g[dl][0] += v
                        pd_g[dl][1] += 1
                else:
                    exp = None
                if x["status"] == 200:
                    gr = grade(r, x["content"])
                    if gr["graded"] and exp is not None:
                        link_g_n += 1
                        link_g_ok += int(int(gr["correct"]) == int(exp))
                    k = x.get("k")
                    if k is not None and k in prices:
                        ic, oc = prices[k]
                        cost_g.append(x["pt"] * ic + x["ct"] * oc)
            lg = [x["ms"] for x in sub_ok]
            sim_correct_g = sum(sims)
            cost_g_total = sum(cost_g)
            per_group[g] = {
                "n": len(xs), "ok": len(sub_ok), "errors": len(xs) - len(sub_ok),
                "error_rate": round((len(xs) - len(sub_ok)) / len(xs), 4) if xs else None,
                "sim_accuracy": round(sim_correct_g / len(sims), 4) if sims else None,
                "sim_n": len(sims),
                "sim_correct": sim_correct_g,
                "cost_per_req": round(cost_g_total / len(cost_g), 8) if cost_g else None,
                "p50_ms": round(percentile(lg, 50), 1), "p95_ms": round(percentile(lg, 95), 1),
                "p99_ms": round(percentile(lg, 99), 1),
                "link_check": {"n": link_g_n, "agree": link_g_ok,
                               "rate": round(link_g_ok / link_g_n, 4) if link_g_n else None},
                "served": dict(collections.Counter(str(x.get("served") or "?") for x in xs)),
                "per_difficulty": {
                    lvl: {"n": pd_g[lvl][1],
                          "acc": round(pd_g[lvl][0] / pd_g[lvl][1], 4) if pd_g[lvl][1] else None}
                    for lvl in ("easy", "medium", "hard") if pd_g[lvl][1]
                },
            }
        out["per_group"] = per_group
    return out


# ----------------------------------------------------------------------------- report
def _rel_disp(p):
    """报告中展示路径时尽量写成相对 EVAL_HOME 的形式，避免把本机绝对路径带进报告。"""
    try:
        return Path(p).resolve().relative_to(EVAL_HOME.resolve()).as_posix()
    except Exception:
        return str(p)


def write_report(ts, rows, manifest, offline, mock_results, ladder, config_note, args):
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    md_path = REPORT_DIR / f"unified_{ts}.md"
    js_path = REPORT_DIR / f"unified_{ts}.json"

    L = []
    placeholder_n = manifest["total"] - manifest["matrix_rows"]
    sim_n = manifest.get("matrix_rows", 0)
    col_rule = "按每行 `ref_matrix.deployment_cols` 的列号取对应模型列（每个来源显式选 cheap/mid/flagship 三列）"
    L += ["# 统一路由评测报告（offline + mock）", "",
          f"- 时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}；范围：**offline + mock，无真实 LLM 调用**",
          "- 口径声明：mock 质量均为**模拟口径**（`mode=mock, simulated_quality=true`），按 `ref_matrix` 逐样本判定，不代表任何真实模型能力",
          f"- 测试集：`{_rel_disp(TESTSET)}`，{manifest['total']} 条（有矩阵 {manifest['matrix_rows']} / 有 GT {manifest['gt_rows']}"
          + (f" / 无矩阵占位 {placeholder_n}" if placeholder_n else "") + f"），sha256 `{manifest['sha256'][:16]}…`",
          f"- 网关：`{GATEWAY}`（本机进程 `{_default_gateway_bin().name}`）；mock 上游：本机 `:{MOCK_PORT}`",
          f"- 并发：{args.concurrency}；超时：{args.timeout}s；限定样本：{args.limit or '全部'}",
          f"- 配置文件：{config_note}（基础 `config.yaml` 保持原样，不做备份/替换）",
          "",
          ]

    if offline:
        ov = offline["overall"]
        L += ["**部署列映射（3 个命名 mock 部署；每个来源按本地模型池显式选 cheap/mid/flagship 三列）**", "",
              "| 部署标识 | 模型 | 定位 | 虚拟价格倍数 | latency 注入 |", "|---|---|---|---|---|"]
        for d in offline.get("deployments", []):
            L.append(f"| `{d['id']}` | `{d['model']}` | {d['tier']} | {d['price_mult']}x | {d['delay_ms']}ms |")
        triads = manifest.get("deployment_triads") or {}
        if triads:
            L += ["", "| 来源 | luna 列 | sol 列 | aster 列 |", "|---|---|---|---|"]
            for k, v in triads.items():
                L.append(f"| {k} | `{v['luna_model']}` | `{v['sol_model']}` | `{v['aster_model']}` |")
        L += ["", f"## 1. 离线矩阵回放（{ov['n']} 条有矩阵样本；部署口径：{col_rule}）", "",
              "| 策略 | 模拟准确率 | 说明 |", "|---|---|---|",
              f"| Random（逐题均匀期望） | {ov['random']*100:.1f}% | 3 个部署逐题取平均 |",
              f"| Best-Single（固定 `{ov['best_single_id']}`） | {ov['best_single']*100:.1f}% | 全样本最优单部署 |",
              f"| Type-Best (in-sample) | {ov['type_best_insample']*100:.1f}% | 每统一 type 选最优部署（乐观上界） |",
              f"| Type-Best LOO | {ov['type_best_loo']*100:.1f}% | 每条用同 type 其余样本选部署 |",
              f"| Oracle | {ov['oracle']*100:.1f}% | 逐题在 3 个部署中选最高分 |",
              ""]
        cost_sub = offline.get("cost_subset")
        if cost_sub and "cost" in cost_sub:
            c = cost_sub["cost"]
            L += [f"**成本（{cost_sub['n']} 条带成本样本；用基准原始 total_cost）**", "",
                  "| 策略 | 模拟准确率 | 平均成本/请求 |", "|---|---|---|",
                  f"| Random | {cost_sub['random']*100:.1f}% | ${c['random']:.6f} |",
                  f"| Type-Best LOO | {cost_sub['type_best_loo']*100:.1f}% | ${c['type_best_loo']:.6f} |",
                  f"| Oracle（同分取最便宜） | {cost_sub['oracle']*100:.1f}% | ${c['oracle_min']:.6f} |",
                  ""]
        L += ["**统一 type 的离线最优部署（仅离线分析，不作为网关配置）**", "",
              "| 统一 type | 样本 | Random | Type-Best 部署 | Type-Best 准确率 |", "|---|---|---|---|---|"]
        for t, v in offline["per_type"].items():
            L.append(f"| {t} | {v['n']} | {v['random']*100:.1f}% | `{v['type_best_dep']}` | {v['type_best_acc']*100:.1f}% |")
        pdiff = offline.get("per_difficulty") or {}
        if pdiff:
            L += ["", "**分难度模拟准确率（单部署按 `scores >= 0.5` 判对；用于核对难度分档方向）**", "",
                  "| 难度 | 样本 | `mock-gpt-6-luna` | `mock-gpt-6.1-sol` | `mock-gpt-6.1-aster` |", "|---|---:|---:|---:|---:|"]
            for lvl in ("easy", "medium", "hard"):
                v = pdiff.get(lvl)
                if not v:
                    continue
                L.append(f"| {lvl} | {v['n']} | {v['mock-gpt-6-luna']*100:.1f}% | "
                         f"{v['mock-gpt-6.1-sol']*100:.1f}% | {v['mock-gpt-6.1-aster']*100:.1f}% |")
        L += ["", "**分基准（统一集内，3 部署口径）**", "",
              "| 基准 | 样本 | Random | Best-Single | Type-Best(in) | Type-Best LOO | Oracle |", "|---|---|---|---|---|---|---|"]
        for b, m in offline["per_benchmark"].items():
            L.append(f"| {b} | {m['n']} | {m['random']*100:.1f}% | {m['best_single']*100:.1f}% (`{m['best_single_id']}`) | "
                     f"{m['type_best_insample']*100:.1f}% | {m['type_best_loo']*100:.1f}% | {m['oracle']*100:.1f}% |")
        L.append("")

    def _dep_short(k):
        d = DEP_BY_ID.get(k)
        return d["short"] if d else k

    def _fmt_served(d):
        if not isinstance(d, dict) or not d:
            return "—"
        items = sorted(d.items(), key=lambda kv: (-kv[1], str(kv[0])))
        return " / ".join(f"{_dep_short(k)}:{v}" for k, v in items)

    def _row_vals(rr):
        sim = f"{rr['sim_accuracy']*100:.1f}%" if rr.get("sim_accuracy") is not None else "—"
        sc = f"{rr.get('sim_correct', 0)}/{rr.get('sim_n', 0)}" if rr.get("sim_n") else "—"
        lc = rr.get("link_check") or {"n": 0, "agree": 0, "rate": None}
        ll = (f"{lc['agree']}/{lc['n']} ({lc['rate']*100:.1f}%)" if lc.get("n") else "—")
        cr = f"${rr['cost_per_req']:.6f}" if rr.get("cost_per_req") is not None else "—"
        er = f"{rr['error_rate']*100:.1f}%" if rr.get("error_rate") is not None else "—"
        return (f"{rr['requests']} | {er} | {sim} | {sc} | "
                f"{rr['p50_ms']:.0f}/{rr['p95_ms']:.0f}/{rr['p99_ms']:.0f} | {cr} | {ll} | {_fmt_served(rr.get('served'))}")

    if mock_results:
        L += [f"## 2. Mock 网关实跑（{GATEWAY}；质量=模拟口径）", "",
              f"| 配置 | 请求 | 错误率 | 模拟准确率({sim_n}) | 答对题数 | P50/P95/P99 ms | cost/req | Link 核对 | 落点（部署:请求数） |",
              "|---|---|---|---|---|---|---|---|---|"]
        for r in mock_results:
            pg = r.get("per_group") or {}
            if r["id"] == "single" and pg:
                # 三个单部署组分别列出，不做平均
                for g, v in pg.items():
                    vv = {"requests": v["n"], "error_rate": v.get("error_rate"), "sim_accuracy": v.get("sim_accuracy"),
                          "sim_correct": v.get("sim_correct"), "sim_n": v.get("sim_n"),
                          "p50_ms": v.get("p50_ms", 0), "p95_ms": v.get("p95_ms", 0), "p99_ms": v.get("p99_ms", 0),
                          "cost_per_req": v.get("cost_per_req"),
                          "link_check": v.get("link_check"), "served": v.get("served")}
                    L.append(f"| single · `{g}` | {_row_vals(vv)} |")
            else:
                L.append(f"| {r['title']} | {_row_vals(r)} |")
        L.append("")

        for r in mock_results:
            L += [f"### {r['title']}", "",
                  f"- 策略：`{r['strategy']}`；{r['notes']}",
                  f"- 请求 {r['requests']}（成功 {r['ok']}，失败 {r['errors']}），耗时 {r['elapsed_s']}s，RPS {r['rps']}",
                  f"- 落点分布（部署:请求数，按 x-litellm-model-id 统计）：`{_fmt_served(r['served'])}`",
                  f"- 分类型模拟准确率：`{ {t: (round(v['acc']*100, 1) if v['acc'] is not None else None) for t, v in r['per_type_sim'].items()} }`"]
            pdg = {g: (v.get("per_difficulty") or {}) for g, v in (r.get("per_group") or {}).items()}
            if any(pdg.values()):
                gs = [g for g in pdg if pdg[g]]
                L += ["", "**分难度模拟准确率（各单部署组在实际请求上的判对率）**", "",
                      "| 难度 | 样本 | " + " | ".join(f"`{g}`" for g in gs) + " |",
                      "|---|---:|" + "---:|" * len(gs)]
                for lvl in ("easy", "medium", "hard"):
                    nn = next((pdg[g][lvl]["n"] for g in gs if lvl in pdg[g]), "—")
                    cells = [f"{pdg[g][lvl]['acc']*100:.1f}%" if (lvl in pdg[g] and pdg[g][lvl].get("acc") is not None) else "—" for g in gs]
                    L.append(f"| {lvl} | {nn} | " + " | ".join(cells) + " |")
            elif r.get("per_difficulty"):
                L += ["", "**分难度模拟准确率（按该配置实际落点部署判对；easy / medium / hard 各 100 条）**", "",
                      "| 难度 | 模拟准确率 | 落点分布 |", "|---|---:|---|"]
                for lvl in ("easy", "medium", "hard"):
                    v = r["per_difficulty"].get(lvl)
                    if not v:
                        continue
                    acc = f"{v['acc']*100:.1f}%" if v.get("acc") is not None else "—"
                    L.append(f"| {lvl} | {acc} | `{v.get('served')}` |")
            if r["id"] != "single" and r.get("served_stats"):
                L += ["", "**各部署落点统计（按实际落点计；答对题数按模拟口径 `scores >= 0.5` 判定）**", "",
                      "| 部署 | 请求数 | 答对题数 | 模拟准确率 |", "|---|---:|---:|---:|"]
                for dp, v in r["served_stats"].items():
                    nm = dp if dp == "?" else f"`{dp}`"
                    acc = f"{v['sim_correct']/v['sim_n']*100:.1f}%" if v.get("sim_n") else "—"
                    L.append(f"| {nm} | {v['requests']} | {v['sim_correct']}/{v['sim_n']} | {acc} |")
            if r.get("per_group"):
                L += ["", "| 单部署组 | 请求 | 错误率 | 模拟准确率 | 答对题数 | cost/req | P50/P95 ms | Link 核对 | 落点（部署:请求数） |",
                      "|---|---:|---:|---:|---:|---:|---|---|---|"]
                for g, v in r["per_group"].items():
                    sg = v["sim_accuracy"]
                    sg_s = f"{sg*100:.1f}%" if sg is not None else "—"
                    sc = f"{v.get('sim_correct', 0)}/{v.get('sim_n', 0)}" if v.get("sim_n") else "—"
                    lc = v.get("link_check") or {}
                    ll = f"{lc.get('agree')}/{lc.get('n')}" if lc.get("n") else "—"
                    cr = f"${v['cost_per_req']:.6f}" if v.get("cost_per_req") is not None else "—"
                    er = f"{v['error_rate']*100:.1f}%" if v.get("error_rate") is not None else "—"
                    L.append(f"| `{g}` | {v['n']} | {er} | {sg_s} | {sc} | {cr} | {v['p50_ms']:.0f}/{v['p95_ms']:.0f} | {ll} | {_fmt_served(v['served'])} |")
            if r["sample_errors"]:
                L += ["", "失败样例（最多 5 条）："]
                for e in r["sample_errors"]:
                    L.append(f"- `{e['id']}` model={e['model']} status={e['status']} err={e['error'][:120]}")
            L.append("")

    if ladder:
        L += [f"## 3. 并发阶梯（shuffle 配置，同 {len(rows)} 条）", "",
              "| 并发 | 请求 | 错误 | 耗时 s | RPS | P50 ms | P95 ms | P99 ms |", "|---|---|---|---|---|---|---|---|"]
        for c, v in ladder.items():
            L.append(f"| {c} | {v['n']} | {v['errors']} | {v['elapsed_s']} | {v['rps']} | {v['p50_ms']} | {v['p95_ms']} | {v['p99_ms']} |")
        L.append("")

    L += ["## 4. 口径与限制", "",
          f"- 部署映射：评测只使用 3 个命名 mock 部署，{col_rule}；",
          "  离线矩阵与 mock 实跑共用同一部署口径；模型名是 mock 别名，不代表真实模型能力。",
          "- 离线：Random 为 3 个部署逐题取平均后的期望；Best-Single 为固定单一部署的最优；Type-Best 为按统一 type 选部署",
          "  （in-sample 为乐观估计，LOO 为留一估计）；离线成本用基准自带 total_cost。",
          f"- mock 模拟质量：{sim_n} 条有矩阵样本按 `scores[部署对应列] >= 0.5` 判定（确定性）"
          + (f"；{placeholder_n} 条无矩阵样本由 mock 上游按 md5 门限占位，只验证链路，不计入模拟质量对比。" if placeholder_n
             else "；全部样本均有矩阵，无占位样本。"),
          f"- 指标口径：`模拟准确率({sim_n})` = 正确数 / {sim_n}（HTTP 失败记 0）；`Link 核对` = mock 返回内容经 `graders.py` 判分与模拟标记的一致率（验证判分链路）；",
          "  `cost/req` 用配置里的虚拟定价（luna=1x、sol=4x、aster=10x；input=1e-6*倍数、output=2e-6*倍数）乘响应 usage 计算，",
          "  仅用于验证成本路由/统计，不是真实价格。",
          f"- `答对题数` = 模拟口径判对的题数 / 计入模拟准确率的样本数（即 `x/{sim_n}`）；`落点（部署:请求数）` = 实际落在各部署上的请求数",
          "  （按响应头 `x-litellm-model-id` 统计，部署用短名 luna/sol/aster 表示；`?` 表示未拿到落点标识的失败请求）。",
          "- latency 配置按部署注入延迟（luna=5ms、sol=80ms、aster=250ms），P50/P95 偏高属预期；latency-based-routing 需要若干请求预热。",
          "- 报告由 `testsets/run_unified_eval.py` 生成；配置模板、mock 上游与 grader 同目录。", ""]

    md_path.write_text("\n".join(L), encoding="utf-8")
    rep_args = dict(vars(args))
    for k in ("testset", "out_dir", "config", "env_file", "gateway_bin"):
        if rep_args.get(k):
            rep_args[k] = _rel_disp(rep_args[k])
    js_path.write_text(json.dumps({
        "ts": ts, "args": rep_args, "scope": "offline+mock",
        "simulated_quality": True,
        "manifest": {k: manifest.get(k) for k in ("total", "matrix_rows", "gt_rows", "sha256", "by_type", "by_benchmark")},
        "offline": offline, "mock": mock_results, "ladder": ladder,
        "config_note": config_note,
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return md_path, js_path


# ----------------------------------------------------------------------------- main
def main():
    global TESTSET, OUT_DIR, REPORT_DIR, MOCK_HITS, CONFIG_PATH, LAUNCH_CONFIG, ENV_PATH
    global GATEWAY, MOCK_PORT, MOCK_HOST, DEPLOY_BASE
    global GATEWAY_BACKEND, GATEWAY_BIN
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["offline", "mock", "all"], default="all")
    ap.add_argument("--testset", default=str(TESTSET))
    ap.add_argument("--out-dir", default=str(OUT_DIR), help="报告/记录输出目录（默认脚本目录或 $LITELLM_EVAL_HOME）")
    ap.add_argument("--config", default=str(CONFIG_PATH) if CONFIG_PATH else "", help="网关基础 config.yaml（仅用于定位 env，评测不改动它）")
    ap.add_argument("--env-file", default=str(ENV_PATH) if ENV_PATH else "", help="网关 env 文件（LITELLM_MASTER_KEY）")
    ap.add_argument("--gateway", default=GATEWAY, help="网关地址（默认 http://127.0.0.1:4000）")
    ap.add_argument("--gateway-backend", choices=["process"], default="process",
                    help="兼容保留：仅 process（本机拉起 litellm 进程，pip 安装）")
    ap.add_argument("--gateway-bin", default=GATEWAY_BIN,
                    help="litellm 可执行文件（默认 <脚本目录>/.venv/.../litellm.exe 或 PATH）")
    ap.add_argument("--keep-gateway", action="store_true", help="评测结束后保留网关进程（默认停止）")
    ap.add_argument("--reuse-gateway", action="store_true",
                    help="复用已单独启动的网关（gateway_ctl.py start）：不切配置/不重启/不停止，仅发请求（一次只能测一个 --configs 配置）")
    ap.add_argument("--mock-port", type=int, default=MOCK_PORT, help="mock 上游端口（默认 4120）")
    ap.add_argument("--mock-host", default=MOCK_HOST, help="网关访问 mock 上游的地址（默认 127.0.0.1）")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（调试）")
    ap.add_argument("--configs", default="all",
                    help="mock 配置子集，逗号分隔: single,shuffle,least_busy,latency,cost,fallback,complexity")
    ap.add_argument("--no-ladder", action="store_true")
    args = ap.parse_args()

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    TESTSET = Path(args.testset)
    OUT_DIR = Path(args.out_dir)
    REPORT_DIR = OUT_DIR / "reports"
    MOCK_HITS = OUT_DIR / "mock_hits.jsonl"
    if args.config:
        CONFIG_PATH = Path(args.config)
    ENV_PATH = Path(args.env_file) if args.env_file else default_env_file(CONFIG_PATH)
    GATEWAY = args.gateway.rstrip("/")
    GATEWAY_BACKEND = "process"
    GATEWAY_BIN = args.gateway_bin
    MOCK_PORT = args.mock_port
    MOCK_HOST = args.mock_host or "127.0.0.1"
    DEPLOY_BASE = f"http://{MOCK_HOST}:{MOCK_PORT}/deploy"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path = TESTSET.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    rows = [json.loads(l) for l in TESTSET.read_text(encoding="utf-8").splitlines() if l.strip()]
    matrix_rows = [r for r in rows if (r.get("ref_matrix") or {}).get("scores")]
    if not manifest:
        manifest = {"total": len(rows), "matrix_rows": len(matrix_rows),
                    "gt_rows": sum(1 for r in rows if r["answer"].get("type") not in (None, "none")),
                    "sha256": hashlib.sha256(TESTSET.read_bytes()).hexdigest()}

    offline = None
    if args.mode in ("offline", "all"):
        offline = run_offline(rows)
        print(f"[offline] n={offline['overall']['n']} random={offline['overall']['random']:.3f} "
              f"loo={offline['overall']['type_best_loo']:.3f} oracle={offline['overall']['oracle']:.3f}")
    if args.mode == "offline":
        md, js = write_report(ts, rows, manifest, offline, [], None, "未启动网关（纯离线）", args)
        print(f"[REPORT] {md}\n[REPORT] {js}")
        return

    # ---------- mock ----------
    reuse = bool(getattr(args, "reuse_gateway", False))
    if not reuse and (not CONFIG_PATH or not CONFIG_PATH.exists()):
        raise SystemExit(f"gateway config not found: {CONFIG_PATH}; 用 --config 指定（或设 LITELLM_CONFIG_PATH / LITELLM_DATA_DIR）")
    if not ENV_PATH or not ENV_PATH.exists():
        raise SystemExit(f"gateway env file not found: {ENV_PATH}; 用 --env-file 指定（或设 LITELLM_ENV_FILE）")
    env = read_env_file(ENV_PATH)
    master_key = env.get("LITELLM_MASTER_KEY", "")
    if not master_key:
        raise SystemExit("LITELLM_MASTER_KEY not found in " + str(ENV_PATH))
    _ignore_interrupt_during_mock()

    if offline is None:
        offline = run_offline(rows)

    plans = build_plans()
    wanted = None if args.configs.strip() == "all" else {x.strip() for x in args.configs.split(",") if x.strip()}
    if wanted:
        plans = [p for p in plans if p["id"] in wanted]

    if reuse and len(plans) != 1:
        raise SystemExit("--reuse-gateway 一次只能测一个配置（--configs <id>）；切换配置请先 gateway_ctl.py stop 再 start")

    # 1) 配置：每个评测配置固定渲染到 configs/<id>.yaml；不改动基础 config.yaml，因此无需备份/恢复
    CONFIGS_DIR.mkdir(parents=True, exist_ok=True)
    if reuse:
        config_note = "复用已独立启动的网关（按 configs/<配置>.yaml 启动，未修改 config.yaml）"
        print(f"[reuse] 复用已运行网关 {GATEWAY}（不切配置/不重启/不停止）", flush=True)
    else:
        config_note = f"按配置渲染到 `{_rel_disp(CONFIGS_DIR)}/<配置>.yaml` 并直接以该文件启动网关"
        print(f"[configs] {CONFIGS_DIR}（不修改 config.yaml）", flush=True)

    mock_procs = []
    mock_results = []
    ladder = None
    try:
        ensure_mock(mock_procs)
        print(f"[mock] upstream ready on :{MOCK_PORT}")

        for plan in plans:
            expect_groups = sorted({m["model_name"] for m in plan["model_list"]})
            if reuse:
                meta = read_gateway_meta()
                cur_id = meta.get("config_id")
                if cur_id and cur_id != plan["id"]:
                    raise SystemExit(
                        f"独立网关当前运行配置是 {cur_id}，与要测的 {plan['id']} 不一致；"
                        f"先 gateway_ctl.py stop，再 gateway_ctl.py start --config-id {plan['id']}")
                ok, why = wait_gateway(master_key, expect_groups, timeout=15)
                rc, msg = 0, "reuse"
                print(f"[reuse] gateway {GATEWAY} ready={ok} {why} (config={plan['id']})", flush=True)
            else:
                cfg_file = CONFIGS_DIR / f"{plan['id']}.yaml"
                cfg_file.write_text(render_config(plan), encoding="utf-8")
                LAUNCH_CONFIG = cfg_file
                rc, msg = restart_gateway()
                print(f"[cfg {plan['id']}] gateway launching ({msg}); waiting ready (~80-90s, 首次迁移较慢，请勿中断) ...", flush=True)
                ok, why = wait_gateway(master_key, expect_groups, timeout=180)
                print(f"[cfg {plan['id']}] restart rc={rc} ready={ok} {why}", flush=True)
            if not ok:
                if reuse:
                    raise SystemExit(
                        f"复用网关未就绪或配置不匹配: {why}；先运行 gateway_ctl.py status，"
                        f"或 gateway_ctl.py stop 后 start --config-id {plan['id']}")
                mock_results.append({"id": plan["id"], "title": plan["title"], "notes": plan.get("notes", ""),
                                     "strategy": plan["router_settings"].get("routing_strategy"),
                                     "skipped": True, "reason": f"gateway not ready: {why} / {msg}",
                                     "requests": 0, "ok": 0, "errors": 0, "error_rate": None,
                                     "elapsed_s": 0, "rps": None, "p50_ms": 0, "p95_ms": 0, "p99_ms": 0,
                                     "sim_n": 0, "sim_accuracy": None, "sim_correct": 0,
                                     "cost_per_req": None, "served_stats": {},
                                     "link_check": {"n": 0, "agree": 0, "rate": None},
                                     "served": {}, "served_distinct": 0, "per_type_sim": {},
                                     "sample_errors": [], "per_group": {}})
                continue
            http_json(f"http://127.0.0.1:{MOCK_PORT}/reset", timeout=5)
            results, elapsed = run_plan_tasks(plan, rows, master_key, args.concurrency, args.timeout,
                                              limit=args.limit or None)
            summ = summarize(plan, results, elapsed, rows)
            mock_results.append(summ)
            print(f"[done {plan['id']}] n={summ['requests']} err={summ['errors']} "
                  f"sim={summ['sim_accuracy']} p95={summ['p95_ms']}ms served={summ['served']}", flush=True)

            if plan["id"] == "shuffle" and not args.no_ladder and not args.limit:
                ladder = {}
                for c in (1, 2, 4, 8, 16):
                    http_json(f"http://127.0.0.1:{MOCK_PORT}/reset", timeout=5)
                    rs, el = run_plan_tasks(plan, rows, master_key, c, args.timeout)
                    ok_rs = [x for x in rs if x["status"] == 200]
                    lg = [x["ms"] for x in ok_rs]
                    ladder[str(c)] = {
                        "n": len(rs), "errors": len(rs) - len(ok_rs), "elapsed_s": round(el, 2),
                        "rps": round(len(ok_rs) / el, 1) if el > 0 else None,
                        "p50_ms": round(percentile(lg, 50), 1),
                        "p95_ms": round(percentile(lg, 95), 1),
                        "p99_ms": round(percentile(lg, 99), 1),
                    }
                    print(f"[ladder c={c}] {ladder[str(c)]}", flush=True)
    finally:
        # 清理阶段屏蔽二次 Ctrl+C / Ctrl+Break
        _shield_signals()
        if reuse:
            print("[reuse] 网关保持原样运行（未重启/停止）", flush=True)
        else:
            keep = bool(getattr(args, "keep_gateway", False))
            if keep:
                print("[cleanup] gateway process kept running (--keep-gateway)", flush=True)
            else:
                stop_gateway_process()
                print("[cleanup] gateway process stopped；config.yaml 未被改动", flush=True)
        for p in mock_procs:
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                pass

    md, js = write_report(ts, rows, manifest, offline, mock_results, ladder, config_note, args)
    print("\n===== SUMMARY =====")
    for r in mock_results:
        if r.get("skipped"):
            print(f"{r['id']:<12} SKIPPED: {r.get('reason')}")
        else:
            print(f"{r['id']:<12} n={r['requests']} err={r['errors']} sim={r['sim_accuracy']} "
                  f"p95={r['p95_ms']}ms served={list(r['served'].keys())[:4]}")
    print(f"[REPORT] {md}\n[REPORT] {js}")


if __name__ == "__main__":
    main()
