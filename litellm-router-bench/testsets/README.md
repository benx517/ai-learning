# testsets —— 统一路由测试集与 mock 评测

配套文档：
- 设计/口径依据：`../../docs/统一路由测试集与评测方案.md`
- 可照做的实施指南：`../../docs/统一路由测试集与评测实施指南.md`

> 本目录自包含、可整体复制到任意路径使用：脚本不含硬编码绝对路径，解析顺序为 **CLI 参数 > 环境变量 > 脚本目录相对位置**（见 `paths.py`）。

## 文件

| 文件 | 作用 |
|---|---|
| `build_unified_testset.py` | 把 4 个基准的既有抽样合并为 `unified/routing_eval.jsonl`（324 条，v1）+ `manifest.json`；需要 pandas/numpy/pyarrow 与原始基准数据 |
| `build_unified_v2.py` | 从原始基准重新抽样 `统一测试集 v2`（300 条，全部带 `ref_matrix`；7 类型 × 3 难度 × GT/开放式配额；每个来源显式选 cheap/mid/flagship 三列写入 `ref_matrix.deployment_cols`），内置配额/去重/矩阵/部署列验收 |
| `deployments.py` | 部署注册表：3 个命名 mock 部署（`mock-gpt-6-luna` / `mock-gpt-6.1-sol` / `mock-gpt-6.1-aster`）及其 v1 回退列、价格倍数、延迟注入；v2 样本按 `deployment_cols` 取列 |
| `mock_upstream.py` | mock 上游（默认 :4120，标准库）：按 `ref_matrix` 逐样本/逐部署模拟对错，支持 delay/fail/usage 注入 |
| `graders.py` | 判分器（mcq_letter / numeric / exact / math_expr） |
| `run_unified_eval.py` | 评测运行器：`--mode offline`（274 条矩阵回放）或 `--mode mock`（复用现有 LiteLLM 网关，自动备份/切换/恢复配置，8 配置 + 并发阶梯 + 报告）；加 `--reuse-gateway` 可复用单独启动的网关 |
| `gateway_ctl.py` | 独立网关管理（process 模式）：`start --config-id <id>` 按评测配置后台启动网关、`status`、`stop`；启动一次可反复用 `--reuse-gateway` 跑同一配置 |
| `paths.py` | 路径解析（默认相对脚本目录，可用环境变量或 CLI 覆盖） |
| `nodocker_env.py` | 无 Docker 环境准备：创建 `.venv` 装 `litellm[proxy]`、下载便携 PostgreSQL、初始化/启停 DB（`setup`/`start-pg`/`stop-pg`/`status`） |
| `config.yaml` | 无 Docker 运行时的网关基础配置：三个模型组 `fast`（mock-gpt-6-luna）、`capable`（mock-gpt-6.1-sol）、`auto`（complexity_router）；运行器评测时备份/替换/恢复 |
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
  .gateway/                     独立网关状态（gateway_ctl.py 生成，不入库）：渲染配置、meta.json、daemon.log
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

独立启动网关后反复评测（同一配置不用每次重启，推荐反复调试/抽样时用）：

```bash
# 1) 单独起网关（按 single 配置渲染到 .gateway/single.yaml，后台运行，关闭窗口不退出）
.venv/Scripts/python gateway_ctl.py start --config-id single

# 2) 复用已运行网关跑评测：不备份/不切配置/不重启/不停网关，mock 上游仍自动拉起并清理
.venv/Scripts/python run_unified_eval.py --mode mock --gateway-backend process --configs single --reuse-gateway --limit 12 --no-ladder
# 可反复执行；每次只需几秒

.venv/Scripts/python gateway_ctl.py status     # 查看状态（配置、端口、模型数、进程）
.venv/Scripts/python gateway_ctl.py stop       # 停止守护进程及 litellm 进程树
```

- `--reuse-gateway` 一次只能测一个配置（`--configs <id>`），且网关当前配置必须是该 id（读取 `.gateway/meta.json` 校验，不匹配会提示先 stop 再 start）。
- 支持 `single,shuffle,least_busy,latency,cost,type_route,fallback,complexity`；切换配置需 `stop` 后重新 `start --config-id <id>`。
- `--reuse-gateway` 不改 `config.yaml`、不产生 `backup/`，网关保持运行；`start` 会检查 `litellm.env` 的 `LITELLM_MASTER_KEY`，litellm 可执行文件默认 `.venv/Scripts/litellm.exe`（可用 `--gateway-bin`、`--env-file`、`--gateway`、`--mock-port` 等覆盖）。

