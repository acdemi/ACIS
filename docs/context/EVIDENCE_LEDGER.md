# ACIS Evidence Ledger

> 证据台账：只登记有来源、可复核的事实/观察与明确标注的假设；未经验证的声称不入账。
> 更新：2026-11-28（新增 M4-4 双 MCP 归一证据 E041、M4-3 API 多 Key + Scope 鉴权证据 E040 与 M4-2 `SensorProvider` 证据 E039；M4-1 `ToolExecutor` 证据 E037，以及 `tool_router` 读数随模拟时段项漂移的复核证据 E038；上一版补 L2 三 seed × 三配置真实 LLM Judge 稳态表与两个评测脚本入口 `load_env()` 修复，E033–E036）。
> 上一版：2026-11-27（rules-only 18 例路由基线与同口径重跑、L2 三 seed（rules-only）稳态表、容器/宿主 519 passed 与工程化门禁证据 E021–E032）。
> 更早：2026-10-24（补充 Phase 6 基线与指标口径；历史材料移出公开树后仅保留摘要）。
> 口径提醒：历史报告中的 `accuracy` 在部分报告里指 **factor coverage**，不是诊断准确率；
> 引用前先读 `reports/experiment_audit_20261024.md`。

## 已登记证据

| ID | Claim | Type | Evidence | Status |
|---|---|---|---|---|
| E007 | Phase 2 experiment execution is stable across seeds | Fact | Phase 2 experiment: 630/630 runs successful, all seeds consistent | Confirmed（历史数据集） |
| E008 | Module ablation causes corresponding capability scores to drop to zero | Observation | Phase 2 capability matrix（no_memory → knowledge_retrieval 0.00、no_debate → conflict_resolution 0.00、no_counterfactual → counterfactual_reasoning 0.00、no_planner → multi_step_planning 0.00） | Confirmed（历史数据集） |
| E009 | 在旧 enriched 数据集上，各配置准确率饱和于 1.0 | Fact | Phase 2 accuracy table（7 configs × 5 seeds，mean=1.000，std=0.000） | Confirmed（仅限该数据集，不代表当前挑战集） |
| E010 | 模块消融会显著改变置信度（如 no_memory 降低约 0.066） | Observation | Phase 2 effect size table（all_on 0.476 vs no_memory 0.410） | Confirmed（历史数据集） |
| E011 | 置信度变化反映案例难度 | Hypothesis | 无直接证据（准确率天花板使校准不可测） | Untested |
| E012 | 模块化多智能体架构提升任务表现 | Hypothesis | 无证据（准确率饱和；Phase 4/6 未支持）；E021–E023 为 rules-only 单配置前后对比，不构成架构对照，不改变本行结论 | Untested |
| E013 | 历史“accuracy=1.00 / factor coverage=0.00 / coherence=0”三元组源于指标契约缺陷，而非模型决策错误 | Observation | `reports/phase4_evaluation_metric_contract_audit.md`：修复契约后 factor coverage 0.00→0.25，label accuracy 保持 1.00；coherence 实为量化覆盖率 | Confirmed |
| E014 | 真实 LLM Judge 凭证曾无效，真实 Agent 评测链路处于 BLOCKED | Fact | 历史预检记录 HTTP 401 / judge_mode=rules / outcome=fallback；后被 E015 取代 | Superseded by E015 |
| E015 | 真实 LLM Judge 恢复并完成受控验证 | Fact | `reports/phase4_judge_recovery_20261019/judge_recovery_report.md`：1 次受控验证 PASS + 6 次预检零回退（6/6 judge_mode=deepseek） | Confirmed（小样本） |
| E016 | 弃权案例 case14 跨 seed 决策翻转（seed42 误判疾病 / seed43 弃权），GT 命中 5/6 | Observation | 历史六次预检报告；1 案例 × 2 seed，不足以外推 | Confirmed（小样本） |
| E017 | Phase 6 baseline seed42：真实 Judge 72/72 成功、0 回退；label accuracy C0 20/24、C1 19/24、C2 24/24 | Fact | `reports/phase6_baseline_20261023/raw_results.json` + `baseline_analysis.md`；复算见 `reports/experiment_audit_20261024.md` | Confirmed（单 seed，n=24；不能证明架构收益） |
| E018 | C1 自一致性：seed42 13/24 可评（11 次连接失败回退），seed43 24/24；ECE/corr 依赖 trace 中的 agreement | Observation | `reports/phase6_sc_20261023/`、`reports/phase6_sc43_20261024/`；trace 重建见实验审计 | Confirmed（仅 C1、两 seed；不是普遍校准结论） |
| E019 | Phase 4.2-R 真实链路 216 次调用中 191 次规则回退，服务仍可用 | Observation | 历史 raw 结果与诊断报告（现保存在仓库外本地归档）；公开报告保留摘要 | Confirmed（回退率事实，不是模型效果） |
| E020 | 离线固定评测（12 例）可重复：两次运行输出哈希一致 | Fact | `reports/delivery_eval/summary.json` / `.md`；`scripts/run_delivery_eval.py` | Confirmed |
| E021 | Docker 容器 acis-verify2 内 rules-only 评测（enriched.json 18 例、seed 7、judge_mode=rules、use_langgraph=True）录得 label_accuracy 0.888889、tool_router_recall 0.851852、tool_router_precision 0.439815、tool_router_exact 0.0 | Fact | `results/metrics.csv`：18 个 case 行 + 1 个 `__aggregate__` 汇总行，judge_total_tokens 合计 0；复算方式为排除 `__aggregate__` 后按 18 行取均值，四值逐一复现 | Confirmed（18 例、单 seed 7、rules 口径） |
| E022 | 同数据集同 seed 重跑（输出目录 `results/docker-verify/router-opt/`）录得 label_accuracy 0.888889、tool_router_recall 1.0、tool_router_precision 1.0、tool_router_exact 1.0（18 例全部 exact 命中）；本轮规则改动仅限 `acis/reasoning/planner/planner.py`（`_SENSOR_T_MIN=8.0`、`_SENSOR_T_MAX=35.0`、`_SENSOR_RH_MIN=40.0`、`_SENSOR_RH_MAX=70.0`、`_IRRIGATION_KEYWORDS`、`list(dict.fromkeys(tools))` 去重），Capability 7 项与评分口径未改 | Fact | `results/docker-verify/router-opt/metrics.csv` + `results/docker-verify/router-opt/summary.md`（声明 dataset 18 cases）；judge_mode=rules、0 judge token | Confirmed（**18 例标定结果，存在样本外泛化风险，不能外推为普遍路由质量**；该 1.0 与模拟传感器时段项绑定，跨时段复现会退化，见 E038） |
| E023 | 上述两次运行 label_accuracy 同为 0.888889，差异只出现在 tool_router 三项指标（recall 0.851852→1.0、precision 0.439815→1.0、exact 0.0→1.0） | Observation | 对比 `results/metrics.csv` 与 `results/docker-verify/router-opt/metrics.csv`；两次 case 集合相同（各 18 例 + `__aggregate__`），期望工具集合取自同一 enriched.json | Confirmed（同数据集同 seed 的一次前后对比，非消融设计，不含架构对照） |
| E024 | L2 三 seed（7 / 42 / 123）× C0 / C1 / C2 × 6 cases 的稳态表（rules-only、0 judge token）录得三配置 factor_coverage mean 0.2083、std 0.0000，factor_coverage_level 0.8333，factor_ece 0.7167，label_accuracy 0.8333，label_ece 0.1167，每配置 scored cases = 18，无 NaN / None | Fact | `results/l2-3seeds/stability_metrics.json`（`seeds`、`configs`、`factor_scored_cases`，精确值 0.20833333333333334）与 `results/l2-3seeds/stability_report.md`；生成命令 `python -m scripts.generate_stability_report --arm-root results/l2-3seeds --output results/l2-3seeds/stability_report.md --metrics-json results/l2-3seeds/stability_metrics.json` | Confirmed（rules-only；口径提醒：表中 factor_coverage 即旧报告的 accuracy） |
| E025 | 上表 std 全为 0.0000 是 rules-only 路径的必然产物——决策与 seed / 配置臂无关；该表**不能**用于跨 seed 稳定性结论 | Observation | 同一 `stability_metrics.json` 中 C0 / C1 / C2 逐项数值相同；`stability_report.md` 标注 `Coherence judge: rule engine`、`seeds: [7, 42, 123]` | Confirmed（受限结论：只证明命令链与产物可复现，不证明稳定性或配置优劣） |
| E026 | 镜像 `agri-acis-api:1.0.0`（镜像内无 git、无 matplotlib、无 pytest）与宿主 `.venv`（Python 3.13）上全量测试均为 519 passed / 2 skipped / 0 failed；2 个 skip 为仓库外 Phase 4 harness 缺失 | Fact | `docs/context/TEST_BASELINE.md` 基线表（收集用例数 519、宿主行、容器行）；复现：`python -m pytest -q`（容器内需先 `pip install pytest`） | Confirmed |
| E027 | `python -m ruff check acis tests scripts` 在宿主与瘦容器内均返回 All checks passed | Fact | `docs/context/TEST_BASELINE.md` 基线表 Ruff 行；复现：`.venv/Scripts/python.exe -m ruff check acis tests scripts` | Confirmed |
| E028 | CI 由三个 job 构成：lint（ruff）、tests（pytest）、web（typecheck + vitest），本轮本机 web 单测 12 passed | Fact | `.github/workflows/ci.yml`（job: Ruff / Pytest / Typecheck + Unit tests）+ `requirements-dev.txt`；12 passed 来自本轮本机 `npm --prefix web run test` 输出，未产出提交产物 | Confirmed（本地运行记录；远端 CI 是否已跑绿未核） |
| E029 | `scripts/init_datastores.py` 提供 --check / --dry-run / --run 三档，退出码 0 健康、1 前置条件或链路步骤失败、2 存储不可达、3 存储为空；实测 qdrant count=11、neo4j count=102252 | Fact | `scripts/init_datastores.py` docstring 与 argparse（`--check`、`--dry-run`、`--run`）；本轮 `--check` 实测输出，可重跑：`.venv/Scripts/python.exe scripts/init_datastores.py --check` | Confirmed（计数为当次存储快照，随文档增删而变） |
| E030 | `scripts/run_container_eval.py` 的执行序为 docker inspect 取容器 env → 空库守卫 → 容器内执行评测；实测空库守卫 exit 0 并完成 18 例评测 | Fact | `scripts/run_container_eval.py` docstring（守卫 exit 2 不可达 / 3 为空）+ 本轮实测输出；可重跑：`python -m scripts.run_container_eval -- python -m acis.evaluation.evals.runner --dataset acis/evaluation/benchmarks/datasets/enriched.json --seed 7 --output-dir results/docker-verify/launcher` | Confirmed（需本机存在运行中的模板容器） |
| E031 | 对外 MCP 收敛为单一入口：`agri-knowledge-graph`（9 工具）为唯一对外注册入口，`agri-knowledge`（5 工具）降为进程内；契约测试 8 例锁定工具集合、共享资源、签名一致与回退可用 | Fact | `docs/context/MCP_CONTRACT.md`（入口表 + 两份工具清单）；`tests/test_mcp_server_contract.py`（8 个 `def test_`）；复现 `python -m pytest tests/test_mcp_server_contract.py -q` | Confirmed |
| E032 | 旧债务状态已变更：[已解决] Docker 未验证 + 冷启动静默降级、[已解决] 无 git 环境下实验归档断言失败、[部分解决] 双 MCP server 并存 | Fact | `docs/context/KNOWN_DEBT.md:29`、`:40`、`:117`（均标注 2026-11-27） | Confirmed（债务状态登记，不是能力结论） |
| E033 | L2 三 seed（7 / 42 / 123）× C0 / C1 / C2 × 6 cases，真实 LLM Judge（deepseek-chat）稳态表：factor_coverage 均值 C0 0.7083±0.0589、C1 0.8056±0.0708、C2 0.7778±0.0856；factor_coverage_level C0 2.1111±0.2079、C1 2.3889±0.2833、C2 2.3333±0.2722；factor_ece C0 0.4597±0.1737、C1 0.4878±0.2273、C2 0.4117±0.0912（每配置 scored cases = 18，无 NaN / None） | Fact | `results/l2-llm/stability_metrics.json`、`results/l2-llm/stability_report.md`（`## 1c`）；生成命令 `python scripts/generate_stability_report.py --arm-root results/l2-llm --output results/l2-llm/stability_report.md --metrics-json results/l2-llm/stability_metrics.json`；std 为跨 seed 总体标准差（`pstdev`） | Confirmed（口径：C1 factor_coverage 领先 C0 约 +0.097，但 std 0.06–0.09，且逐 seed 排名翻转，**不构成**“完整架构更优”的结论） |
| E034 | 同一批运行中 C1 的诊断侧读数**没有**优势：label_accuracy C0 0.7778±0.0786、C1 0.7778±0.0786、C2 0.7222±0.0786；abstention_rate C0 5.5567%±7.8583、C1 5.5567%±7.8583、C2 11.1133%±7.8583；label_ece C0 0.3169±0.0743、C1 0.3133±0.1958、C2 0.3322±0.1049；逐 seed 上 C1 的 label_accuracy 为 0.6667 / 0.8333 / 0.8333（C0 为 0.8333 / 0.6667 / 0.8333） | Fact | 同上 `stability_report.md` `## 1` 表；逐 seed 值取自各臂 `results/l2-llm/seed<seed>/<arm>/runner/metrics.csv` 的 `__aggregate__.accuracy`（该列即 label_accuracy，见 `docs/context/METRICS_CONTRACT.md` §1 别名说明） | Confirmed（负面读数按原样入账：C1 仅在 factor 覆盖上领先，诊断准确率与 C0 持平，factor_ece 反而更高即校准更差） |
| E035 | 三 seed 共 54 个 (seed, arm, case) 运行全部由真实 LLM Judge 完成：judge_mode `deepseek` 54/54、`outcome=success` 54/54、fallback 0、`format_retries>0` 0 次、`retry_exhausted` 0 次；token 合计 539,869（seed 7 = 182,740，逐例 8,703–11,628） | Fact | 各臂 case JSON 的 `judge_runtime`（`outcome` / `token_usage.judge_total_tokens` / `format_retries` / `retry_exhausted`）；汇总脚本 `results/l2-llm/tools/summarize_3seeds.py`（本地产物，不入库）；`stability_report.md` `## 1a` 显示三配置 fallback rate 0.00% | Confirmed（token 为当次 API 计量，随 prompt 变化） |
| E036 | `scripts/run_challenge_evaluation.py` 与 `scripts/run_delivery_eval.py` 的 `main()` 此前未调用 `load_env()`，导致 `.env` 中的 Judge 凭据不生效、`--llm-judge` 静默回退 rules（`code=missing_credentials`）；现两个入口均在 `main()` 首行调用 `load_env()`（`acis/config.py:59` 用 `os.environ.setdefault`，不覆盖真实环境变量），并有单测锁定 | Fact | `scripts/run_challenge_evaluation.py:328` 起的 `main()`、`scripts/run_delivery_eval.py:508` 起的 `main()`；`tests/test_eval_cli_env.py`（模块导入不调用 + 两个 main 各调用一次，12 passed）；修复前后对照：同一容器内 1 例 `--llm-judge` 由 `fallback missing_credentials` 变为 `judge_mode=deepseek`、`token_usage.judge_total_tokens=11446` | Confirmed |
| E037 | M4-1 执行层落地且零行为改动：新增 `acis/reasoning/tool_router/executor.py`（`ToolExecutionResult` / `ToolRegistry` / `ToolExecutor` / `build_tool_executor`，默认未挂载、挂载后默认 `dry_run=True`），执行器关闭与 `ACIS_ENABLE_TOOL_EXECUTOR=1`（dry-run）两次同口径 E2E 的 `accuracy / confidence / recall / precision / exact` 逐位相同（0.888889 / 0.536111 / 0.870370 / 0.861111 / 0.722222） | Fact | `acis/reasoning/tool_router/executor.py`；`acis/core/orchestrator.py`（`_execute_tool_requests`、`last_tool_execution`）；`acis/observability/trace/collector.py`（`tool_execution` 为 additive 字段，未挂载时不写入）；`tests/test_tool_executor.py`（20 例）；两次运行目录 `results/docker-verify/m4-1/executor-off`、`results/docker-verify/m4-1/executor-dryrun` | Confirmed（宿主 543 passed / 2 skipped；容器 543 passed / 2 skipped / 0 failed） |
| E038 | `tool_router` 三项指标不是时段无关读数：`sensor_anomaly._tod(datetime.now().hour)` 在 6–18 点给 `temp=+3.0`、其余时段 `-2.0`，容器 `TZ=UTC` 使本机 22:00 落在 `+3.0` 窗口。同代码同 seed 三组 E2E：旧规则（`aec29f2` 的 `_derive_tools`）当前时段 0.8519 / 0.4306 / 0.0000；新规则当前时段 0.8704 / 0.8611 / 0.7222（5 例失配）；新规则把 `_tod` 进程内钉回 `+3.0` 得 1.0 / 1.0 / 1.0；三次 `label_accuracy` 均 0.888889 | Fact | `acis/reasoning/rule_engine/sensor_anomaly.py:20-24`（`_tod`）、`:36-40`（湿度耦合）；探针脚本（本地产物，不入库）`results/docker-verify/m4-1/tools/{replay_baseline_rules.py,pin_day_clock.py,pin_night_clock.py}`；运行目录 `results/docker-verify/m4-1/{baseline-hour,executor-off,pinned-day-clock,pinned-night-clock}` | Confirmed（**`exact=1.0` 属时段相关快照**；跨时段/跨机器不可直接相减，登记于 `KNOWN_DEBT.md`「评测口径」末条） |
| E039 | M4-2 传感器读数源可插拔且默认零回归：新增 `acis/perception/sensors/provider.py`（`SensorProvider` Protocol、`SensorReading`、`MockSensorProvider`、`HttpSensorProvider`、`get_sensor_provider`），`SensorAgent` 改为注入式 Provider；默认 `ACIS_SENSOR_PROVIDER=mock` 时 `evidence` 键集与改造前一致（仅 `reading`/`anomaly`），容器内同口径 E2E 读数与 M4-1 当前时段完全一致（accuracy 0.888889、confidence 0.536111、recall 0.870370、precision 0.861111、exact 0.722222） | Fact | `acis/perception/sensors/provider.py`（reason codes `sensor_http_timeout`/`sensor_http_error`/`sensor_invalid_payload`/`sensor_config_invalid`）；`acis/agents/sensor_agent.py:12`（`self.provider.read`）；`tests/test_sensor_provider.py`（31 例）；运行目录 `results/docker-verify/m4-2-sensor/e2e` | Confirmed（宿主与容器均 574 passed / 2 skipped / 0 failed；`HttpSensorProvider` 的异常路径全部回退 mock 且不抛异常；检测三层仍读模拟器，见 `KNOWN_DEBT.md`「可靠性 / 诊断」末条） |
| E040 | M4-3 API 多 Key + Scope 鉴权：`ACIS_API_KEYS`（JSON map/list，key ASCII ≥32）优先于 `ACIS_API_KEY`；`admin`/`*` 通配，`require_scope` 依赖对每条业务路由生效（`diagnose:read` = GET /decisions*，`diagnose:write` = POST /diagnose、POST /images、feedback/outcome），缺失/错误 Key → 401（含 `WWW-Authenticate: Bearer`），Key 有效缺 Scope → 403 且 detail 写明 scope 名；`/health` 恒 200 并回报 `auth_mode`/`auth_configured`，未配置多 Key 时保留旧单 Key 与 `/session` 行为，`ACIS_REQUIRE_AUTH` 无 Key 时 fail closed；明文 Key 不进日志/响应 | Fact | `acis/api/auth.py`（`Scope`/`ApiCredential`/`AuthPolicy`/`load_auth_policy`/`authenticate_identity`/`authenticate_request`/`require_scope`）；`acis/api/app.py`（mode 感知中间件 + `Depends(require_scope(...))`、`/health` 公开化）；`tests/test_api_auth.py`（22 例）；容器探针 `results/docker-verify/m4-3/probe_container_auth.py`（health 200 / 无 Key 401 / 错 Key 401 / read 200 / read→feedback 403 `missing required scope: diagnose:write` / admin Bearer 200 / admin feedback 200） | Confirmed（宿主与容器均 596 passed / 2 skipped / 0 failed；`ruff` 全绿） |

