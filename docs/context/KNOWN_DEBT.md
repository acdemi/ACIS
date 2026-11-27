# Known Technical Debt

> 仅登记当前项目仍存在、且会影响复现/结论可信度的问题；历史 Sprint 细节已移出公开树。
> 更新：2026-11-27（更正"测试与环境"条目；补充评测/消融缺口与 NO_PROXY 环境陷阱）。

## 测试与环境

- **沙箱权限口径（非业务回归）**：本机受限沙箱下 `python -m pytest`（`tmp_path` 建目录报
  `WinError 5`）与 `npm --prefix web run test`（esbuild `spawn EPERM`）必然失败，属权限限制而非
  业务断言失败，需用 `danger-full-access` 执行；`python -m ruff check` 与
  `npm --prefix web run typecheck` 在受限模式下即可通过。2026-11-27 非受限实测：
  **433 passed / 2 skipped / exit 0**（`tests/` 共 36 个测试文件；2 个 skip 为
  `test_phase4_harness_runtime.py`、`test_phase4_reliability.py` 的模块级 skip）。
  原记录"ACL shim 下 340 passed / 3 failed，`tests/test_experiments.py` 调 git"已证伪：
  该文件无 `subprocess`/`git` 调用，当时的失败同样源于 `tmp_path`。
- **本机 `tmp_path` 集体报错（2026-11-27 观测，环境问题）**：当前工作区下 `python -m pytest`
  全量为 **338 passed / 2 skipped / 99 errors**，99 个 error 全部是
  `OSError: could not create numbered dir ... after 10 tries`（`tmp_path` 创建失败），断言失败数为 0；
  `danger-full-access` 下同样复现，根因未进一步定位。同处观察到继承的 `Everyone:(CI)(DENY)(DC)` ACE，
  其下新建子目录无法删除。该数字低于上文 433 passed，引用时按“环境受限”标注。
- **`NO_PROXY` 含 `[::1]` 会让 Qdrant 客户端构造失败**：本机代理工具同时注入大小写两份
  `NO_PROXY`/`no_proxy` 且含带方括号的 `[::1]`；`httpx 0.28.1` 会把它展开成 `all://*[::1]`，
  在 `QdrantClient(...)` 构造期抛 `httpx.InvalidURL: Invalid port: ':1]'`，RAG 恒定降级到 memory。
  与 Qdrant 是否启动、`QDRANT_URL` 取值、DNS 解析均无关。修复：在源头同时清理两份变量里的
  `[::1]`（保留裸 `::1`）；仅改 `QDRANT_URL` 无效，只改大写那份可能被小写副本覆盖。
- **依赖锁的平台局限**：`requirements-lock.txt` 由 Windows + Python 3.13.3 的 `pip freeze` 生成，
  含平台相关包；其他平台应使用 `requirements.txt` 重新解析。
- **Docker 未验证**：`Dockerfile` / `docker-compose.yml` 存在，但本环境没有 Docker，未构建验证；
  镜像的依赖裁剪、启动参数、Neo4j 导入行为均未实测。

## 评测与指标

- **[已解决 2026-11-27] 评测入口不加载 `.env`**：已在 `acis/evaluation/evals/` 的 4 个 CLI 入口（`smoke_eval.py`、`fixture_eval.py`、`runner.py`、`ablation.py`）的 `main()` 中补充 `load_env()`（import 时不触发，保持 `setdefault` 语义）；历史在未加载 `.env` 前产出的结果仍只能声明为"规则链路"结果。
- **[已解决 2026-11-27] 消融产物不可自证运行模式**：`metrics.csv` 与 `REPORT.md` 已记录真实的 `judge_mode`（含 `rules(fallback)`）与 `use_langgraph`（含 `rules_fallback` 降级识别），`ablation.py` 已支持 `--save-traces`（默认关闭）。
- **`no_tool_router` 在能力口径上不可验证**：`capability_metrics.py` 的 7 个评分器没有
  tool_router 对应项，该消融只体现为 `tool_usage` 1→0，不会让任何能力分数归零。
- **[已解决 2026-11-27] 单例决策漂移**：`ce_tomato_mold_dry`（GT=`叶霉病`，`humidity_offset=-30.0`）在规则路径下因 KG 硬约束触发 `vetoed=True`（`humidity>85.0` vs 当前 `33.3`），此前 `JudgeAgent._run_rule_judge` 跳过 `pathology.claim` 并跌落到 `cultivation.claim`（`"已生成栽培管理建议"`），使 `decision_correctness=0`。方案 A（最小修复，未改数据集、未对单例特判）：在 `_run_rule_judge` 的决策分支中新增一条 `context.intent == "diagnose"` 且 `pathology` 有明确首选（非"病理证据不足"）且 `vetoed` 为真时的分支，输出 `待复核诊断：<pathology.claim>（与环境硬约束冲突，需人工复核）`；`vetoed` 的置信度降权（`min(confidence, 0.6)`）、`need_human_review`、非 `diagnose` 意图与"病理证据不足"的原有兜底均保持不变。回归用例：`tests/test_judge_veto.py`。
- **历史 accuracy 口径混用**：Phase 4.1/4.2-R/R3 部分报告中的 `accuracy` 是 factor coverage；
  `scripts/generate_stability_report.py` 仍用历史字段名，易被误读为诊断准确率。对应报告已归档/加注，
  但脚本字段名尚未重命名。
- **C1 ECE 分箱边界**：`acis/evaluation/openmetaphysics/evaluation/challenge_scorer.py` 的
  `int(conf/bin_size)` 会把 conf=0.3 放进 [0.2,0.3)；报告值 0.339 与 committed scorer 0.3758
  的差异由此产生。修复会影响历史数字，需单独评估。
- **自一致性指标依赖 trace**：SC 的 ECE/corr 使用 trace 中的 `agreement`，该字段不在 raw 结果中；
  仅本地 trace 可复算，公开仓库无法只凭 raw 复现。
- **Phase 6 覆盖不足**：C1 只有两个 seed，seed42 仅 13/24 可评；agreement=0.0 分层 n=3；
  C0/C2 对照未在同等条件下完成，不能据此得出架构结论。
- **架构收益未证明**：C1 未优于 C0；R3 排名跨 seed 翻转；任何“完整架构更好”的表述都缺证据。

## 可靠性 / 诊断

- **LLM Judge 端点与重试策略**：历史 Phase 4.2-R 出现 191/216 次连接失败回退；端点/模型/重试
  配置需要统一并重新验证，否则真实 Judge 结果不可用。
- **Harness vs 真实 Agent 一致性**：历史预检出现过标签/置信度偏移（C2 ABSTAIN vs 叶霉病等）；
  评测器与真实链路口径尚未完全对齐。
- **静默失败路径**：持久化失败、LangGraph 回退、自一致性采样失败已加日志，但仍可能有未覆盖异常；
  故障注入只验证了部分路径。
- **视觉/传感器为模拟或 mock**：真实视觉模型效果未验证；传感器与天气不是真实数据，
  不能用于生产或田间结论。

## 代码风格 / 类型

- `judge_agent.py` 既有 ruff 告警（I001、BLE001、S110）与部分模块的 mypy 历史错误；
  属既有问题，未在 MVP 中扩大修复范围。
- `acis/reasoning/planner/planner.py` mypy overload 警告仍为已知低优先级问题（包化重构已移除 import 时 `load_env()` 的 E402 告警）。
- 能力标注（52/64）与 capability scoring 的严格性仍是研究口径问题；若继续做评测需先冻结定义。
