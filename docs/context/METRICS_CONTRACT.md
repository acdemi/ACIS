# METRICS_CONTRACT · 评测指标口径契约

> 本文件是口径唯一事实源；改口径必须同时改本文件与 `tests/test_stability_metric_contract.py` / `tests/test_tool_router_metrics.py`。
>
> 覆盖：`acis/evaluation/evals/metrics.py`（per-case 与 aggregate）、`acis/evaluation/evals/capability_metrics.py`（Capability 7 项）、`scripts/generate_stability_report.py`（稳定性报告）、`acis/evaluation/openmetaphysics/evaluation/challenge_scorer.py`（ECE / abstention）。行号基于 2026-11-27 工作树；漂移后按符号名定位。全局规则见根目录 `AGENTS.md`，本文件不复述。

## 0. 读法约定

- **per-case**：单条 `CaseMetrics`（`acis/evaluation/evals/metrics.py:28-54`）。**aggregate**：`aggregate_metrics`（`metrics.py:117-162`）。
- **跳过**在本文件一律指「该值记 `None`，且不进分母」，不是记 0。`_mean` 对空列表返回 `None`（`metrics.py:349-350`），报告层渲染为 `–`（`scripts/generate_stability_report.py:128-129`）。
- 所有 rate / average 都是 **per-case macro**：先逐案取值，再对该指标的**非空取值集合**取算术平均；不是把命中数与样本数汇总成全局 micro 集合。
- 指标值可以是 `None`，`aggregate_metrics` 的返回类型因此是 `dict[str, float | int | None]`（`metrics.py:117`）；`judge_mode` / `use_langgraph` 两项不是数值。

### 0.1 文件名简写（正文只写文件名时按此表解析）

| 简写 | 仓库路径 |
|---|---|
| `metrics.py` | `acis/evaluation/evals/metrics.py` |
| `capability_metrics.py` | `acis/evaluation/evals/capability_metrics.py` |
| `report.py` | `acis/evaluation/evals/report.py` |
| `runner.py` | `acis/evaluation/evals/runner.py` |
| `generate_stability_report.py` | `scripts/generate_stability_report.py` |
| `challenge_scorer.py` | `acis/evaluation/openmetaphysics/evaluation/challenge_scorer.py` |
| `decision.py` | `acis/core/decision.py` |
| `capabilities.py` | `acis/evaluation/benchmarks/capabilities.py` |

本文件只使用上表内的文件名；表外文件名一律视为错误引用。

## 1. 主表：`acis/evaluation/evals/metrics.py`

