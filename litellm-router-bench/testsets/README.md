# testsets —— 统一路由测试集与 mock 评测

配套文档：
- 设计/口径依据：`../../docs/统一路由测试集与评测方案.md`
- 可照做的实施指南：`../../docs/统一路由测试集与评测实施指南.md`

## 文件

| 文件 | 作用 |
|---|---|
| `build_unified_testset.py` | 把 4 个基准的既有抽样合并为 `unified/routing_eval.jsonl`（324 条）+ `manifest.json`；依赖 pandas/numpy/pyarrow 与 `D:/data/litellm/routing_bench` 原始数据 |
| `mock_upstream.py` | mock 上游（默认 :4120，标准库）：按 `ref_matrix` 逐样本/逐部署模拟对错，支持 delay/fail/usage 注入 |
| `graders.py` | 判分器（mcq_letter / numeric / exact / math_expr） |
| `run_unified_eval.py` | 评测运行器：`--mode offline`（274 条矩阵回放）或 `--mode mock`（直接使用当前 :4000，自动备份/切换/恢复配置，8 配置 + 并发阶梯 + 报告） |
| `unified/routing_eval.jsonl` | 统一测试集（324 行，~0.82MB；274 有矩阵、140 有 GT、50 RouterArena 占位） |
| `unified/manifest.json` | 计数、sha256、构建统计 |

## 快速命令（在 `home-infra/apps/litellm/bench/testsets` 或本目录均可）

```bash
python build_unified_testset.py            # 324 / 274 / 140
python run_unified_eval.py --mode offline  # 离线回放（不切网关）
python run_unified_eval.py --mode mock --concurrency 8   # 全量 mock（约 12 分钟；自动备份/恢复 :4000 配置）
```

- mock 期间 `:4000` 临时切到 mock 模型组，结束后自动恢复并重启校验；配置备份在 `D:/data/litellm/backup/eval-<ts>/`。
- 报告写到 `D:/data/litellm/unified_eval/reports/unified_<ts>.{md,json}`。
- 样例报告：`../reports/sample_unified_20261226-151702.md`。
- 质量指标均为模拟口径（`mode=mock, simulated_quality=true`），不代表真实模型能力；T01~T10 机制回归不在本目录，仍在 `run_bench.py`。
