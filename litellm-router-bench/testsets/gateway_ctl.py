"""独立管理 mock 评测用的 LiteLLM 网关（本机 pip 进程模式）。

用途：把「起网关」与「跑评测」解耦，网关启动一次后可反复跑同一配置的评测，不必每次重启：
  .venv/Scripts/python gateway_ctl.py start --config-id single
  .venv/Scripts/python run_unified_eval.py --mode mock --gateway-backend process \
      --configs single --reuse-gateway --limit 12 --no-ladder
  .venv/Scripts/python gateway_ctl.py status
  .venv/Scripts/python gateway_ctl.py stop

要点：
  - start 会把对应配置渲染到 <EVAL_HOME>/.gateway/<id>.yaml（不改动 config.yaml），
    以隐藏后台守护进程拉起 litellm 并保持其 stdin 管道打开（litellm supervisor 在 stdin EOF 时会退出），
    网关日志写 <EVAL_HOME>/gateway.log，守护日志写 .gateway/daemon.log，状态写 .gateway/meta.json。
  - stop 结束守护进程及其子进程树；关闭终端窗口后网关仍会继续运行。
  - 一次只能运行一个配置；切换配置先 stop 再 start。
  - mock 上游（:4120）仍由 run_unified_eval.py 在每次评测时自动拉起/清理，无需单独管理。
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import run_unified_eval as R  # noqa: E402
from paths import EVAL_HOME, default_config, default_env_file, default_testset  # noqa: E402

STATE_DIR = EVAL_HOME / ".gateway"
META_PATH = STATE_DIR / "meta.json"
DAEMON_LOG = STATE_DIR / "daemon.log"
GW_LOG = EVAL_HOME / "gateway.log"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 不走系统代理（与运行器一致）


# ----------------------------------------------------------------------------- helpers
def _read_env_file(path: Path):
    out = {}
    if not path or not Path(path).exists():
        return out
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _http_json(url, key=None, timeout=5):
    headers = {"User-Agent": "gateway-ctl/1.0"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace") or "{}"
            try:
                body = json.loads(raw)
            except Exception:
                body = {"_raw": raw[:300]}
            return r.status, body
    except urllib.error.HTTPError as e:
        return e.code, {}
    except Exception:
        return 0, {}


def _port_open(host: str, port: int, timeout=0.8):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _pid_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _read_meta():
    try:
        return json.loads(META_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_meta(meta):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = META_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, META_PATH)


def _gateway_url(args):
    return (args.gateway or os.environ.get("LITELLM_GATEWAY", "http://127.0.0.1:4000")).rstrip("/")


def _host_port(url: str):
    from urllib.parse import urlparse
    u = urlparse(url)
    host = "127.0.0.1" if u.hostname in (None, "localhost", "127.0.0.1") else u.hostname
    return host, (u.port or (443 if u.scheme == "https" else 80))


def _configure_runtime(args):
    """把 --testset/--out-dir/--env-file/--mock-port/mock-host 同步到 run_unified_eval 的模块全局，复用它渲染配置。"""
    R.TESTSET = Path(args.testset)
    R.OUT_DIR = Path(args.out_dir)
    R.REPORT_DIR = R.OUT_DIR / "reports"
    R.CONFIG_PATH = default_config()
    R.ENV_PATH = Path(args.env_file) if args.env_file else default_env_file(R.CONFIG_PATH)
    R.GATEWAY = _gateway_url(args)
    R.GATEWAY_BIN = args.gateway_bin or ""
    R.MOCK_PORT = int(args.mock_port)
    R.MOCK_HOST = args.mock_host or "127.0.0.1"
    R.DEPLOY_BASE = f"http://{R.MOCK_HOST}:{R.MOCK_PORT}/deploy"


def _load_plans(args):
    _configure_runtime(args)
    rows = [json.loads(l) for l in R.TESTSET.read_text(encoding="utf-8").splitlines() if l.strip()]
    offline = R.run_offline(rows)
    plans = {p["id"]: p for p in R.build_plans(offline["type_route"])}
    return plans


def _check_ready(gw_url, key, expect_groups, timeout):
    """等待网关 /health/liveliness=200 且 /v1/models 含全部预期组。"""
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        st, _ = _http_json(gw_url + "/health/liveliness", timeout=3)
        if st == 200:
            st2, body = _http_json(gw_url + "/v1/models", key=key, timeout=5)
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


def _tail(path: Path, n=20):
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])
    except Exception:
        return ""


# ----------------------------------------------------------------------------- daemon (_serve)
def cmd_serve(args):
    """后台守护进程：持有 litellm 的 stdin 管道并等待其退出。不要直接手动运行。"""
    cfg = Path(args.config_file).resolve()
    env_file = Path(args.env_file) if args.env_file else None
    exe = Path(args.gateway_bin).resolve()
    if not exe.exists():
        print(f"gateway bin not found: {exe}", file=sys.stderr, flush=True)
        return 1
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    gw_log = Path(args.gw_log)
    gw_log.parent.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.update(_read_env_file(env_file))
    env["PYTHONUTF8"] = "1"  # 防止 GBK 读取含中文注释的 UTF-8 配置
    env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")

    log_fh = open(gw_log, "a", encoding="utf-8")
    log_fh.write(f"\n===== {datetime.now().isoformat(timespec='seconds')} gateway_ctl start config={cfg} port={args.port} =====\n")
    log_fh.flush()
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        [str(exe), "--config", str(cfg), "--host", args.host, "--port", str(args.port)],
        stdin=subprocess.PIPE, stdout=log_fh, stderr=subprocess.STDOUT,
        cwd=str(cfg.parent), env=env, **kw)
    meta = {
        "config_id": args.config_id,
        "config_path": str(cfg),
        "daemon_pid": os.getpid(),
        "gateway_pid": proc.pid,
        "gateway": args.gateway_url,
        "host": args.host,
        "port": args.port,
        "started": datetime.now().isoformat(timespec="seconds"),
        "gateway_log": str(gw_log),
        "env_file": str(env_file) if env_file else "",
    }
    _write_meta(meta)
    print(f"[serve] litellm pid={proc.pid} config={args.config_id} started", flush=True)
    rc = proc.wait()
    print(f"[serve] litellm exited rc={rc}", flush=True)
    # 仅清理仍属于自己的 meta（stop 可能已删除/被新实例覆盖）
    cur = _read_meta()
    if cur.get("daemon_pid") == os.getpid():
        try:
            META_PATH.unlink()
        except OSError:
            pass
    return rc


# ----------------------------------------------------------------------------- start / stop / status
def cmd_start(args):
    plans = _load_plans(args)
    if args.config_id not in plans:
        raise SystemExit(f"unknown --config-id {args.config_id!r}; 可用: {', '.join(plans)}")
    plan = plans[args.config_id]

    if not R.ENV_PATH or not R.ENV_PATH.exists():
        raise SystemExit(f"env file not found: {R.ENV_PATH}（用 --env-file 指定）")
    env = _read_env_file(R.ENV_PATH)
    master_key = env.get("LITELLM_MASTER_KEY", "")
    if not master_key:
        raise SystemExit(f"LITELLM_MASTER_KEY not found in {R.ENV_PATH}")

    gw_url = R.GATEWAY
    host, port = _host_port(gw_url)
    expect_groups = sorted({m["model_name"] for m in plan["model_list"]})
    STATE_DIR.mkdir(parents=True, exist_ok=True)

    # 渲染配置（不改动 config.yaml）
    cfg_path = (STATE_DIR / f"{plan['id']}.yaml").resolve()
    cfg_path.write_text(R.render_config(plan), encoding="utf-8")

    meta = _read_meta()
    if _port_open(host, port):
        if meta and meta.get("config_id") == plan["id"] and _pid_alive(meta.get("daemon_pid")):
            ok, why = _check_ready(gw_url, master_key, expect_groups, timeout=args.timeout)
            if ok:
                print(f"gateway already running: config={plan['id']} {gw_url} (pid={meta.get('gateway_pid')})")
                return 0
            raise SystemExit(f"gateway for {plan['id']} is starting but not ready: {why}; 稍后用 status 查看，或 stop 后重试")
        raise SystemExit(f"端口 {host}:{port} 已被占用（当前独立网关配置={meta.get('config_id') if meta else '未知/非 gateway_ctl 启动'}）；先执行 gateway_ctl.py stop")

    if meta and _pid_alive(meta.get("daemon_pid")):
        raise SystemExit(f"已有守护进程在运行（pid={meta.get('daemon_pid')}, config={meta.get('config_id')}）但端口未监听；先 stop 再 start")

    exe = R._default_gateway_bin()
    if not exe or not Path(exe).exists():
        raise SystemExit(f"litellm executable not found: {exe}（先运行 local_env.py setup 或用 --gateway-bin 指定）")

    DAEMON_LOG.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(DAEMON_LOG, "a", encoding="utf-8")
    cmd = [
        sys.executable, str(Path(__file__).resolve()), "_serve",
        "--config-file", str(cfg_path),
        "--config-id", plan["id"],
        "--env-file", str(R.ENV_PATH),
        "--gateway-bin", str(exe),
        "--host", host,
        "--port", str(port),
        "--gateway-url", gw_url,
        "--state-dir", str(STATE_DIR),
        "--gw-log", str(GW_LOG),
    ]
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log_fh, stderr=subprocess.STDOUT, **kw)
    log_fh.close()

    deadline = time.time() + args.timeout
    last = ""
    while time.time() < deadline:
        if not _pid_alive(proc.pid):
            raise SystemExit(f"守护进程启动失败（rc={proc.poll()}）；见 {DAEMON_LOG}\n{_tail(DAEMON_LOG)}")
        st, _ = _http_json(gw_url + "/health/liveliness", timeout=3)
        if st == 200:
            st2, body = _http_json(gw_url + "/v1/models", key=master_key, timeout=5)
            if st2 == 200:
                ids = {m.get("id") for m in (body.get("data") or []) if isinstance(m, dict)}
                if set(expect_groups) <= ids:
                    meta2 = _read_meta()
                    print(f"gateway ready: config={plan['id']} {gw_url} (litellm pid={meta2.get('gateway_pid')}, daemon pid={meta2.get('daemon_pid')})")
                    print(f"config: {cfg_path}")
                    print(f"log   : {GW_LOG}")
                    print(f"next  : .venv/Scripts/python run_unified_eval.py --mode mock --gateway-backend process --configs {plan['id']} --reuse-gateway")
                    return 0
                last = f"models missing: {sorted(set(expect_groups) - ids)}"
            else:
                last = f"/v1/models status={st2}"
        else:
            last = f"health status={st}"
        time.sleep(1.0)

    # 超时：清理刚起的守护进程树
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=30)
    else:
        proc.terminate()
    try:
        META_PATH.unlink()
    except OSError:
        pass
    raise SystemExit(f"gateway not ready in {args.timeout}s ({last}); 见 {GW_LOG}\n{_tail(GW_LOG)}")


def cmd_stop(args):
    meta = _read_meta()
    dpid = meta.get("daemon_pid")
    if not dpid:
        print("stop: 没有找到由 gateway_ctl 启动的网关（meta.json 不存在）")
        return 0
    if _pid_alive(dpid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(dpid), "/T", "/F"], capture_output=True, timeout=30)
        else:
            try:
                os.killpg(os.getpgid(int(dpid)), 15)
            except Exception:
                pass
        deadline = time.time() + 15
        while time.time() < deadline and _pid_alive(dpid):
            time.sleep(0.3)
    try:
        META_PATH.unlink()
    except OSError:
        pass
    print(f"gateway stopped (daemon pid={dpid}, config={meta.get('config_id')})")
    return 0


def cmd_status(args):
    meta = _read_meta()
    if not meta:
        print("no gateway started by gateway_ctl (meta.json missing)")
        return 1
    alive = _pid_alive(meta.get("daemon_pid"))
    gw_url = meta.get("gateway") or _gateway_url(args)
    st, _ = _http_json(gw_url + "/health/liveliness", timeout=3)
    env_file = Path(meta.get("env_file")) if meta.get("env_file") else (
        Path(args.env_file) if args.env_file else default_env_file(default_config()))
    key = _read_env_file(env_file).get("LITELLM_MASTER_KEY", "")
    n_models = None
    if st == 200:
        st2, body = _http_json(gw_url + "/v1/models", key=key, timeout=5)
        if st2 == 200:
            n_models = len({m.get("id") for m in (body.get("data") or []) if isinstance(m, dict)})
    print(f"config_id     : {meta.get('config_id')}")
    print(f"config_path   : {meta.get('config_path')}")
    print(f"gateway       : {gw_url}  health={'OK' if st == 200 else 'DOWN'}  models={n_models}")
    print(f"daemon pid    : {meta.get('daemon_pid')} ({'alive' if alive else 'dead'})")
    print(f"litellm pid   : {meta.get('gateway_pid')}")
    print(f"started       : {meta.get('started')}")
    print(f"gateway log   : {meta.get('gateway_log')}")
    print(f"daemon log    : {DAEMON_LOG}")
    return 0 if (alive and st == 200) else 1


# ----------------------------------------------------------------------------- cli
def _add_common(p):
    p.add_argument("--testset", default=str(default_testset()))
    p.add_argument("--out-dir", default=str(EVAL_HOME))
    p.add_argument("--env-file", default="", help="网关 env 文件（含 LITELLM_MASTER_KEY），默认同 config 目录/litellm.env")
    p.add_argument("--gateway", default="", help="网关地址，默认 http://127.0.0.1:4000 或 $LITELLM_GATEWAY")
    p.add_argument("--gateway-bin", default="", help="litellm 可执行文件（默认 .venv 或 PATH）")
    p.add_argument("--mock-port", type=int, default=int(os.environ.get("LITELLM_MOCK_PORT", "4120")))
    p.add_argument("--mock-host", default=os.environ.get("LITELLM_MOCK_HOST", "127.0.0.1"))


def main():
    ap = argparse.ArgumentParser(description="独立管理 mock 评测用的 LiteLLM 网关（start/stop/status）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser("start", help="按评测配置启动独立网关（后台守护，关闭窗口不退出）")
    p_start.add_argument("--config-id", required=True, help="配置 id: single,shuffle,least_busy,latency,cost,type_route,fallback,complexity")
    p_start.add_argument("--timeout", type=int, default=180)
    _add_common(p_start)

    p_stop = sub.add_parser("stop", help="停止独立网关（结束守护进程及 litellm 进程树）")
    p_stop.add_argument("--env-file", default="")

    p_status = sub.add_parser("status", help="查看独立网关状态")
    _add_common(p_status)

    p_serve = sub.add_parser("_serve")
    p_serve.add_argument("--config-file", required=True)
    p_serve.add_argument("--config-id", required=True)
    p_serve.add_argument("--env-file", required=True)
    p_serve.add_argument("--gateway-bin", required=True)
    p_serve.add_argument("--host", required=True)
    p_serve.add_argument("--port", required=True)
    p_serve.add_argument("--gateway-url", required=True)
    p_serve.add_argument("--state-dir", required=True)
    p_serve.add_argument("--gw-log", required=True)

    args = ap.parse_args()
    if args.cmd == "start":
        return cmd_start(args)
    if args.cmd == "stop":
        return cmd_stop(args)
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "_serve":
        return cmd_serve(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
