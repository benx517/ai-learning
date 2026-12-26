# 统一路由评测报告（offline + mock）

- 时间：2026-12-26 16:42:56；范围：**offline + mock，无真实 LLM 调用**
- 口径声明：mock 质量均为**模拟口径**（`mode=mock, simulated_quality=true`），按 `ref_matrix` 逐样本判定，不代表任何真实模型能力
- 测试集：`D:\dev\repos\home-infra\apps\litellm\bench\testsets\unified\routing_eval.jsonl`，324 条（有矩阵 274 / 有 GT 140 / RouterArena 占位 50），sha256 `bcb8f9e7e5b84b15…`
- 网关：`http://127.0.0.1:4000`（本机进程 `litellm.exe`，无 Docker / `--gateway-backend process`）；mock 上游：本机 `:4120`
- 并发：8；超时：30s；限定样本：全部
- 配置备份与恢复：切换前自动备份 `D:\dev\repos\home-infra\apps\litellm\bench\testsets\backup\eval-20261226-162713\config.yaml` (sha256 49170c9b7d0e…)；结束恢复校验：OK

## 1. 离线矩阵回放（274 条有矩阵样本；部署槽位口径：部署 dK 取该样本 models 第 K 个，越界取最后一个）

| 策略 | 模拟准确率 | 说明 |
|---|---|---|
| Random（逐题均匀期望） | 58.4% | mean(mean(scores)) |
| Best-Single（固定 d9） | 65.9% | 全样本最优单槽位 |
| Type-Best (in-sample) | 73.5% | 每统一 type 选最优 dK（乐观上界） |
| Type-Best LOO | 72.1% | 每条用同 type 其余样本选 dK |
| Oracle | 94.1% | 逐题最高分 |

**成本（174 条带成本样本：RB 89 + LLM 85；用基准原始 total_cost，RE 无成本不参与）**

| 策略 | 模拟准确率 | 平均成本/请求 | 成本/正确 |
|---|---|---|---|
| Random | 51.9% | $0.010172 | $0.019596 |
| Type-Best LOO | 68.2% | $0.005948 | $0.008727 |
| Oracle（同分取最便宜） | 92.5% | $0.004219 | $0.004561 |

**统一 type 的离线最优槽位（用于 type-route 配置）**

| 统一 type | 样本 | Random | Type-Best 槽位 | Type-Best 准确率 |
|---|---|---|---|---|
| affective | 15 | 47.3% | d1 | 60.0% |
| instruction | 44 | 54.9% | d9 | 67.8% |
| knowledge | 71 | 61.9% | d4 | 74.7% |
| language | 57 | 55.7% | d5 | 72.0% |
| logic | 31 | 62.1% | d9 | 83.9% |
| math | 42 | 65.2% | d2 | 77.4% |
| tool | 14 | 45.8% | d3 | 71.4% |

**分基准（统一集内，槽位口径）**

| 基准 | 样本 | Random | Best-Single | Type-Best(in) | Type-Best LOO | Oracle |
|---|---|---|---|---|---|---|
| RouterBench | 89 | 52.8% | 73.3% (d5) | 73.6% | 69.5% | 89.8% |
| RouterEval | 100 | 69.7% | 74.3% (d9) | 80.3% | 78.3% | 97.0% |
| LLMRouterBench | 85 | 51.0% | 71.2% (d9) | 77.1% | 68.8% | 95.3% |

## 2. Mock 网关实跑（http://127.0.0.1:4000；质量=模拟口径）

| 配置 | 请求 | 错误率 | 模拟准确率(274) | P50/P95/P99 ms | cost/req | cost/correct | Link 核对 | 落点部署数 |
|---|---|---|---|---|---|---|---|---|
| 单部署基线（single-d0..d9，各 324 条） | 3240 | 0.0% | 59.6% | 300/391/539 | $0.001800 | $0.003569 | 900/900 (100.0%) | 10 |
| 负载均衡 simple-shuffle（mock-pool 10 部署） | 324 | 0.0% | 61.3% | 330/573/674 | $0.001977 | $0.003814 | 90/90 (100.0%) | 10 |
| 负载均衡 least-busy（mock-pool 10 部署） | 324 | 0.0% | 61.0% | 298/511/534 | $0.001791 | $0.003475 | 90/90 (100.0%) | 10 |
| 延迟感知 latency-based-routing（d0 最快 5ms → d9 最慢 500ms） | 324 | 0.0% | 52.2% | 302/394/4114 | $0.000492 | $0.001115 | 90/90 (100.0%) | 10 |
| 成本感知 cost-based-routing（d0 最便宜 → d9 最贵） | 324 | 0.0% | 58.0% | 302/610/723 | $0.000327 | $0.000667 | 90/90 (100.0%) | 1 |
| 按类型路由 type-route（route-<type> → 离线 per-type 最优槽位） | 324 | 0.0% | 76.3% | 301/543/596 | $0.001981 | $0.003071 | 90/90 (100.0%) | 6 |
| 可靠性 fallback（mock-fb d0 固定 429 → mock-fb-backup d1） | 324 | 0.0% | 55.5% | 526/793/825 | $0.000655 | $0.001395 | 90/90 (100.0%) | 1 |
| auto 分类器 complexity_router（heuristic 4 档 → single-d0..d3） | 324 | 0.0% | 56.2% | 357/646/716 | $0.000651 | $0.001369 | 90/90 (100.0%) | 4 |