## 数据来源

- Phase 2：`results/experiments/phase2_multiseed__20260808_143600/`（本地运行目录，不公开）；
  enriched.json SHA-256 `5efc214f7fd8204793df649a2003348f85e1d8e78229babd375e93fea424abe8`。
- Phase 4 可靠性/指标契约：`reports/phase4_evaluation_reliability_repair.md`、
  `reports/phase4_evaluation_metric_contract_audit.md`、`reports/phase4_judge_recovery_20261019/`。
- Phase 6：`reports/phase6_baseline_20261023/`、`reports/phase6_sc_20261023/`、
  `reports/phase6_sc43_20261024/`、`reports/phase6_redesign_20261023/`。
- C0/C1/C2 指标审计：`reports/experiment_audit_20261024.md`。
- 2026-11-27 rules-only 路由基线与优化后重跑（E021–E023）：`results/metrics.csv`、
  `results/docker-verify/router-opt/metrics.csv` + `summary.md`（本地产物，不入库；18 例标定，存在泛化风险）。
- 2026-11-27 L2 三 seed 稳态表（E024–E025）：`results/l2-3seeds/stability_metrics.json`、
  `stability_report.md`、`seed7/`、`seed42/`、`seed123/`（rules-only，0 judge token）。
- 2026-11-27 容器与门禁（E026–E031）：`docs/context/TEST_BASELINE.md`、`docs/context/MCP_CONTRACT.md`、
  `.github/workflows/ci.yml`、`scripts/init_datastores.py`、`scripts/run_container_eval.py`。

