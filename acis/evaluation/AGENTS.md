# acis/evaluation 局部规则

继承根目录 `AGENTS.md`。此处只补评测子系统特有约束。

## 依赖方向（单向）

`experiments`（YAML 定义、`manager.py`）→ `runner_adapter.py` → `evals`（`runner.py`/`ablation.py`，消费 `EvalConfig`/`AblationConfig`）→ `benchmarks`（`loader.py`、`metadata.py`）。
`evals/capability_metrics.py` 只读 `Trace`，不得 import Agent/编排器内部实现。
`benchmarks` 不得依赖 `evals`/`experiments`（`loader.py` 内的局部 import 是为避免循环，不要提升到模块顶层）。

## 易错点

- 数据集名 `benchmarks.datasets.<name>` 与默认 `evals.fixtures` 是**历史别名**，由 `evals/config.py` 的 `_LEGACY_MODULE_PREFIXES` / `_dataset_module_name` 映射到 `acis.evaluation.*`。写新代码/文档可用真实模块路径，但不得删除别名支持（YAML 定义依赖它，如 `definitions/baseline.yaml`）。
- `experiments/schema.py` 的 `TOGGLE_FIELDS`（planner/debate/memory/tool_router/counterfactual/critic）与 `evals/config.py` 的 `EvalConfig` 开关必须同步；`RunSpec` 的 `seed` 与 `seeds` 互斥。
- 各子目录 `README.md`（`benchmarks/README.md`、`evals/README.md`）中的命令使用旧布局，已在文件顶部加更正说明；以 `docs/context/` 为准。
- 内置 loader 只识别难度集 `easy|medium|hard`、`enriched` 与能力套件 `planning|memory|debate|counterfactual|adversarial`。

## 入口（均为 `python -m`）

- `acis.evaluation.evals.runner`（`--dataset`/`--suite`/`--*-on|off`/`--seed`/`--max-cases`/`--save-traces`/`--rules-only`/`--output-dir`）
- `acis.evaluation.evals.ablation`、`fixture_eval`、`smoke_eval`
- `acis.evaluation.experiments.manager`（子命令：`run list compare latest analyze figure report verify`）
- `acis.evaluation.benchmarks.capability_matrix`
- 交付评测：`python -m acis eval ...`（实际调用 `scripts/run_delivery_eval.py`）
