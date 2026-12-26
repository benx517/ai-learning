# testsets —— 统一路由测试集与 mock 评测

配套文档：
- 设计/口径依据：`../../docs/统一路由测试集与评测方案.md`
- 可照做的实施指南：`../../docs/统一路由测试集与评测实施指南.md`

> 本目录自包含、可整体复制到任意路径使用：脚本不含硬编码绝对路径，解析顺序为 **CLI 参数 > 环境变量 > 脚本目录相对位置**（见 `paths.py`）。

## 文件

| 文件 | 作用 |
|---|---|
| `build_unified_testset.py` | 把 4 个基准的既有抽样合并为 `unified/routing_eval.jsonl`（324 条）+ `manifest.json`；需要 pandas/numpy/pyarrow 与原始基准数据 |
| `mock_upstream.py` | mock 上游（默认 :4120，标准库）：按 `ref_matrix` 逐样本/逐部署模拟对错，支持 delay/fail/usage 注入 |
| `graders.py` | 判分器（mcq_letter / numeric / exact / math_expr） |
| `run_unified_eval.py` | 评测运行器：`--mode offline`（274 条矩阵回放）或 `--mode mock`（复用现有 LiteLLM 网关，自动备份/切换/恢复配置，8 配置 + 并发阶梯 + 报告） |
| `paths.py` | 路径解析（默认相对脚本目录，可用环境变量或 CLI 覆盖） |
| `unified/routing_eval.jsonl` | 统一测试集（324 行，~0.82MB；274 有矩阵、140 有 GT、50 RouterArena 占位） |
| `unified/manifest.json` | 计数、sha256、构建统计 |

## 默认目录布局

```
testsets/
  *.py
  unified/routing_eval.jsonl   默认测试集（随目录分发，offline 开箱即用）
  unified/manifest.json
  reports/                     报告输出（运行生成）
  mock_hits.jsonl               mock 落点记录（运行生成）
  mock_upstream.log             mock 日志（运行生成）
  data/                         可选：原始基准 raw/ extracted/ samples/（仅重建测试集需要）
  config.yaml / litellm.env     可选：网关配置（仅 mock 模式需要）
  backup/                       可选：配置自动备份
```

## 快速使用

offline（不碰网关，零配置）：

```bash
python run_unified_eval.py --mode offline
# 报告写到 ./reports/unified_<ts>.{md,json}
```

mock（复用现有 LiteLLM 网关，默认 `http://127.0.0.1:4000` / 容器 `litellm`）：

```bash
# 方式 1：把网关的 config.yaml 与 litellm.env 放到本目录（或 --config/--env-file 指定）
python run_unified_eval.py --mode mock --concurrency 8

# 方式 2：网关配置在别处，用环境变量指向其目录（其下需有 config.yaml 与 litellm.env）
LITELLM_DATA_DIR=<网关配置目录> python run_unified_eval.py --mode mock --concurrency 8

# 方式 3：显式参数（全部路径/地址均可覆盖）
python run_unified_eval.py --mode mock \
  --config <config.yaml> --env-file <litellm.env> --backup-dir <backup目录> --out-dir <输出目录> \
  --gateway http://127.0.0.1:4000 --container litellm --mock-port 4120 --mock-host host.docker.internal
```

重建统一测试集（可选，需要原始基准数据与 pandas/numpy/pyarrow）：

```bash
ROUTING_BENCH_DATA=<含 raw/ extracted/ samples/ 的目录> python build_unified_testset.py
# 默认写出到 ./unified/；也可用 --data-root --samples --out 或 UNIFIED_OUT 覆盖
```

## 可覆盖的环境变量

| 变量 | 默认 | 用途 |
|---|---|---|
| `LITELLM_EVAL_HOME` | 脚本目录 | 输出根（`reports/`、`mock_hits.jsonl`、`mock_upstream.log`） |
| `UNIFIED_TESTSET` | `<脚本目录>/unified/routing_eval.jsonl` | 统一测试集路径 |
| `LITELLM_DATA_DIR` | 无 | 网关数据目录（其下 `config.yaml`、`litellm.env`、`backup/`） |
| `LITELLM_CONFIG_PATH` / `LITELLM_ENV_FILE` / `LITELLM_BACKUP_DIR` | 见 `paths.py` | 单独指定网关配置 / env / 备份目录 |
| `LITELLM_GATEWAY` | `http://127.0.0.1:4000` | 网关地址 |
| `LITELLM_CONTAINER` | `litellm` | 网关容器名 |
| `LITELLM_MOCK_PORT` | `4120` | mock 上游端口 |
| `LITELLM_MOCK_HOST` | `host.docker.internal` | 网关容器访问宿主的地址 |
| `ROUTING_BENCH_DATA` / `ROUTING_BENCH_SAMPLES` / `UNIFIED_OUT` | `<脚本目录>/data` 等 | 仅 `build_unified_testset.py` 使用 |

命令行参数以 `--help` 为准；`mock_upstream.py` 支持 `--port --host --testset --hits`。

## 说明

- mock 期间网关临时切到 mock 模型组，结束后（含异常）自动恢复配置并重启校验；每次备份在 `<backup-dir>/eval-<ts>/`。
- 报告默认写到 `<out-dir>/reports/unified_<ts>.{md,json}`；样例报告见 `ai-learning` 仓库 `litellm-router-bench/reports/sample_unified_20261226-151702.md`。
- 质量指标均为模拟口径（`mode=mock, simulated_quality=true`），不代表真实模型能力；T01~T10 机制回归不在本目录，仍在 `run_bench.py`。
- 统一测试集文件固定 LF 换行，`manifest.json` 的 `bytes`/`sha256` 与文件逐字节一致。