### 单部署基线（single-d0..d9，各 324 条）

- 策略：`simple-shuffle`；每部署单独成组，验证模拟质量/延迟/成本基线
- 请求 3240（成功 3240，失败 0），耗时 125.81s，RPS 25.8
- 落点分布（x-litellm-model-id）：`{'d0': 324, 'd1': 324, 'd2': 324, 'd3': 324, 'd4': 324, 'd5': 324, 'd6': 324, 'd7': 324, 'd8': 324, 'd9': 324}`
- 分类型模拟准确率：`{'affective': 47.3, 'instruction': 59.8, 'knowledge': 61.0, 'language': 55.1, 'logic': 64.2, 'math': 69.5, 'tool': 44.3}`

| 单部署组 | 请求 | 模拟准确率 | P50/P95 ms | 实际落点 |
|---|---|---|---|---|
| single-d0 | 324 | 58.0% | 314/585 | `{'d0': 324}` |
| single-d1 | 324 | 55.5% | 303/378 | `{'d1': 324}` |
| single-d2 | 324 | 57.7% | 297/360 | `{'d2': 324}` |
| single-d3 | 324 | 67.2% | 302/356 | `{'d3': 324}` |
| single-d4 | 324 | 62.4% | 298/364 | `{'d4': 324}` |
| single-d5 | 324 | 62.4% | 298/359 | `{'d5': 324}` |
| single-d6 | 324 | 53.3% | 298/363 | `{'d6': 324}` |
| single-d7 | 324 | 59.5% | 296/355 | `{'d7': 324}` |
| single-d8 | 324 | 52.2% | 303/360 | `{'d8': 324}` |
| single-d9 | 324 | 68.2% | 296/364 | `{'d9': 324}` |

### 负载均衡 simple-shuffle（mock-pool 10 部署）

- 策略：`simple-shuffle`；均匀随机落点，作为 mock 路由对照基线
- 请求 324（成功 324，失败 0），耗时 15.02s，RPS 21.6
- 落点分布（x-litellm-model-id）：`{'d4': 52, 'd9': 40, 'd7': 33, 'd0': 31, 'd2': 30, 'd1': 28, 'd8': 28, 'd5': 28, 'd3': 27, 'd6': 27}`
- 分类型模拟准确率：`{'affective': 40.0, 'instruction': 59.1, 'knowledge': 60.6, 'language': 61.4, 'logic': 61.3, 'math': 83.3, 'tool': 28.6}`

### 负载均衡 least-busy（mock-pool 10 部署）

- 策略：`least-busy`；按在途并发/最短队列选部署
- 请求 324（成功 324，失败 0），耗时 13.59s，RPS 23.8
- 落点分布（x-litellm-model-id）：`{'d2': 34, 'd3': 34, 'd1': 33, 'd8': 33, 'd9': 33, 'd0': 32, 'd4': 32, 'd6': 32, 'd7': 31, 'd5': 30}`
- 分类型模拟准确率：`{'affective': 40.0, 'instruction': 61.4, 'knowledge': 57.8, 'language': 63.2, 'logic': 64.5, 'math': 71.4, 'tool': 50.0}`

### 延迟感知 latency-based-routing（d0 最快 5ms → d9 最慢 500ms）

- 策略：`latency-based-routing`；部署延迟经 URL 参数 delay_ms 注入；延迟路由需若干请求预热
- 请求 324（成功 324，失败 0），耗时 16.39s，RPS 19.8
- 落点分布（x-litellm-model-id）：`{'d0': 189, 'd1': 94, 'd2': 18, 'd9': 5, 'd4': 5, 'd6': 3, 'd5': 3, 'd3': 3, 'd8': 3, 'd7': 1}`
- 分类型模拟准确率：`{'affective': 60.0, 'instruction': 43.2, 'knowledge': 57.8, 'language': 45.6, 'logic': 61.3, 'math': 52.4, 'tool': 50.0}`

### 成本感知 cost-based-routing（d0 最便宜 → d9 最贵）

