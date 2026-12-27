"""路径与地址解析：不写死本机绝对路径，整个 testsets/ 复制到任意目录即可运行。

解析顺序统一为：CLI 参数 > 环境变量 > 脚本目录相对位置。

默认目录约定（全部相对脚本所在目录 HERE）：
  unified/routing_eval.jsonl   统一测试集（随目录分发，offline 模式开箱即用）
  unified/manifest.json        计数 / sha256
  reports/                     评测报告输出
  mock_hits.jsonl              mock 落点记录
  data/                        可选：原始基准（raw/、extracted/、samples/），build 脚本用
  config.yaml / litellm.env    可选：网关配置（mock 模式用；也可用 --config/--env 或环境变量指向别处）
  configs/                     按评测配置 id 渲染的网关 yaml（每个配置一个文件）

环境变量（均可不设）：
  LITELLM_EVAL_HOME     运行输出根，默认脚本目录
  ROUTING_BENCH_DATA    原始基准数据根，默认 <HERE>/data
  ROUTING_BENCH_SAMPLES 12-25 抽样 jsonl 目录，默认 <ROUTING_BENCH_DATA>/samples
  UNIFIED_OUT           build_unified_testset.py 输出目录，默认 <HERE>/unified
  UNIFIED_TESTSET       统一测试集文件路径
  LITELLM_DATA_DIR      网关数据目录（读 config.yaml / litellm.env）
  LITELLM_CONFIG_PATH   网关 config.yaml
  LITELLM_ENV_FILE      网关 env 文件（含 LITELLM_MASTER_KEY）
  LITELLM_CONFIG_DIR    按配置渲染的 yaml 目录，默认 <EVAL_HOME>/configs
  LITELLM_GATEWAY       网关地址，默认 http://127.0.0.1:4000
  LITELLM_GATEWAY_BIN   litellm 可执行文件，默认 <HERE>/.venv/.../litellm(.exe) 或 PATH
  LITELLM_MOCK_PORT     mock 上游端口，默认 4120
  LITELLM_MOCK_HOST     网关访问 mock 上游的地址，默认 127.0.0.1
"""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent


def env_path(name: str):
    v = os.environ.get(name, "").strip()
    return Path(v).expanduser().resolve() if v else None


def pick(cands):
    """返回第一个存在的候选路径；都不存在时返回第一个非空候选。"""
    cands = [Path(c) for c in cands if c]
    for c in cands:
        if c.exists():
            return c
    return cands[0] if cands else None


EVAL_HOME = env_path("LITELLM_EVAL_HOME") or HERE
CONFIGS_DIR = env_path("LITELLM_CONFIG_DIR") or (EVAL_HOME / "configs")
CONFIGS_DIR = env_path("LITELLM_CONFIG_DIR") or (EVAL_HOME / "configs")
CONFIGS_DIR = env_path("LITELLM_CONFIG_DIR") or (EVAL_HOME / "configs")
DATA_DIR = env_path("LITELLM_DATA_DIR")
BENCH_DATA = env_path("ROUTING_BENCH_DATA") or (HERE / "data")


def default_samples(data_root=None):
    return env_path("ROUTING_BENCH_SAMPLES") or ((data_root or BENCH_DATA) / "samples")


def default_unified_out():
    return env_path("UNIFIED_OUT") or (HERE / "unified")


def default_testset():
    return pick([
        env_path("UNIFIED_TESTSET"),
        EVAL_HOME / "unified" / "routing_eval.jsonl",
        EVAL_HOME / "routing_eval.jsonl",
        HERE / "unified" / "routing_eval.jsonl",
        HERE / "routing_eval.jsonl",
    ])


def default_config():
    return pick([
        env_path("LITELLM_CONFIG_PATH"),
        (DATA_DIR / "config.yaml") if DATA_DIR else None,
        HERE / "config.yaml",
        HERE.parent / "config.yaml",
        Path.cwd() / "config.yaml",
    ])


def default_env_file(config_path=None):
    return pick([
        env_path("LITELLM_ENV_FILE"),
        (DATA_DIR / "litellm.env") if DATA_DIR else None,
        (Path(config_path).parent / "litellm.env") if config_path else None,
        HERE / "litellm.env",
    ])