| 指标 | 定义 | 代码位置 | 缺失值处理 |
|---|---|---|---|
| `cases` | 传入 `aggregate_metrics(rows)` 的行数，即本次评测全部用例数 | `metrics.py:127` | 空输入为 `0` |
| `scored_cases` | `accuracy is not None` 的行数，即「有真值且有 decision」的用例数 | `metrics.py:125,128`；判定 `metrics.py:207-210` | 无真值或无 decision 的用例不入分母；全不可评为 `0` |
| `label_accuracy` | 逐案 0/1 的均值：真值为 `证据不足`/`ABSTAIN` 时要求实际弃答，否则要求真值标签出现在决策文本中 | `metrics.py:129` + `metrics.py:207-210` + `acis/core/decision.py:62-72` | 分母只含 `scored_cases`；空集为 `None` |
| `accuracy` | `label_accuracy` 的兼容别名，同一表达式（值恒等），代码注释写明 prefer `label_accuracy` | `metrics.py:130` | 同 `label_accuracy` |
| `average_confidence` | 逐案 `judge.confidence` 的均值；取值先经 `validate_confidence` 校验为 `[0,1]` 内有限数 | `metrics.py:82-89,131-133`；`acis/core/decision.py:75-101` | 无 judge 事件或无 confidence 的用例跳过；**越界/非数抛 `ValueError`，整次评测失败，不静默跳过**；空集为 `None` |
| `average_runtime` | 逐案 wall-clock 秒的均值；秒数由 runner 用 `time.perf_counter()` 测得，入 `CaseMetrics` 前取 `max(0.0, runtime_seconds)` | `metrics.py:97,134`；测量点 `acis/evaluation/evals/runner.py:211-213` | 无缺失：不走 runner 计时时为 `0.0`，仍入分母 |
| `planner_usage` | 逐案 1.0/0.0：Trace `metrics` 阶段 payload 的 `planner.enabled` 为真记 1；均值 = planner 开启用例占比 | `metrics.py:72,98,135` | 无 `metrics` 事件 → `0.0`，仍入分母 |
| `tool_usage` | 逐案 1.0/0.0：`tool_router.requests > 0` 记 1；均值 = 有派发的用例占比 | `metrics.py:73-74,99,136` | 无 `tool_router` 事件 → requests 计 `0` → `0.0`，仍入分母（与 §2 三指标的跳过语义不同） |
| `tool_router_cases` | `tool_router_recall is not None` 的行数，即同时具备 `expected_tools` 与可用 `tool_router` payload 的用例数 | `metrics.py:137-139` | 为 0 时仍报 `0`，不报 `None` |
| `tool_router_recall` / `tool_router_precision` / `tool_router_exact` | 见 §2 | `metrics.py:140-152` | 见 §2 |
| `memory_hits` | Trace `memory` 阶段中 `payload.confidence >= 0.5` 的事件**计数总和**（不是比例） | 阈值 `metrics.py:23`；计算 `metrics.py:213-218`；聚合 `metrics.py:153` | 无 `memory` 事件 → `0`；缺 `confidence` 字段按 `0.0`（即不计命中） |
| `debate_rounds` | 逐案轮数：`debate_on=False` 恒 `0`；否则初值 `1`，从 `debate` 事件 `consensus` 文本匹配 `【多轮辩论·第N轮】` 取最大 N；聚合为**均值**（不是总和） | 正则 `metrics.py:25`；计算 `metrics.py:221-230`；聚合 `metrics.py:154` | 无 `debate` 事件且 `debate_on` → `1` |
| `counterfactual_count` | 遍历**全部** events，payload 含 `counterfactual` 或 `counterfactual_observations` 即 +1；聚合为总和 | `metrics.py:233-241,155` | 无 → `0` |
| `collective_omission_count` | `judge.judge_analysis.collective_omission.ignored_candidates` 的长度；聚合为总和 | `metrics.py:244-247,156-158` | 无 judge 事件或缺该结构 → `0`（缺结构按「未发生」处理，属已知宽松口径） |
| `judge_total_tokens` | 逐案 `judge.token_usage.judge_total_tokens` 之和 | `metrics.py:75,106,159` | 缺失 → `0`；rules 模式恒 `0`（不是 `None`） |
| `judge_mode` | 字符串摘要：逐案取 `judge_mode`，`rules` 且 `judge_analysis.judge_runtime.outcome == "fallback"` 记为 `rules(fallback)`；多值按排序后的 `mode:count` 拼接，单值直出 | 单案 `metrics.py:77,331-336`；聚合 `metrics.py:307-318` | 无 judge 事件 → 空串，不计入计数；全部为空 → `""` |
| `use_langgraph` | `judge_analysis.orchestration_runtime.mode == "rules_fallback"` 强制 `False`，否则用 runner 传入的 `orchestrator._compiled_graph is not None` | 解析 `metrics.py:339-346`；传入 `acis/evaluation/evals/runner.py:218`；聚合 `metrics.py:321-328` | 全为 `None` → `None`；混合 → `"mixed"` |

`per-case` 字段与聚合键名不完全同名：`CaseMetrics` 用 `accuracy`/`confidence`/`runtime_seconds`（`metrics.py:36-38`），聚合输出用 `label_accuracy`/`average_confidence`/`average_runtime`。

## 2. tool_router 三指标（macro，None 不入分母）

**期望侧**：dataset case 的 `expected_tools` → runner `_expected_tools(case)`（`acis/evaluation/evals/runner.py:224,234-239`，非 list 返回 `None`）→ `compute_trace_metrics(expected_tools=…)` → `_expected_tools` 归一化：仅接受 list/tuple、`str().strip()`、去空、**保序去重**（`metrics.py:250-259`）。

**实际侧**：第一条 `tool_router` 事件的 `payload["requests"][*]["tool_name"]`，保序去重（`metrics.py:262-280`）。两种情形返回 `None`：没有 `tool_router` 事件；legacy payload 只有 `requests` 整数计数而非请求序列（`metrics.py:272-274`）。

**计算**（`metrics.py:283-304`）：令 `matched = expected_set & actual_set`

