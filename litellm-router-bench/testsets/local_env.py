"""本机 pip 运行辅助脚本：准备 venv + litellm[proxy] + 便携 PostgreSQL，并管理独立 PG。

全部落在本目录内，不改系统环境：
  .venv/                 Python venv（litellm[proxy]==1.115.1 + prisma）
  .runtime/pg/           便携 PostgreSQL 16.15 二进制（解压自 Maven 上 zonky embedded-postgres 包）
  .runtime/pgdata/       本脚本初始化的数据目录
  .runtime/pg.log        PostgreSQL 日志
  .runtime/download/     下载缓存
  config.yaml            网关基础配置（评测不改动它；各配置写到 configs/<配置>.yaml）
  litellm.env            本地网关环境变量（LITELLM_MASTER_KEY / DATABASE_URL，勿提交）

用法：
  python local_env.py setup       # 一次完成：venv + 依赖 + prisma generate + PG 下载/初始化/启动 + 建库 + 写默认配置
  python local_env.py start-pg    # 启动便携 PG（127.0.0.1:55432）
  python local_env.py stop-pg     # 停止便携 PG
  python local_env.py status      # 查看组件状态

环境变量（可选）：
  LOCAL_PG_PORT        便携 PG 端口，默认 55432（5432/5433 可能被其他服务占用）
  LOCAL_PYPI           pip 索引，默认 https://mirrors.aliyun.com/pypi/simple/
  LOCAL_PG_JAR_URL     便携 PG jar 地址，默认阿里云 Maven 镜像上的 zonky 16.15.0
"""
import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = HERE / ".venv"
RUNTIME = HERE / ".runtime"
PG_DIR = RUNTIME / "pg"
PG_DATA = RUNTIME / "pgdata"
PG_LOG = RUNTIME / "pg.log"
DL_DIR = RUNTIME / "download"
CONFIG = HERE / "config.yaml"
ENV_FILE = HERE / "litellm.env"

LITELLM_SPEC = "litellm[proxy]==1.115.1"
PRISMA_SPEC = "prisma<1.0,>=0.11.0"
PG_PORT = int(os.environ.get("LOCAL_PG_PORT", "55432"))
PYPI = os.environ.get("LOCAL_PYPI", "https://mirrors.aliyun.com/pypi/simple/")
PG_JAR_URL = os.environ.get(
    "LOCAL_PG_JAR_URL",
    "https://maven.aliyun.com/repository/public/io/zonky/test/postgres/"
    "embedded-postgres-binaries-windows-amd64/16.15.0/"
    "embedded-postgres-binaries-windows-amd64-16.15.0.jar",
)