## 公开边界

- 非技术个人材料、内部交付审计、AI 会话归档与 AG-DISTILL 支线已移出公开仓库；
  需要复核时从仓库外本地归档恢复，不把候选知识当作已验证知识。
- 历史报告中的 `accuracy` 一律先确认口径；无法确认的不用作“诊断准确率”证据。

| E041 | M4-4 双 MCP 归一：`acis/knowledge/rag/knowledge_base.py` 移除 `FastMCP("agri-knowledge")`、5 个 `@mcp.tool`、`@mcp.resource("knowledge://diseases")` 与 `mcp.run()`，转为纯进程内模块（`search_disease`/`get_disease_info`/`get_farming_guide`/`get_optimal_conditions`/`diagnose_and_advise`/`list_all_diseases` 全部保留，`retriever.py` 与专家 Agent 调用点零改动）；`acis/knowledge/kg/mcp_server.py`（`agri-knowledge-graph`，9 工具 + 单一 `knowledge://diseases`）为知识域唯一 MCP 入口；全仓 `FastMCP(...)` 只剩 `agri-knowledge-graph` 与独立感知域 `vision-perception`；旧入口 `python -m acis.knowledge.rag.knowledge_base` 打印弃用提示并以 rc=2 退出，读取 `knowledge_base.mcp` 抛 `AttributeError` 指向 KG | Fact | `acis/knowledge/rag/knowledge_base.py:1-7`（模块 docstring）、`acis/knowledge/rag/knowledge_base.py:613-627`（`__getattr__` 613-620 + 弃用入口 622-627）；`docs/context/MCP_CONTRACT.md` §1–§5；`tests/test_mcp_server_contract.py`（14 例） | Confirmed（宿主与容器均 602 passed / 2 skipped / 0 failed；`ruff` 全绿） |

