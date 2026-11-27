# Evaluation Fixtures

轻量回归入口，用来确认主图、规则编排和可选 DeepSeek Judge 的基本输出结构没有破坏。

```powershell
$env:PYTHONIOENCODING='utf-8'
python -m acis.evaluation.evals.smoke_eval
```

当前检查项：

- `summary` / `decision` / `action_plan` 非空
- `confidence` 保持在 `0..1`
- `risk_level` 只允许 `low | medium | high`
- `traces` 保留 Agent 输出链路
- `judge_mode` 明确标记为 `rules` 或 `deepseek`

未设置 `DEEPSEEK_API_KEY` 时，`+llm-judge` 用例会验证自动回退规则裁决。

RAG 额外检查：

- 每条决策必须包含 `RAG` trace。
- `RAG` trace 的 evidence 必须声明 `backend`，值为 `memory`、`qdrant` 或 `fallback`。
- 默认 smoke eval 不要求 Qdrant 运行，验证离线 fallback 可用。

## 固定场景回归

`acis/evaluation/evals/fixture_eval.py` 运行 12 个确定性 crop/intent/病害 断言（含 2 个 Critic 必触发用例）：

```powershell
python -m acis.evaluation.evals.fixture_eval
```

## Evaluation Runner（Sprint 02）

`acis/evaluation/evals/runner.py` 执行 benchmark 数据集，为每个 case 收集 unified Trace，计算评估指标，
并写出 `results/metrics.csv` 与 `results/summary.md`。

```powershell
python -m acis.evaluation.evals.runner --dataset benchmarks.datasets.enriched
python -m acis.evaluation.evals.runner --suite all
```

可配置项：

- `--planner-on/--planner-off`、`--debate-on/--debate-off`、
  `--memory-on/--memory-off`、`--tool-router-on/--tool-router-off`
- `--dataset <module 路径或 .json 文件>`（默认 `evals.fixtures`）
- `--output-dir`（默认 `results`）、`--seed`（默认 7）、`--rules-only`、`--max-cases N`

指标：`label_accuracy`（兼容别名 `accuracy`；口径是"GT 标签是否出现在决策文本中"，
**不是** factor coverage，也不等于诊断准确率）/ `average_confidence` / `average_runtime` /
`planner_usage` / `tool_usage` / `memory_hits` / `debate_rounds` /
`counterfactual_count` / `collective_omission_count`。

## Ablation Framework（Sprint 04）

`acis/evaluation/evals/ablation.py` 以 `all_on` 为基线，依次关闭 Planner / Debate / Memory /
Counterfactual / Tool Router / Critic，输出各组合的指标与模块贡献度：

```powershell
python -m acis.evaluation.evals.ablation --dataset benchmarks.datasets.enriched
python -m acis.evaluation.evals.ablation --suite planning
```

结果写入 `results/ablation/<timestamp>/`（REPORT.md + 各组合 summary/metrics）。

## Capability Evaluation Engine（Sprint 04.5C）

`acis/evaluation/evals/capability_metrics.py` 将能力契约接入运行时：从 Unified Trace 提取行为证据，
为 7 种能力（information_gathering / knowledge_retrieval / conflict_resolution /
counterfactual_reasoning / uncertainty_quantification / multi_step_planning /
sensor_cross_validation）计算 0/1 分数，写入 `CaseMetrics.capability_scores`，
并输出到 `metrics.csv` 能力列与 `summary.md` 的 “Capability Performance” 章节。

- 消融联动：`--planner-off` → `information_gathering` / `multi_step_planning` 归零；
  `--memory-off` → `knowledge_retrieval` 归零。
- 已知严格度问题：`conflict_resolution` 依赖 critic triggered（3 个环境矛盾案例为 0）；
  `sensor_cross_validation` 需要真实异常或 `sensor_verify` 请求。

## Benchmark 与 Capability Framework（Sprint 03 / 04.5A / 04.5B）

- 数据集：`benchmarks/datasets/` 9 个文件、64 案例（easy/medium/hard + planning/memory/debate/counterfactual/adversarial + enriched 18）。
- 能力标注：52/64 案例显式标注（`capabilities` + `observable_evidence`），一致性检查 52/52
  （2026-11-27 按 case/metadata 级字段复算，与旧数字一致）。
- 覆盖/一致性报告自动生成：

```powershell
python -m acis.evaluation.benchmarks.capability_matrix
```

输出 `benchmarks/CAPABILITY_COVERAGE.md`、`CAPABILITY_CONSISTENCY_REPORT.md` 与
`CAPABILITY_ANNOTATION_SUGGESTIONS.md`（12 个难度案例按设计未标注）。

## 验证现状（2026-11-27 复核）

- `pytest`（全量）：**433 passed / 2 skipped**（2 个 skip 为仓库外 Phase 4 harness 缺失）。
- `smoke_eval.py`：3 套 × 3 场景 passed。
- `fixture_eval.py`：12 场景 passed。
- 历史记录：enriched 基准（18 例）曾报 accuracy 1.00，该数字来自旧数据集，不代表当前挑战集；
  当前 5 例抽样实测 `label_accuracy=0.80`（seed 7、rules Judge）。