- `recall = |matched| / |expected_set|`
- `precision = |matched| / |actual_set|`，`actual_set` 为空时记 `None`（`metrics.py:302`）
- `exact = 1.0` 仅当两个集合相等，否则 `0.0`（`metrics.py:303`）

**缺失处理**：`actual is None or not expected` → 三值全 `None`（`metrics.py:295-296`），不记 0、不入分母，`tool_router_cases` 也不加一。

**macro 确认**：聚合对逐案值取均值（`metrics.py:140-152`），不是先并集再算全局 micro。三个均值的**分母各自独立**：

- recall / exact 的分母 = recall 非空行数 = `tool_router_cases`；
- precision 的分母可以更小——一条都没派发时 `recall = 0.0`、`exact = 0.0` 但 `precision = None`（`metrics.py:300-303`；用例见 `tests/test_tool_router_metrics.py:107-112`）；
- 因此「precision 均值」与「recall 均值」不是同一批用例上的对比，引用时必须同时写出各自的 N。

**两处口径细节**：

1. `acis/evaluation/evals/report.py:123-124` 曾把该分母的展示文案写作 `cases with expected_tools`，而实际条件是 recall 非空（还需可用 payload）；2026-11-27 已改为 `cases with routing metrics`。引用分母时仍以 `metrics.py:137-139` 为准。
2. 归一化只做去重与去空白，不做同义词映射；`expected_tools` 与 `tool_name` 必须是同一字符串才会命中。

契约测试覆盖：部分命中 `tests/test_tool_router_metrics.py:55-65`、完全命中 `:68-77`、无 expected `:80-89`、无 stage / legacy 计数 `:92-104`、空派发 `:107-112`、CSV/Markdown 列 `:115-145`。

## 3. Capability 7 项（0/1 打分，研究口径）

7 个键恒为 `Capability` 枚举值（`acis/evaluation/benchmarks/capabilities.py:16-25`），`compute_capability_scores` 一次返回全部 7 键（`capability_metrics.py:59-71`）；每项只返回 `0.0` 或 `1.0`（`capability_metrics.py:9-11`）。

| 能力 | 记 1.0 的条件 | 代码位置 |
|---|---|---|
| `information_gathering` | `planner.enabled` 为真，且 planner 的 `goal`/`steps` 或 `judge.action_plan` 任一文本含 `INFO_REQUEST_KEYWORDS`（询问/补充/检查/送检…） | `capability_metrics.py:101-111`；关键词表 `:39-53` |
| `knowledge_retrieval` | `_memory_hits(trace) >= 1`，即复用 `MEMORY_HIT_CONFIDENCE = 0.5` 的命中计数 | `capability_metrics.py:114-115`；`metrics.py:23,213-218` |
| `conflict_resolution` | 存在 `debate` 事件且 `critic.triggered` 为真 | `capability_metrics.py:118-123,168-170` |
| `counterfactual_reasoning` | `_counterfactual_count(trace) >= 1` | `capability_metrics.py:126-127`；`metrics.py:233-241` |
| `uncertainty_quantification` | 证据不足时 `confidence <= 0.7` 记 1；否则 `confidence >= 0.5` 记 1 | `capability_metrics.py:130-134`；阈值 `:33,36`；证据不足判定 `:189-198` |
| `multi_step_planning` | `planner.enabled` 为真且 `steps` 长度 `>= 2` | `capability_metrics.py:137-141` |
| `sensor_cross_validation` | 传感器 claim 含「异常」且 `judge_analysis.sensor_readings` 非空，或 `tool_router` 请求里含 `sensor_verify` | `capability_metrics.py:144-155` |

「证据不足」的判定：`case.ground_truth == "证据不足"`，或任一事件 payload 的 `agent == "病理Agent"` 且 claim 含 `病理证据不足`（`capability_metrics.py:189-198`）。

**聚合语义**：`aggregate_capability_scores` 在 **`acis/evaluation/evals/metrics.py:165-189`**（不在 `capability_metrics.py`）。遍历每个出现在任一 `capability_scores` 的键，返回

- `average`：该键逐案取值的均值（0/1 → 通过率）；无值 → `None`（`metrics.py:184`）
- `cases`：携带该键的行数（`metrics.py:185`）
- `positive`：取值 `> 0` 的行数（`metrics.py:186`）