BASE_CONFIG = """# testsets/config.yaml — 本机 pip 运行时的网关基础配置（仅 mock，不含真实上游 Key）。
# 三个模型组 fast（luna）/ capable（sol）/ flagship（aster），外加 auto（complexity_router 虚拟路由，按难易在三个模型组间分流）。
# run_unified_eval.py --mode mock 不会改动本文件：各评测配置写到 configs/<配置>.yaml 并直接用于启动网关。
model_list:
  - model_name: fast
    litellm_params:
      model: openai/mock-gpt-6-luna
      api_base: http://127.0.0.1:{mock_port}/deploy/mock-gpt-6-luna/v1
      api_key: mock-key
      timeout: 30
    model_info:
      id: mock-gpt-6-luna
      input_cost_per_token: 1.0e-06
      output_cost_per_token: 2.0e-06
  - model_name: capable
    litellm_params:
      model: openai/mock-gpt-6.1-sol
      api_base: http://127.0.0.1:{mock_port}/deploy/mock-gpt-6.1-sol/v1
      api_key: mock-key
      timeout: 30
    model_info:
      id: mock-gpt-6.1-sol
      input_cost_per_token: 4.0e-06
      output_cost_per_token: 8.0e-06
  - model_name: flagship
    litellm_params:
      model: openai/mock-gpt-6.1-aster
      api_base: http://127.0.0.1:{mock_port}/deploy/mock-gpt-6.1-aster/v1
      api_key: mock-key
      timeout: 30
    model_info:
      id: mock-gpt-6.1-aster
      input_cost_per_token: 1.0e-05
      output_cost_per_token: 2.0e-05
  - model_name: auto
    litellm_params:
      model: auto_router/complexity_router
      complexity_router_config:
        classifier_type: heuristic
        tiers:
          SIMPLE: fast
          MEDIUM: fast
          COMPLEX: capable
          REASONING: flagship
        return_raw_model_name: true
      complexity_router_default_model: capable
router_settings:
  routing_strategy: simple-shuffle
  num_retries: 0
litellm_settings:
  drop_params: true
"""


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def venv_bin(name: str) -> Path:
    d = VENV / ("Scripts" if os.name == "nt" else "bin")
    for cand in (d / name, d / f"{name}.exe"):
        if cand.exists():
            return cand
    return d / (f"{name}.exe" if os.name == "nt" else name)


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    s = socket.socket()
    s.settimeout(1.5)
    try:
        s.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def run(cmd, env=None, check=True, timeout=1800):
    shown = " ".join(str(c) for c in cmd)
    print("+", shown if len(shown) <= 160 else shown[:157] + "...")
    p = subprocess.run([str(c) for c in cmd], env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if p.returncode != 0:
        tail = ((p.stdout or "") + "\n" + (p.stderr or ""))[-2000:]
        if check:
            raise SystemExit(f"command failed rc={p.returncode}:\n{tail}")
        print(tail)
    return p


# ----------------------------------------------------------------------------- venv / deps
def step_venv():
    if not venv_python().exists():
        run([sys.executable, "-m", "venv", VENV])
    py = str(venv_python())
    have = subprocess.run([py, "-c", "import litellm, prisma, yaml"], capture_output=True)
    if have.returncode != 0:
        run([py, "-m", "pip", "install", "--upgrade", "pip", "-i", PYPI, "-q"])
        run([py, "-m", "pip", "install", LITELLM_SPEC, PRISMA_SPEC, "-i", PYPI])
    # prisma client 生成（litellm 的 schema.prisma）；每次跑一次很快
    site = Path(subprocess.run([py, "-c", "import litellm, pathlib; print(pathlib.Path(litellm.__file__).parent)"],
                               capture_output=True, text=True, check=True).stdout.strip())
    schema = site / "proxy" / "schema.prisma"
    if not schema.exists():
        raise SystemExit(f"schema.prisma not found: {schema}")
    prisma_exe = venv_bin("prisma")
    env = dict(os.environ)
    env["PATH"] = str(prisma_exe.parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONUTF8"] = "1"  # Windows 默认 GBK 时 prisma 生成器写 schema.prisma 会报 UnicodeEncodeError
    run([prisma_exe, "generate", "--schema", schema], env=env, check=False)


# ----------------------------------------------------------------------------- portable pg
def step_pg_install():
    exe = "postgres.exe" if os.name == "nt" else "postgres"
    if (PG_DIR / "bin" / exe).exists():
        return
    DL_DIR.mkdir(parents=True, exist_ok=True)
    jar = DL_DIR / "embedded-postgres-binaries-windows-amd64-16.15.0.jar"
    if not jar.exists():
        print(f"downloading {PG_JAR_URL}")
        urllib.request.urlretrieve(PG_JAR_URL, jar)
    PG_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(jar) as z:
        inner = next(n for n in z.namelist() if n.endswith(".txz"))
        data = z.read(inner)
    import io
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:xz") as tf:
        try:
            tf.extractall(PG_DIR, filter="data")
        except TypeError:
            tf.extractall(PG_DIR)
    print(f"portable PostgreSQL extracted to {PG_DIR}")


def _pg_exe(name: str) -> Path:
    suffix = ".exe" if os.name == "nt" else ""
    return PG_DIR / "bin" / f"{name}{suffix}"


def step_pg_init():
    if (PG_DATA / "PG_VERSION").exists():
        return
    RUNTIME.mkdir(parents=True, exist_ok=True)
    run([_pg_exe("initdb"), "-D", str(PG_DATA), "-U", "litellm", "-E", "UTF8",
         "--auth=trust", "--locale=C", "-L", str(PG_DIR / "share")])


def _pg_ready() -> bool:
    """实际连接一次 PG，确认已结束启动/WAL 恢复并可接受连接。"""
    py = venv_python()
    if not py.exists():
        return port_open(PG_PORT)
    code = (
        "import psycopg\n"
        f"psycopg.connect('host=127.0.0.1 port={PG_PORT} user=litellm dbname=postgres', connect_timeout=2).close()\n"
    )
    return subprocess.run([str(py), "-c", code], capture_output=True, timeout=15).returncode == 0


def step_pg_start():
    if port_open(PG_PORT):
        print(f"PostgreSQL already listening on 127.0.0.1:{PG_PORT}")
        return
    step_pg_init()
    # 用 pg_ctl start（它会处理管理员权限降权；直接跑 postgres.exe 在管理员 cmd 下会被拒绝）。
    # CREATE_NO_WINDOW：给 pg_ctl 及其子进程一个隐藏控制台，避免 Windows 下另开空白 cmd 窗口；
    # 日志仍由 pg_ctl -l 写入 .runtime/pg.log。
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        [str(_pg_exe("pg_ctl")), "-D", str(PG_DATA), "-l", str(PG_LOG),
         "-o", f"-p {PG_PORT} -h 127.0.0.1", "start"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    deadline = time.time() + 30
    while time.time() < deadline:
        if port_open(PG_PORT):
            # 端口刚开时可能仍在 WAL 恢复/拒绝连接，用 psycopg 实际连一次确认可接受连接
            deadline2 = time.time() + 20
            while time.time() < deadline2:
                if _pg_ready():
                    print(f"PostgreSQL started on 127.0.0.1:{PG_PORT} (后台无窗口, log={PG_LOG})")
                    return
                time.sleep(0.5)
            break
        time.sleep(0.5)
    raise SystemExit(f"PostgreSQL failed to start; see {PG_LOG}")


def step_pg_stop():
    if not (PG_DATA / "postmaster.pid").exists():
        print("PostgreSQL not running")
        return
    subprocess.run([str(_pg_exe("pg_ctl")), "-D", str(PG_DATA), "stop", "-m", "fast"],
                   capture_output=True, timeout=60)
    print("PostgreSQL stopped")


def step_pg_create_db():
    """用 venv 里的 psycopg 建 litellm 库（便携包不含 psql/createdb）。"""
    code = (
        "import psycopg\n"
        f"conn = psycopg.connect('host=127.0.0.1 port={PG_PORT} user=litellm dbname=postgres', autocommit=True)\n"
        "cur = conn.cursor()\n"
        "cur.execute(\"SELECT 1 FROM pg_database WHERE datname='litellm'\")\n"
        "if not cur.fetchone():\n"
        "    cur.execute('CREATE DATABASE litellm')\n"
        "    print('database litellm created')\n"
        "else:\n"
        "    print('database litellm exists')\n"
    )
    run([venv_python(), "-c", code])


# ----------------------------------------------------------------------------- config/env
def step_config():
    if not CONFIG.exists():
        m = os.environ.get("LITELLM_MOCK_PORT", "4120")
        CONFIG.write_text(BASE_CONFIG.format(mock_port=m), encoding="utf-8", newline="\n")
        print(f"wrote {CONFIG}")
    if not ENV_FILE.exists():
        env = (
            "# testsets/litellm.env — 本机 pip 运行时生成的本地配置（仅 mock，不含真实上游 Key；勿提交）\n"
            f"LITELLM_MASTER_KEY=sk-{secrets.token_hex(24)}\n"
            f"LITELLM_SALT_KEY={secrets.token_hex(32)}\n"
            f"DATABASE_URL=postgresql://litellm:litellm@127.0.0.1:{PG_PORT}/litellm\n"
            "LITELLM_LOCAL_MODEL_COST_MAP=True\n"
        )
        ENV_FILE.write_text(env, encoding="utf-8", newline="\n")
        print(f"wrote {ENV_FILE}")


def step_status():
    py = venv_python()
    ver = "missing"
    if py.exists():
        p = subprocess.run([str(py), "-c", "import importlib.metadata as m; print(m.version('litellm'))"],
                           capture_output=True, text=True)
        ver = p.stdout.strip() or p.stderr.strip()[:80]
    print(f"venv python     : {py} ({'exists' if py.exists() else 'missing'})")
    print(f"litellm version : {ver}")
    print(f"portable pg     : {_pg_exe('postgres')} ({'exists' if _pg_exe('postgres').exists() else 'missing'})")
    print(f"pg data         : {PG_DATA} ({'initialized' if (PG_DATA / 'PG_VERSION').exists() else 'missing'})")
    print(f"pg listening    : {port_open(PG_PORT)} (127.0.0.1:{PG_PORT})")
    print(f"config.yaml     : {'exists' if CONFIG.exists() else 'missing'}")
    print(f"litellm.env     : {'exists' if ENV_FILE.exists() else 'missing'}")


def cmd_setup(args):
    step_venv()
    step_pg_install()
    step_pg_init()
    step_pg_start()
    step_pg_create_db()
    step_config()
    step_status()
    print("\n下一步：.venv/Scripts/python run_unified_eval.py --mode mock --gateway-backend process   (POSIX 用 .venv/bin/python)")


def main():
    ap = argparse.ArgumentParser(description="本机 pip 运行环境准备（litellm + 便携 PostgreSQL）")
    ap.add_argument("action", choices=["setup", "start-pg", "stop-pg", "status"])
    args = ap.parse_args()
    if args.action == "setup":
        cmd_setup(args)
    elif args.action == "start-pg":
        step_pg_start()
    elif args.action == "stop-pg":
        step_pg_stop()
    else:
        step_status()


if __name__ == "__main__":
    main()
