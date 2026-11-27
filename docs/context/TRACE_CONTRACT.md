# Trace 契约与运行时验证

> 权威实现：`acis/observability/trace/types.py`、`collector.py`、`exporter.py`。

## 1. 数据结构

- `TraceEvent`（frozen dataclass）：`stage`、`timestamp`、`payload`。构造时 `payload` 深拷贝；`stage` 不在 `STAGE_ORDER` 抛 `ValueError`。
- `Trace`：`trace_id`、`timestamp`、`events`（只追加）。`request/perception/memory/experts/debate/critic/judge/planner/tool_router/metrics` 均为 `events` 的过滤视图，**不是**独立存储。
- `STAGE_ORDER`（10 阶段）：request → perception → memory → experts → debate → critic → judge → planner → tool_router → metrics。
- `REQUIRED_STAGES` 是其子集，**不含** `perception`。

## 2. 写入与导出

- 写入：`collector.py` 的 `record_*`（如 `record_judge`、`record_planner`、`record_tool_router`、`record_metrics`）与 `collect_pipeline_trace`；由 `AgentOrchestrator`（`acis/core/orchestrator.py`，`_build_trace`）调用。
- 导出：`exporter.trace_to_dict(trace)`、`exporter.export_trace_json(...)`。
- 落盘入口：CLI `--trace-out PATH`；评测 `runner --save-traces` → `<output-dir>/traces/{trace_id}.json`。
- 注意：`data/evaluation/challenge_raw/**/traces/*.json` 单文件可达 ~100 KB，属本地产物，不要全量读入上下文。

## 3. "运行时轨迹验证"现状（如实）

当前**没有**独立的 Trace 验证器类。已有的校验分散在：
1. `TraceEvent.__post_init__`（阶段名合法性）；
2. `tests/test_trace.py`（契约测试）；
3. `acis/evaluation/evals/smoke_eval.py`（`traces` 保留、`judge_mode`∈{rules,deepseek}、RAG trace 的 `backend`∈{memory,qdrant,fallback}、`confidence`∈[0,1]、`risk_level`∈{low,medium,high}）；
4. `acis/evaluation/evals/capability_metrics.py`（从 Trace 反推能力，间接验证行为证据）。

不要在文档或代码注释中把这些描述成"TraceValidator"。若要新增验证器，属于新模块，须先确认放置位置与接口。

## 4. 修改约束

- 新增阶段：同时改 `TraceStage`、`STAGE_ORDER`，评估 `REQUIRED_STAGES`，并更新 `collector.py`、`exporter.py`、`tests/test_trace.py`；这是破坏性变更（历史 trace JSON 将缺该阶段）。
- `types.py` 保持无领域 import；领域对象序列化只写在 `collector.py`。
- 不要就地修改已记录的 `TraceEvent.payload`。
- 验证：`python -m pytest tests/test_trace.py -q`，并用 `python -m acis --rules-only --seed 7 --trace-out <tmp>.json "<query>"` 产出一份 trace 人工核对阶段齐全。