- 策略：`cost-based-routing`；虚拟定价：dK input=1e-6*(K+1), output=2e-6*(K+1) 每 token
- 请求 324（成功 324，失败 0），耗时 14.29s，RPS 22.7
- 落点分布（x-litellm-model-id）：`{'d0': 324}`
- 分类型模拟准确率：`{'affective': 40.0, 'instruction': 63.6, 'knowledge': 62.0, 'language': 45.6, 'logic': 67.7, 'math': 59.5, 'tool': 64.3}`

### 按类型路由 type-route（route-<type> → 离线 per-type 最优槽位）

- 策略：`simple-shuffle`；分类器用真值 type 代替（oracle type）；映射见离线 type_best_choice: {"affective": 1, "instruction": 9, "knowledge": 4, "language": 5, "logic": 9, "math": 2, "tool": 3}
- 请求 324（成功 324，失败 0），耗时 13.54s，RPS 23.9
- 落点分布（x-litellm-model-id）：`{'d4': 105, 'd9': 75, 'd5': 73, 'd2': 42, 'd1': 15, 'd3': 14}`
- 分类型模拟准确率：`{'affective': 60.0, 'instruction': 77.3, 'knowledge': 74.7, 'language': 71.9, 'logic': 83.9, 'math': 85.7, 'tool': 71.4}`

### 可靠性 fallback（mock-fb d0 固定 429 → mock-fb-backup d1）

- 策略：`simple-shuffle`；主组固定 429，验证跨组 fallback 成功率与归因
- 请求 324（成功 324，失败 0），耗时 23.04s，RPS 14.1
- 落点分布（x-litellm-model-id）：`{'d1': 324}`
- 分类型模拟准确率：`{'affective': 60.0, 'instruction': 47.7, 'knowledge': 66.2, 'language': 49.1, 'logic': 54.8, 'math': 59.5, 'tool': 35.7}`

### auto 分类器 complexity_router（heuristic 4 档 → single-d0..d3）

- 策略：`simple-shuffle`；本地规则打分（tokenCount/codePresence/...），档位映射到 d0..d3
- 请求 324（成功 324，失败 0），耗时 16.24s，RPS 20.0
- 落点分布（x-litellm-model-id）：`{'d0': 190, 'd1': 87, 'd3': 32, 'd2': 15}`
- 分类型模拟准确率：`{'affective': 33.3, 'instruction': 56.8, 'knowledge': 60.6, 'language': 52.6, 'logic': 61.3, 'math': 61.9, 'tool': 42.9}`

## 3. 并发阶梯（shuffle 配置，同 324 条）

| 并发 | 请求 | 错误 | 耗时 s | RPS | P50 ms | P95 ms | P99 ms |
|---|---|---|---|---|---|---|---|
| 1 | 324 | 0 | 14.95 | 21.7 | 44.4 | 64.0 | 108.8 |
| 2 | 324 | 0 | 12.01 | 27.0 | 70.6 | 97.2 | 144.2 |
| 4 | 324 | 0 | 12.04 | 26.9 | 144.2 | 191.4 | 233.3 |
| 8 | 324 | 0 | 12.05 | 26.9 | 294.8 | 362.0 | 378.5 |
| 16 | 324 | 0 | 12.59 | 25.7 | 614.4 | 699.6 | 790.5 |

## 4. 口径与限制

- 离线矩阵：deployment 槽位 dK = 样本 `ref_matrix` 第 K 个模型（越界取最后一个），与 mock 部署 dK 完全同一口径；
  Type-Best 为 in-sample 乐观估计，LOO 为留一估计；离线成本用基准自带 total_cost（RE 无成本）。
- mock 模拟质量：274 条有矩阵样本按 `scores[min(K, len-1)] >= 0.5` 判定（确定性）；RouterArena 50 条无矩阵，
  mock 上游按 md5 门限占位（约 70%），只验证链路，不计入模拟质量对比（sim_n=274）。
- 指标口径：`模拟准确率(274)` = 正确数 / 274（HTTP 失败记 0）；`Link 核对` = mock 返回内容经 `graders.py` 判分与模拟标记的一致率（验证判分链路）；
  `cost/req` 用配置里的虚拟定价（dK input=1e-6*(K+1)、output=2e-6*(K+1)）乘响应 usage 计算，仅用于验证成本路由/统计，不是真实价格。
- latency 配置注入了延迟（d0=5ms … d9=500ms），P50/P95 偏高属预期；latency-based-routing 需要若干请求预热。
- 本报告不包含 T01~T10 的机制回归结果（那套仍在 `run_bench.py` 独立运行）。
- 报告由 `testsets/run_unified_eval.py` 生成；配置模板、mock 上游与 grader 同目录。
