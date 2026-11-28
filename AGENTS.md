# ACIS · Agent 上下文（全局）

ACIS = 农业多智能体认知诊断原型 + 认知能力评测框架。流水线：
`context → perception → memory → experts → debate → critic → judge`（`acis/core/workflow.py`，
LangGraph 失败/不可用时回退 `AgentOrchestrator.run_rules`）。评测链：
`benchmarks 数据集 → evals.runner → Trace → capability_metrics → ablation / experiments → 报告`。

> 本文件只写"容易做错"的约束。通用 Python/Vue 常识不在此列。
> 专题细则按需读取 `docs/context/`（见下方"何时读哪份"）。

## 1. 目录映射（以真实代码为准）

| 路径 | 职责 |
|---|---|
| `acis/core/` | `types.py`（`AgentOutput`/`RequestContext`/`DebateResult`/`DecisionOutput`）、`orchestrator.py`（`AgentOrchestrator`）、`workflow.py`、`decision.py` |
| `acis/agents/` | 感知/记忆/专家/裁决 Agent；`judge_agent.py` 是最大、最敏感的文件 |
| `acis/reasoning/` | `debate/`（`engine.py`、`critic.py`）、`planner/`、`tool_router/`、`rule_engine/` |
| `acis/perception/` | 感知层数据源适配：`sensors/provider.py`（默认 `mock`；`ACIS_SENSOR_PROVIDER=mock|http` + `ACIS_SENSOR_HTTP_URL`/`ACIS_SENSOR_HTTP_TIMEOUT`，HTTP 失败自动回退 mock 并记 `fallback_reason_code`） |
| `acis/knowledge/` | `rag/`、`kg/`（`adapter.py`）、`storage/`（SQLite） |
| `acis/observability/trace/` | `types.py`（`Trace`/`TraceEvent`）、`collector.py`、`exporter.py` |
| `acis/evaluation/benchmarks/` | 数据集 + 能力契约（`capabilities.py`、`metadata.py`、`schema.py`、`loader.py`、`taxonomy.py`、`capability_matrix.py`） |
| `acis/evaluation/evals/` | `runner.py`、`ablation.py`、`capability_metrics.py`、`config.py`、`metrics.py`、`report.py` |
| `acis/evaluation/experiments/` | YAML 实验定义（`definitions/`）、`schema.py`、`manager.py`、`runner_adapter.py`、`fingerprint.py` |
| `acis/evaluation/openmetaphysics/` | Challenge Set 评分（`challenge_scorer.py`） |
| `acis/config.py` | 路径与 `.env` 加载（唯一入口） |
| `acis/api/app.py`、`acis/ui/`、`web/` | FastAPI / TUI / Vue 3 |
| `scripts/` | 交付评测、Challenge 评测、全栈验证、启动脚本 |
| `docs/context/` | `KNOWN_DEBT.md`、`EVIDENCE_LEDGER.md` 及专题 Context |

兼容 shim（不要在里面加逻辑）：根目录 `orchestrator.py`、`ui/`。`docs/archive/` 与
`docs/rfc/` 为历史材料，**不是**现状描述。

## 2. 红线（Anti-patterns）

1. **不得让库模块在 import 时产生副作用。** `load_env()` 只允许在入口（`acis/cli.py`、API/TUI 入口、`acis/evaluation/evals/*` CLI 入口）调用；
   路径一律用 `acis.config`（`project_root()`、`resolve_path()`、`data_dir()`、`db_path()`），禁止依赖 CWD 或硬编码相对路径。
2. **共享契约只放 `acis/core/types.py`，且不得反向 import Agent/编排器**（避免循环依赖）。
3. **Trace 是单一事实源**：`Trace.events` 只追加；`TraceEvent` 是 frozen；`stage` 必须在 `STAGE_ORDER`（10 个阶段）内。
   不要新增并行的"第二份"运行记录。`trace/types.py` 必须保持无领域 import。
4. **冻结资产**：`acis/evaluation/benchmarks/datasets/*.json` 与 `challenge_set_v1.json` 是只读基线；
   `Capability` 枚举（7 项）及 `capability_metrics.py` 的评分口径属研究口径，改动前必须先说明并获确认（见 `KNOWN_DEBT.md`）。
5. **自动生成文件禁止手写**：`CAPABILITY_MATRIX.md`、`COVERAGE.md`、`CAPABILITY_COVERAGE.md`、
   `CAPABILITY_CONSISTENCY_REPORT.md`、`CAPABILITY_ANNOTATION_SUGGESTIONS.md`，由
   `python -m acis.evaluation.benchmarks.capability_matrix` 生成。
6. **指标口径**：历史报告里的 `accuracy` 可能是 factor coverage，不是诊断准确率；引用前先读
   `docs/context/EVIDENCE_LEDGER.md`。不得写"完整架构优于基线"之类结论（证据为 Untested）。