`compute_capability_scores` 恒返回 7 键，所以正常路径下每项的 `cases` 都等于参与评分用例数；只有外部构造的 `CaseMetrics`（如 `capability_scores={}`，`metrics.py:105`）才会缺键。消费者：`acis/evaluation/evals/report.py:161`、`acis/evaluation/experiments/manager.py:121-123`。

**declared 口径**：`declared_capabilities` 读 `metadata.capabilities`，回退 case 级 `capabilities`（`capability_metrics.py:74-85`）；`declared_capability_satisfaction` 返回 `{capability: scores.get(capability, 0.0) > 0.0}`，只含已声明键，未评分按 `0.0`（`capability_metrics.py:88-93`）。

> 评分口径属研究口径：0/1 阈值、`INFO_REQUEST_KEYWORDS`、`UNCERTAINTY_CONFIDENCE_MAX = 0.7`、`CONFIDENT_CONFIDENCE_MIN = 0.5` 的取值都是研究约定。**本文件只记录，不改变**；改动前须评审（§7）。

## 4. 稳定性报告：`scripts/generate_stability_report.py`

两层聚合：逐案 `_case_metrics`（`scripts/generate_stability_report.py:132-176`），逐 seed-配置 `aggregate_scored`（`scripts/generate_stability_report.py:194-254`）。本节正文中以 `:N` 开头的引用，文件均是该脚本。

| 输出键 | 定义 | 代码位置 |
|---|---|---|
| `label_accuracy` | 逐案 `decision_correctness` 的 0/1 均值；分母 = 有 ground truth 且有 decision 的用例 | `scripts/generate_stability_report.py:149-153`、`scripts/generate_stability_report.py:212-216`、`scripts/generate_stability_report.py:241` |
| `accuracy` | **factor coverage**（不是诊断准确率）：逐案 `calc_factor_scores` 的 coverage 均值 | `scripts/generate_stability_report.py:142-147`、`scripts/generate_stability_report.py:210`、`scripts/generate_stability_report.py:242` |
| `factor_coverage` | 与 `accuracy` 同值，显式命名 | `scripts/generate_stability_report.py:251` |
| `coherence` | 0-3 量化覆盖率 level 的均值（legacy 名） | `scripts/generate_stability_report.py:165`、`scripts/generate_stability_report.py:211`、`scripts/generate_stability_report.py:249` |
| `factor_coverage_level` | 与 `coherence` 同值 | `scripts/generate_stability_report.py:252` |
| `ece` | factor 级 ECE（legacy 名） | `scripts/generate_stability_report.py:238`、`scripts/generate_stability_report.py:243` |
| `factor_ece` | 与 `ece` 同值 | `scripts/generate_stability_report.py:253` |
| `label_ece` | 标签级 ECE | `scripts/generate_stability_report.py:239`、`scripts/generate_stability_report.py:250` |
| `abstention_rate` | 弃答用例占比 ×100，保留 2 位小数 | `scripts/generate_stability_report.py:235-237`、`scripts/generate_stability_report.py:244-248` |

名字对照表是 `METRIC_LABELS`（`:76-86`），显式 factor 组是 `FACTOR_METRICS`（`:91-95`），报表列是 `METRICS`（`:99-106`），排序键与方向是 `RANK_METRICS`（`:67-72`）/ `METRIC_DIRECTION`（`:110-115`）。**必须按表对照，不要按 `accuracy` 字面理解。**

**分母（两级）**：

- `aggregate_scored` 的每个指标先**跨 case** 求均值，得到「某 config 某 seed」的一个数（`:210-254`）。
- `build_metrics_payload`（`:257-291`）为每个 config 逐 seed 调一次 `aggregate_scored` 并把该值追加进列表（`:273-280`），再用 `_mean`/`_std`（`:118-125`）**跨 seed** 汇总。
- `_std` 是 `statistics.pstdev`，即**总体标准差**（除以 n，不是 n-1）；`_mean` 是 `statistics.fmean`，自动剔除 `None`。
- 某 config 在某 seed 无记录时 `continue`（`:275-276`），该 seed 不入平均 → 分母 = 有记录且指标可算的 seed 数。
- `factor_scored_cases`（`:281,286`）与报告 §1c 的 `scored cases` 列（`:616-624,644-648`）是跨 seed 的 coverage 非空用例**计数和**，不是均值。
- ECE 的分母是「coverage / label_correct 与 confidence 同时存在」的用例（`:217-234`），所以 `factor_ece` / `label_ece` 的分母可以小于 `accuracy` / `label_accuracy` 的分母。