## 如何复核（E021–E041）

全部命令在仓库根执行（Windows + git bash；Python 用项目 `.venv`，读 JSON 一律 `encoding='utf-8'`）。

```bash
# 1) 数据存储就绪（exit 0 健康 / 1 前置条件失败 / 2 不可达 / 3 为空）；E029
.venv/Scripts/python.exe scripts/init_datastores.py --check

# 2) 容器内单次评测（先 docker inspect 取 env，再过空库守卫）；E030
python -m scripts.run_container_eval -- \
    python -m acis.evaluation.evals.runner \
    --dataset acis/evaluation/benchmarks/datasets/enriched.json \
    --seed 7 --save-traces --output-dir results/docker-verify/launcher

# 3) 由各臂 case 产物重建三 seed 稳态表；E024 / E025
python -m scripts.generate_stability_report \
    --arm-root results/l2-3seeds \
    --output results/l2-3seeds/stability_report.md \
    --metrics-json results/l2-3seeds/stability_metrics.json

# 4) 真实 LLM Judge 三 seed 三配置（每 seed 约 18 万 token；需 .env 里的 DEEPSEEK_API_KEY）；E033–E035
for s in 7 42 123; do
  docker run --rm --network acis-verify2_default \
      -v "E:/knowledge_database/ACIS:/app" -w /app \
      --env-file results/l2-llm/env.txt \
      -e PYTHONIOENCODING=utf-8 -e PYTHONPATH=/app -e NO_PROXY= -e no_proxy= \
      --entrypoint sh agri-acis-api:1.0.0 -lc \
      "python -m scripts.run_challenge_evaluation --output-dir results/l2-llm/seed$s --seed $s --max-cases 6 --llm-judge --force"
done
# env.txt 由 docker inspect acis-verify2-api-1 过滤 NEO4J_/QDRANT_ 得到，含密码，用完即删
python scripts/generate_stability_report.py \
    --arm-root results/l2-llm \
    --output results/l2-llm/stability_report.md \
    --metrics-json results/l2-llm/stability_metrics.json

# 5) 全量与门禁；E026 / E027 / E031 / E036
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m ruff check acis tests scripts
.venv/Scripts/python.exe -m pytest tests/test_mcp_server_contract.py -q
.venv/Scripts/python.exe -m pytest tests/test_eval_cli_env.py -q   # E036
.venv/Scripts/python.exe -m pytest tests/test_tool_executor.py -q      # E037（执行器默认未挂载）
.venv/Scripts/python.exe -m pytest tests/test_sensor_provider.py -q     # E039（默认 mock 与旧输出一致）
.venv/Scripts/python.exe -m pytest tests/test_api_auth.py -q           # E040（401/403/200 与向后兼容）
.venv/Scripts/python.exe -m pytest tests/test_mcp_server_contract.py -q # E041（知识域唯一 MCP 入口 + RAG 进程内回归）
```

复算 E021–E023 的四个指标（排除 `__aggregate__` 汇总行后取 18 行均值）：

```bash
.venv/Scripts/python.exe - <<'PY'
import csv
for p in ('results/metrics.csv', 'results/docker-verify/router-opt/metrics.csv'):
    rows = [r for r in csv.DictReader(open(p, encoding='utf-8')) if r['case_id'] != '__aggregate__']
    f = lambda k: sum(float(r[k]) for r in rows) / len(rows)
    print(p, len(rows), f('accuracy'), f('tool_router_recall'), f('tool_router_precision'), f('tool_router_exact'))
PY
```

预期：前一份 18 0.888889 0.851852 0.439815 0.0；后一份 18 0.888889 1.0 1.0 1.0（脚本打印全精度浮点，上述为 6 位小数舍入）。
注意：`results/` 为本地运行产物、不入库，缺失时需按第 2 步重跑；18 例结果只作标定记录，不外推。