7. **不要夸大真实性**：传感器/天气为模拟数据；视觉默认 mock；`ToolRouter` 只生成请求、不执行；
   LLM Judge/Critic 失败须回退规则并记录原因（`judge_mode`、`fallback_reason_code`），不得静默吞掉。
8. **密钥**：不读取、不打印、不提交 `.env`；只改 `.env.example`。
9. **本地产物不入库、不手改**：`data/`、`logs/`、`results/`、`.venv/`、`web/node_modules/`；
   `reports/` 是已提交的证据，不得覆盖重生成。
10. **工作区是脏的**（有未提交修改，如 `README.md`、`acis/api/app.py`）：不得 `git checkout/reset/stash` 回退他人改动。
11. 文档/Prompt 中出现的路径、类名、命令必须在仓库中真实存在；计划中的功能必须标注"计划/未实现"。

## 3. 修改前必查 / 修改后必跑

环境：Windows + PowerShell；Python 3.13（项目 `.venv`）。先 `$env:PYTHONIOENCODING='utf-8'`。
调用评测/CLI 用 `python -m ...`，不要用 `python evals/xxx.py`（旧布局，路径已不存在）。

**沙箱权限口径（本机）**：受限沙箱下 `python -m pytest`（`tmp_path` 建目录报 `WinError 5`）与
`npm --prefix web run test`（esbuild `spawn EPERM`）**必然失败**，属权限限制而非业务回归，需用
`danger-full-access` 执行；`python -m ruff check` 与 `npm --prefix web run typecheck` 在受限模式下
即可通过。当前基线以 `docs/context/TEST_BASELINE.md` 为准（`tests/` 53 个文件，全量
**630 passed / 2 skipped / exit 0**；2 个 skip 为仓库外 Phase 4 harness 缺失）。

**`NO_PROXY` 陷阱**：若代理工具注入了含 `[::1]` 的 `NO_PROXY`/`no_proxy`（大小写两份），
`httpx 0.28.1` 会在 `QdrantClient(...)` 构造期抛 `httpx.InvalidURL: Invalid port: ':1]'`，
表现为"RAG 后端降级到 memory"，**与 Qdrant 是否启动、`QDRANT_URL`、DNS 解析均无关**；
先清掉两份变量里的 `[::1]`（保留裸 `::1`）。细节见 `docs/context/KNOWN_DEBT.md`。

| 改动范围 | 修改前先读 | 修改后必须运行 |
|---|---|---|
| `acis/core/`、`acis/agents/`、`acis/reasoning/` | `acis/core/types.py`、相关 `tests/test_*.py` | `python -m acis --rules-only --seed 7 "温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？"`；`python -m acis.evaluation.evals.fixture_eval`；`python -m acis.evaluation.evals.smoke_eval` |
| `acis/observability/trace/` | `docs/context/TRACE_CONTRACT.md` | `python -m pytest tests/test_trace.py -q` |
| `acis/evaluation/benchmarks/`（能力标注） | `docs/context/CAPABILITY_ANNOTATION.md` | `python -m pytest tests/test_benchmarks.py tests/test_capabilities.py tests/test_capability_metrics.py tests/test_enriched.py tests/test_taxonomy.py -q`，再 `python -m acis.evaluation.benchmarks.capability_matrix` 并检查 diff 仅限生成文件 |
| `acis/evaluation/evals/`、`experiments/` | `docs/context/EXPERIMENTS_ABLATION.md` | `python -m pytest tests/test_ablation.py tests/test_experiments.py tests/test_fingerprint.py tests/test_analysis.py tests/test_metrics.py -q` |
| `acis/api/`、`web/` | `README.md` 第 6 节 | `npm --prefix web run typecheck`；`npm --prefix web run test`；`python -m pytest tests/test_web_frontend.py -q` |
| 任意 Python | — | `python -m ruff check acis tests scripts`；最后 `python -m pytest`（`testpaths=tests`） |

`mypy` 在 `pyproject.toml` 中**无配置**且存在历史错误，不作为门禁。
若 `.venv` 无法启动（曾在受限沙箱出现 DLL 初始化失败），如实报告"未能运行验证"，不得声称通过。

## 4. 输出要求

- 代码改动：说明改了哪些文件、跑了哪些命令及结果；未运行的验证必须明说。
- 涉及评测结论：写明数据集、seed、是否真实 LLM Judge、指标口径。
- 回复使用中文；保留领域术语（Judge、Critic、Debate、Trace、消融、能力标注等）原样，不自行改名。

## 5. 何时读哪份

- 能力标注/能力评分 → `docs/context/CAPABILITY_ANNOTATION.md`
- Trace 事件与运行时验证 → `docs/context/TRACE_CONTRACT.md`
- 消融/实验定义/结果目录 → `docs/context/EXPERIMENTS_ABLATION.md`
- 已知问题 → `docs/context/KNOWN_DEBT.md`；证据台账 → `docs/context/EVIDENCE_LEDGER.md`
- 架构决策（ADR-005 决策聚合） → `docs/ARCHITECTURE_DECISIONS.md`