**N/A 分支**：

- `aggregate_scored([])` 返回 9 个键全 `None`（`:198-209`）；`_mean`/`_std` 对全空列表返回 `None`（`:120,125`）。
- 表格对 `None` 打印 `–`（`:128-129,568-571`），不是 `0`（0 与「未测」不可互换）。
- 全部 config 都没有 `expected_key_factors` 时，§1c 追加 `factor_coverage: N/A — no expected_key_factors in the input records ...`（`:649-657`），脚本仍正常结束。

契约测试：label/factor/fallback 分离 `tests/test_stability_metric_contract.py:39-46`、legacy 文案 `:49-59`、缺 confidence 不计入校准 `:63-69`、显式 factor 键同值 `:72-76`、无 factors → N/A `:79-93`、metrics JSON `:96-101`。

## 5. 两条已知口径陷阱

### 5a 历史报告里的 `accuracy` 有时指 factor coverage

- 稳定性报告的 `accuracy` 就是 factor coverage（`scripts/generate_stability_report.py:242`），`METRIC_LABELS` 直接写 `factor_coverage (legacy accuracy)`（`scripts/generate_stability_report.py:78`）。
- 台账口径提醒：`docs/context/EVIDENCE_LEDGER.md:6`、条目 E013（`docs/context/EVIDENCE_LEDGER.md:19`：`accuracy=1.00 / factor coverage=0.00 / coherence=0` 三元组源于指标契约缺陷）、引用规则「历史报告中的 `accuracy` 一律先确认口径」（`docs/context/EVIDENCE_LEDGER.md:60`）；`docs/context/KNOWN_DEBT.md:72-75`。
- 台账是追加型的，行号会随新条目漂移：引用时以条目 ID（E013/E017/E018 等）为准，行号只作当下定位。
- 而 `metrics.py:129-130` 的 `label_accuracy`/`accuracy` 是**诊断准确率**。同一个词在两套报告里指两件事——这是主要混淆源。
- 引用规则：先确认来源键（`label_accuracy` 还是 `factor_coverage`）、脚本、数据集，再引用；无法确认就不当诊断准确率使用。

### 5b ECE 分箱边界：`int(conf / bin_size)` 使边界值落入较低箱

- 实现：`acis/evaluation/openmetaphysics/evaluation/challenge_scorer.py:114-167`；`ECE_BINS = 10`（`:57`）；`bin_size = 1.0 / bins`（`:149`）；箱号 `min(bins - 1, int(confidence / bin_size))`（`:154`）。
- 后果：浮点除法向下取整，边界值进**较低**箱。实测 `0.3/0.1 = 2.9999999999999996 → int → 2`，即 conf=0.3 落入 `[0.2,0.3)`；`0.7/0.1 = 6.999999999999999 → 6`，即 `[0.6,0.7)`。
- 已知差异：C1 报告值 0.339，用 committed scorer 复算得 **0.3758**，差异全部来自上述分箱（`reports/experiment_audit_20261024.md:40`；`docs/context/KNOWN_DEBT.md:76-78`）。修分箱会改动历史数字，须单独评估。
- 相关缺失语义：无正确性标签的样本被排除，全无标签返回 `None`（`:139-148`）——「未测」不等于「校准完美」；置信度非有限或越界直接抛 `ChallengeScoringError`（`:142-145`）。
- 逐箱加权形式：`error += (count/total) * |acc - conf|`（`:158-167`），返回值 `round(error, 6)`。

## 6. 不可引用的说法