重建统一测试集（可选，需要原始基准数据与 pandas/numpy/pyarrow）：

```bash
ROUTING_BENCH_DATA=<含 raw/ extracted/ samples/ 的目录> python build_unified_testset.py
# 默认写出到 ./unified/；也可用 --data-root --samples --out 或 UNIFIED_OUT 覆盖
```

### 统一测试集 v2（300 条 A 层回放核心，全部带矩阵）

```bash
python build_unified_v2.py --data-root <含 raw/ extracted/ 的目录> \
  --out <输出目录>/unified_v2 --v1-testset <v1 routing_eval.jsonl>
# 默认写出到 ./unified_v2/；脚本内置 12 项验收（配额/难度/来源/答案/矩阵/部署列/去重/v1 重叠），输出 PASS/FAIL
```

- 来源：RouterBench 125（gsm8k 25 / mmlu 40 / hellaswag 40 / mtbench 20）+ LLMRouterBench 175（math500 20 / bbh 40 / gpqa 15 / emorynlp 40 / arenahard 20 / arenahard_math 5 / arenahard_creative_writing 5 / tau2 30）；不含 RouterEval（无 costs）与 RouterArena（无矩阵）。
- 答案形态：有标准答案 220 / 开放式 80；难度 easy/medium/hard 各 100（每个源数据集内按模型池平均通过率三等分，`taxonomy.difficulty_method = matrix_pass_tercile`）。类型 × 难度 × 答案形态的完整配额网格见 `manifest.json` 的 `quota_grid`。
- 难度与部署列的口径：每个来源显式选 cheap/mid/flagship 三列（见下表），写入每行 `ref_matrix.deployment_cols`；全量模型池仍保留在 `ref_matrix.models` 用于难度计算。v1 样本无该字段时自动退回 `ref_col` 0/3/9。

| 来源 | luna（cheap） | sol（mid） | aster（flagship） |
|---|---|---|---|
| RouterBench（gsm8k / mmlu / hellaswag / mtbench） | `gpt-3.5-turbo-1106` | `claude-v2` | `gpt-4-1106-preview` |
| LLM 小模型组（math500 / bbh / emorynlp） | `Llama-3.1-8B-Instruct` | `Qwen3-8B` | `DeepSeek-R1-0528-Qwen3-8B` |
| LLM 混合组（gpqa / arenahard / arenahard_math / arenahard_creative_writing） | `Llama-3.1-8B-Instruct` | `Qwen3-8B` | `gpt-5` |
| LLM tau2（tool） | `gemini-2.5-flash` | `deepseek-v3.1-terminus` | `gpt-5` |

v2 实跑结果（300 条，`--mode all --gateway-backend process --concurrency 8`，10m58s，0 错误，Link 100%）：single 60.6%（luna 46.3 / sol 59.3 / aster 76.0）、shuffle 60.3%、least_busy 59.3%、latency 46.0%、cost 46.3%、type_route 76.3%（aster 260 / sol 40）、fallback 46.3%（全 luna）、complexity 52.3%（luna 213 / sol 87）；离线 Random 58.3% / Best-Single(aster) 73.1% / Type-Best(in) 73.4% / LOO 73.4% / Oracle 78.6%（二值口径 Oracle 81.3%）。难度档二值准确率（luna/sol/aster）：easy 75/86/97、medium 52/64/86、hard 12/28/45。

## 部署设计与模型组

评测固定使用 **3 个命名 mock 部署**（定义在 `deployments.py`），每个部署读取样本 `ref_matrix` 的对应列（v2 取 `ref_matrix.deployment_cols[部署 id]`；v1 退回下表 `ref_col`），用于离线回放与 mock 上游模拟对错：

| 部署标识（模型名） | 定位 | ref_matrix 列（v1 回退，0 起） | 虚拟价格倍数 | latency 注入延迟 |
|---|---|---|---|---|
| `mock-gpt-6-luna` | fast（低价快速档） | 0 | 1x | 5ms |
| `mock-gpt-6.1-sol` | capable（中价能力档） | 3 | 4x | 80ms |
| `mock-gpt-6.1-aster` | flagship（高价旗舰档） | 9 | 10x | 250ms |

`complexity` 配置按官方 auto_router 形态使用三个模型组：

- `fast`：挂 1 个部署 `openai/mock-gpt-6-luna`
- `capable`：挂 1 个部署 `openai/mock-gpt-6.1-sol`
- `auto`：挂 1 个 `auto_router/complexity_router`，`classifier_type: heuristic`，`SIMPLE/MEDIUM → fast`、`COMPLEX/REASONING → capable`、`complexity_router_default_model: capable`

