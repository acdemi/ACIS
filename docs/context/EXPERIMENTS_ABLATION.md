# 消融与实验配置约定

> 权威实现：`acis/evaluation/evals/{config,runner,ablation}.py`、`acis/evaluation/experiments/{schema,manager,runner_adapter,fingerprint,archive,catalog}.py`。

## 1. 两层结构

1. **单次评测 / 消融**（`evals/`）：`EvalConfig`、`AblationConfig`。`ablation.py` 以 `all_on` 为基线，逐个关闭 Planner / Debate / Memory / Counterfactual / Tool Router / Critic。
2. **实验管理**（`experiments/`）：YAML/JSON 定义 → `schema.load_definition` → `ExperimentDefinition` → `runner_adapter.DefaultRunnerAdapter` 映射到 `EvalConfig`/`AblationConfig` 执行。`schema.py` 声明"不修改冻结模块"，保持该方向（experiments 依赖 evals，反之不可）。

## 2. 定义文件

目录：`acis/evaluation/experiments/definitions/`：
`baseline.yaml`、`ablation_full.yaml`、`capability_sweep.yaml`、`paper_main.yaml`、`paper_evaluation.yaml`、
`phase2_multiseed.yaml`、`phase3_full_datasets.yaml`、`phase3_pilot_hard.yaml`。

`ExperimentDefinition` 字段：`name`（必填）、`description`、`dataset`（默认 `evals.fixtures`）、`output_root`（默认 `results/experiments`）、`runs`（`RunSpec` 列表）、`ablation`（`AblationSpec`）、`capability_eval`（默认 True）、`metadata`。
`RunSpec`：`name`（必填）、`dataset`、6 个开关（`planner/debate/memory/tool_router/counterfactual/critic`，默认 True）、`seed`（默认 7）或 `seeds`（**二者互斥**）、`max_cases`、`save_traces`、`rules_only`、`use_llm_judge`。
顶层 `use_llm_judge` / `save_traces` 会下传到未显式设置的 run。

## 3. 约定

- 新增开关须同时改：`schema.TOGGLE_FIELDS`、`RunSpec`、`_parse_run`、`evals/config.py`、`runner.py` 的 `_add_toggle`、`ablation.py`；漏一处会产生"配置生效但运行无效"的隐式断层。
- 可复现性：固定 `seed`/`seeds`；`fingerprint.py`（`augment_manifest`、`verify_experiment`）与 manifest 的 git 信息用于核验；`manager` 有 `verify` 子命令。
- 结果目录：单次 `results/metrics.csv`、`results/summary.md`；消融 `results/ablation/<timestamp>/REPORT.md`；实验 `results/experiments/<name>__<timestamp>/`。这些是**本地产物**，不入库。
- 想把结果作为证据：落到 `reports/` 并在 `EVIDENCE_LEDGER.md` 登记来源与口径，不要直接引用 `results/`。
- 离线可复现基线用规则 Judge（`--rules-only`/`rules_only: true`）；涉及真实 LLM 的运行须记录模型、端点、回退次数。

## 4. 命令

```powershell
$env:PYTHONIOENCODING='utf-8'
python -m acis.evaluation.evals.runner --dataset benchmarks.datasets.enriched --rules-only --seed 7 --output-dir results
python -m acis.evaluation.evals.runner --suite planning --planner-off
python -m acis.evaluation.evals.ablation --dataset benchmarks.datasets.enriched
python -m acis.evaluation.experiments.manager --help      # run/list/compare/latest/analyze/figure/report/verify
```

验证：`python -m pytest tests/test_ablation.py tests/test_experiments.py tests/test_fingerprint.py tests/test_analysis.py tests/test_metrics.py -q`。
已知：`tests/test_experiments.py` 会调用 git，在禁止子进程管道的沙箱里会失败（见 `KNOWN_DEBT.md`），不要据此误判业务回归。
