# 能力标注规范（Capability Annotation）

> 权威实现：`acis/evaluation/benchmarks/capabilities.py`、`metadata.py`、`schema.py`、`taxonomy.py`、`capability_matrix.py`；
> 运行时评分：`acis/evaluation/evals/capability_metrics.py`。本文是对上述代码的摘要，冲突时以代码为准。

## 1. 能力枚举（冻结）

`Capability`（`capabilities.py`，`str` Enum，7 项）：
`information_gathering`、`knowledge_retrieval`、`conflict_resolution`、`counterfactual_reasoning`、
`uncertainty_quantification`、`multi_step_planning`、`sensor_cross_validation`。

- 能力定义刻意与模块布局解耦；新增/重命名能力等同于修改研究口径，须先获确认（`KNOWN_DEBT.md` 末条）。
- 中文描述与触发场景在 `_CAPABILITY_INFO`，通过 `Capability.description_zh` / `.trigger_scenarios` 访问。

## 2. 标注契约（`BenchmarkMetadata` + `ObservableEvidence`）

enriched 用例必须携带 `metadata`，由 `metadata.validate_enriched_case` / `validate_metadata` 校验：

| 字段 | 约束 |
|---|---|
| `challenge_type` | `missing_information` / `contradictory_evidence` / `multi_disease` / `rare_knowledge` / `sensor_conflict` 之一 |
| `expected_reasoning_features` | 非空列表 |
| `difficulty` | 1–5 整数 |
| `crop` / `disease` / `noise_level` / `modalities` | 见 `metadata.py` |
| `design_intent` | 非空中文说明：该 case 测哪个模块的哪种能力 |
| `capabilities` | 非空，元素须能解析为 `Capability` |
| `observable_evidence` | 每条含 `capability` / `expected_behavior` / `success_condition`，与 `capabilities` **1:1 覆盖** |

套件/难度数据集的标注在 case 级（不在 `metadata` 内）；套件用例另需 `design_intent`（`taxonomy.validate_suite_cases`）。

## 3. 一致性与覆盖

`capability_matrix.py` 校验 `capabilities ↔ observable_evidence ↔ design_intent` 一致，并生成 5 个文档（见 `AGENTS.md` 红线 5）。
2026-11-27 经只读脚本调用 `capability_matrix.load_all_datasets()` 复算确认：**52/64 显式标注、
52/52 `capabilities ↔ observable_evidence` 1:1 一致**（0 不一致）。需要重新生成文档时，
以 `python -m acis.evaluation.benchmarks.capability_matrix` 为准（生成文件不得手写）。

## 4. 运行时能力评分

`compute_capability_scores(trace, case) -> dict[str, float]` 从 `Trace` 提取行为证据，逐能力打 0/1：
`_score_information_gathering`、`_score_knowledge_retrieval`、`_score_conflict_resolution`、
`_score_counterfactual_reasoning`、`_score_uncertainty_quantification(trace, case)`、
`_score_multi_step_planning`、`_score_sensor_cross_validation`。
另有 `declared_capabilities(case)`、`declared_capability_satisfaction(...)`。

约束：
- 评分只能读 `Trace`（planner/critic/sensor/tool_router 负载），不得读 Agent 内部状态。
- 消融联动是验收性质：`--planner-off` → `information_gathering`/`multi_step_planning` 归零；`--memory-off` → `knowledge_retrieval` 归零。
- 已知严格度问题：`conflict_resolution` 依赖 critic 触发；`sensor_cross_validation` 需真实异常或 `sensor_verify` 请求（`evals/README.md`）。

## 5. 修改 checklist

1. 改数据集/标注前确认是否触及冻结基线；需要时先提出评审，而非直接改 JSON。
2. 改 `metadata.py`/`schema.py` 后运行：
   `python -m pytest tests/test_benchmarks.py tests/test_capabilities.py tests/test_capability_metrics.py tests/test_enriched.py tests/test_taxonomy.py -q`
3. 重新生成文档：`python -m acis.evaluation.benchmarks.capability_matrix`；diff 只能出现在生成文件。