其他配置的模型组：`single` 为 `single-luna / single-sol / single-aster` 三个单部署组；`shuffle / least_busy / latency / cost` 为 `mock-pool`（挂 3 个部署）；`type_route` 为 7 个 `route-<type>` 组；`fallback` 为 `sol-primary`（固定 429）→ `luna-backup`。报告与日志统一用部署标识（如 `mock-gpt-6-luna`）表示落点。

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
- 网关首次启动/每次重启约需 80~90s：主要耗在 `prisma migrate deploy`、请求日志索引检查与模块导入；运行器已打印 `[cfg ...] gateway launching ... waiting ready` 与 `[restore] ... (~80-90s)` 进度，等待 `ready=True` 即可，`wait_gateway` 超时 180s。`finally` 恢复阶段会屏蔽二次 Ctrl+C/SIGBREAK，避免恢复逻辑被打断。
- 抗控制台中断：部分 Windows 终端/管控环境会在启动约 1 分钟时向控制台进程组自动投递 Ctrl+C/Ctrl+Break。mock 期间运行器捕获并忽略 `SIGINT`/`SIGBREAK`（打印 `[signal] 忽略控制台中断信号 ...` 后继续），同时网关与 mock 上游以 `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` 独立控制台/进程组启动，不受宿主控制台信号影响；确需中止请关闭窗口或 `taskkill /T /F` 整个进程树。
- 网关子进程环境固定 `PYTHONUTF8=1`：`config.yaml` 含 UTF-8 中文注释，而 litellm 用默认 locale 调 `yaml.safe_load(open(config))`，中文 Windows 的 GBK 默认编码会报 `UnicodeDecodeError: 'gbk' codec`（尤其恢复备份配置校验时）。
- litellm 1.115.1 的 supervisor 在 **stdin EOF** 时会让子进程退出，所以 `gateway_ctl.py` 用一个隐藏的后台守护进程持有 litellm 的 stdin 管道；`start` 返回后网关继续存活（关闭 cmd 窗口也不退出），`stop` 用 `taskkill /T /F` 结束整棵进程树。守护进程自身被硬杀时 litellm 也会因 stdin EOF 自动退出，不会留孤儿进程。
- 慢不一定是脚本问题：Windows CMD 的**快速编辑模式**下，用鼠标选中控制台文字会阻塞所有向该控制台 `print` 的进程（表现像卡死，点空白处/按 Esc 即恢复）。长时间运行建议关闭快速编辑，或重定向日志 `> run.log 2>&1`。
- 便携 PG 用 `pg_ctl start` 经 `CREATE_NO_WINDOW` 启动（管理员 cmd 下不能直接运行 `postgres.exe`），**不再弹出空白 cmd 窗口**；日志仍在 `.runtime/pg.log`。需先执行 `python nodocker_env.py start-pg`（或 `setup`），与评测命令分开管理；`pg_ctl` 若以可见窗口启动过，先 `stop-pg` 再 `start-pg` 即切换为隐藏方式。
- 创建 venv/prisma 的环境若默认 GBK（Windows 中文 cmd），`prisma generate` 写 schema 会报 `UnicodeEncodeError: 'gbk' codec`；`nodocker_env.py setup` 已为 prisma 进程设置 `PYTHONUTF8=1`，手动运行时也建议 `set PYTHONUTF8=1`。
- 实跑结果（3 个命名部署 + 全量 8 配置 + 并发阶梯，0 错误）：single 64.5%（luna 58.0% / sol 67.2% / aster 68.2%）、shuffle 66.1%、least_busy 62.0%、latency 58.0%、cost 58.0%、type_route 72.3%、fallback 58.0%、complexity 58.4%（fast 277 / capable 47）；离线 Random 62.7% / Type-Best LOO 63.8% / Oracle 83.9%。

## 说明

- mock 期间网关临时切到 mock 模型组，结束后（含异常）自动恢复配置并重启校验；每次备份在 `<backup-dir>/eval-<ts>/`。
- 报告默认写到 `<out-dir>/reports/unified_<ts>.{md,json}`；样例报告见 `ai-learning` 仓库 `litellm-router-bench/reports/sample_unified_20261226-203322.md`。
- 质量指标均为模拟口径（`mode=mock, simulated_quality=true`），不代表真实模型能力；T01~T10 机制回归不在本目录，仍在 `run_bench.py`。
- 统一测试集文件固定 LF 换行，`manifest.json` 的 `bytes`/`sha256` 与文件逐字节一致。
