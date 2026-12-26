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
| `nodocker_env.py` | 无 Docker 环境准备：创建 `.venv` 装 `litellm[proxy]`、下载便携 PostgreSQL、初始化/启停 DB（`setup`/`start-pg`/`stop-pg`/`status`） |
| `config.yaml` | 无 Docker 运行时的网关基础配置（仅 mock；运行器评测时备份/替换/恢复） |
| `litellm.env.example` | 本地 env 样例（复制为 `litellm.env`；含 `LITELLM_MASTER_KEY`/`DATABASE_URL`） |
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
  config.yaml / litellm.env     网关配置（mock 模式需要；无 Docker 模式下由 nodocker_env.py 生成，同目录）
  backup/                       可选：配置自动备份
  gateway.log                   process 模式网关进程日志（运行生成）
  .venv/ .runtime/              无 Docker 运行时（不入库）：venv 依赖、便携 PG 二进制与数据目录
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

无 Docker（pip litellm + 便携 PostgreSQL，不依赖 Docker Desktop）：

```bash
python nodocker_env.py setup                 # 一次准备：.venv + litellm[proxy] + 便携 PG + 建库 + 生成 config.yaml/litellm.env
.venv/Scripts/python run_unified_eval.py --mode offline
.venv/Scripts/python run_unified_eval.py --mode mock --gateway-backend process --concurrency 8
# POSIX 用 .venv/bin/python；便携 PG 用 python nodocker_env.py start-pg|stop-pg|status 管理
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
| `LITELLM_GATEWAY_BACKEND` | `docker` | `docker`=重启容器；`process`=本机拉起 litellm 进程（无 Docker） |
| `LITELLM_GATEWAY_BIN` | `<脚本目录>/.venv/.../litellm(.exe)` 或 PATH | process 模式的 litellm 可执行文件 |
| `LITELLM_CONTAINER` | `litellm` | 网关容器名（仅 docker 模式） |
| `LITELLM_MOCK_PORT` | `4120` | mock 上游端口 |
| `LITELLM_MOCK_HOST` | docker: `host.docker.internal`；process: `127.0.0.1` | 网关访问 mock 上游的地址 |
| `ROUTING_BENCH_DATA` / `ROUTING_BENCH_SAMPLES` / `UNIFIED_OUT` | `<脚本目录>/data` 等 | 仅 `build_unified_testset.py` 使用 |

命令行参数以 `--help` 为准；`mock_upstream.py` 支持 `--port --host --testset --hits`。

## 无 Docker（pip）模式说明

- 实测事实（2026-12-26）：PyPI 上 litellm 最新为 **1.115.1**，不存在 `1.134.7`；本目录 venv 固定安装 `litellm[proxy]==1.115.1`（此前 Docker 镜像内为 1.115.0）。
- 1.115.1 代理设置 `DATABASE_URL` 时仍要求 `prisma` 包和 `prisma generate`，否则启动报 `prisma CLI is neither on PATH...` 或 `Unable to find Prisma binaries`；`nodocker_env.py` 已包含该步骤。
- 现有 Docker 的 `litellm_db` 未发布宿主端口（`PortBindings={}`），宿主无法直连，**不能共用**；改用独立便携 PostgreSQL 16.15（Eclipse/zonly 的 Windows 二进制，来自阿里云 Maven 镜像），监听 `127.0.0.1:55432`（5433 被 `com.docker.backend` 占用）。
- 运行器在 `--gateway-backend process` 下不再执行 `docker restart`，而是用 `--gateway-bin` 指向的 litellm 按 `--config` 拉起/重启进程，env 取自 `--env-file`，日志写 `<out-dir>/gateway.log`；结束时恢复 `config.yaml` 并做健康校验，随后停止网关进程（`--keep-gateway` 可保留）。
- `litellm.env` 中 `LITELLM_LOCAL_MODEL_COST_MAP=True` 让启动不访问 GitHub 价格表（否则每次重启多等 30~60s）。
- 实跑结果（全量 8 配置 + 并发阶梯，324 条，0 错误）：与 Docker 版关键指标一致 —— single 59.6%、type_route 76.3%、fallback 55.5%、complexity 56.2%、并发 1 时 RPS 21.7。

## 说明

- mock 期间网关临时切到 mock 模型组，结束后（含异常）自动恢复配置并重启校验；每次备份在 `<backup-dir>/eval-<ts>/`。
- 报告默认写到 `<out-dir>/reports/unified_<ts>.{md,json}`；样例报告见 `ai-learning` 仓库 `litellm-router-bench/reports/sample_unified_20261226-151702.md`（Docker）与 `sample_unified_nodocker_20261226-162713.md`（无 Docker）。
- 质量指标均为模拟口径（`mode=mock, simulated_quality=true`），不代表真实模型能力；T01~T10 机制回归不在本目录，仍在 `run_bench.py`。
- 统一测试集文件固定 LF 换行，`manifest.json` 的 `bytes`/`sha256` 与文件逐字节一致。