| 说法 | 在什么条件下不成立 |
|---|---|
| 「完整架构优于基线」/「C1 优于 C0」 | 现有证据是 C1 未优于 C0、R3 排名跨 seed 翻转（`docs/context/KNOWN_DEBT.md:81-83`）；Phase 6 仅 C1 两个 seed、seed42 仅 13/24 可评（`docs/context/EVIDENCE_LEDGER.md:24`，E018）。只能表述为待验证。 |
| 「accuracy 上升到 X」 | 未注明键名（`label_accuracy` 还是 `factor_coverage`）、数据集、seed 数、`judge_mode` 时不可引用（§5a）；分母不同的两个均值不可直接并列。 |
| 「tool_router precision/recall 达到 1.0，路由问题已解决」 | 该数字来自 18 例 enriched、seed 7、rules 路径的标定（`docs/context/KNOWN_DEBT.md:61-70`）；precision 分母不含空派发用例（§2）；跨数据集与真实传感器未验证。 |
| 「ECE = 0.339」（或任何单一 ECE 数字而不写分箱口径） | 与 committed scorer 的 0.3758 不一致，见 §5b；引用须注明分箱口径或用 committed 值。 |
| 「Capability 平均 X ⇒ 系统具备该能力」 | 0/1 打分只是研究口径下的行为证据（§3），不是能力认证；未标注场景不在分母内，`tool_router` 路由退化也尚未进入 Capability 评分（`docs/context/KNOWN_DEBT.md:60`）。 |
| 「Judge 结果可信」 | 历史 Phase 4.2-R 出现 191/216 次连接失败回退（`docs/context/KNOWN_DEBT.md:87-88`）；必须同时给出 `judge_mode` 与回退计数，单看准确率不足以支撑。 |
| 「memory_hits = 3，说明有 3 次有效检索」 | 它只是 `confidence >= 0.5` 的 memory 事件计数（`metrics.py:20-23,213-218`）；置信度由 Agent 自报，不是检索质量评估。 |
| 未注明口径的任意指标对比 | 至少缺数据集、seed、`judge_mode`、是否 rules-only 之一即不可引用（`AGENTS.md` §4 输出要求）。 |

## 7. 口径变更流程

1. **登记**：先在 `docs/context/KNOWN_DEBT.md` 增条目，写清旧口径、新口径、受影响的历史报告；台账只追加有来源条目（`docs/context/README.md:16`）。影响证据结论时，同时在 `docs/context/EVIDENCE_LEDGER.md` 增/改条目。
2. **评审门槛**：冻结数据集（`acis/evaluation/benchmarks/datasets/*.json`、`challenge_set_v1.json`）与 `Capability` 7 项评分口径属研究口径，改动前须先说明并获确认（`AGENTS.md` 红线 4；`acis/evaluation/AGENTS.md`）。
3. **代码与测试同改**：改 `metrics.py` → 同步 `tests/test_metrics.py`、`tests/test_tool_router_metrics.py`；改 `capability_metrics.py` → 同步 `tests/test_capability_metrics.py`；改 `generate_stability_report.py` → 同步 `tests/test_stability_metric_contract.py`。三处都必须回填本文件的表格与 `file:line`。
4. **兼容优先**：历史键名（`accuracy`/`ece`/`coherence`）保留，或新增显式键而不原地改语义（`generate_stability_report.py:88-95` 的做法）；否则历史报告与脚本静默错位。
5. **历史数字**：重算或加注，不得静默覆盖 `reports/` 已提交证据（`AGENTS.md` 红线 9）。
6. **收尾判据**：本文件表格 + 受影响测试 + 台账条目三者一致，才算口径变更完成；只改代码不改本文件视为未完成。

## 8. 核对锚点（可直接 grep 复现）

| 断言 | 锚点 |
|---|---|
| `MEMORY_HIT_CONFIDENCE = 0.5` 且判定用 `>=` | `acis/evaluation/evals/metrics.py:23,217` |
| `accuracy` 是 `label_accuracy` 的兼容别名 | `acis/evaluation/evals/metrics.py:130` |
| tool_router 缺失即 `None`、不入分母 | `acis/evaluation/evals/metrics.py:295-296` |
| precision 在空派发时为 `None` | `acis/evaluation/evals/metrics.py:302` |
| Capability 恒返回 7 键 | `acis/evaluation/evals/capability_metrics.py:59-71` |
| 证据不足双阈值 0.7 / 0.5 | `acis/evaluation/evals/capability_metrics.py:33,36` |
| `aggregate_capability_scores` 的 average/cases/positive | `acis/evaluation/evals/metrics.py:183-187` |
| 稳定性报告 `accuracy` = factor coverage | `scripts/generate_stability_report.py:242` |
| std 为总体标准差、跨 seed | `scripts/generate_stability_report.py:123-125,283` |
| ECE 箱号 `int(confidence / bin_size)` | `acis/evaluation/openmetaphysics/evaluation/challenge_scorer.py:154` |
