# Known Technical Debt

> 仅登记当前项目仍存在、且会影响复现/结论可信度的问题；历史 Sprint 细节已移出公开树。
> 更新：2026-11-28（M4-4：双 MCP 归一，知识域只剩 `agri-knowledge-graph` 一个对外 server，RAG 侧转为纯进程内模块；M4-3：API 多 Key + Scope 鉴权已落地，遗留见「安全 / 鉴权」末条；M4-2：传感器读数源已可插拔，默认 mock 与改造前字节一致；检测三层仍只读模拟器，见「可靠性 / 诊断」末条）。上一版补 L2 三 seed × 三配置真实 LLM Judge 读数与 C1 的负面结论；入口 `load_env()` 缺口已修；复核 `tool_router` 时发现评测结果随模拟传感器时段项漂移，见「评测口径」末条；v1.0.1 第二波已收口 Neo4j/factor-coverage 静默失败、TEST_BASELINE 时段标注、`.env.example` 配置补全、CI 最小权限与 API 版本动态化。
> 上一版：2026-11-27（Docker 实测与冷启动守卫、无 git 归档降级、`tool_router` 过度派发收敛；更正"测试与环境"条目并补充评测/消融缺口与 NO_PROXY 环境陷阱）。

## 测试与环境

- **沙箱权限口径（非业务回归）**：本机受限沙箱下 `python -m pytest`（`tmp_path` 建目录报
  `WinError 5`）与 `npm --prefix web run test`（esbuild `spawn EPERM`）必然失败，属权限限制而非
  业务断言失败，需用 `danger-full-access` 执行；`python -m ruff check` 与
  `npm --prefix web run typecheck` 在受限模式下即可通过。2026-11-27 非受限实测：
  **602 passed / 2 skipped / exit 0**（`tests/` 共 47 个测试文件；2 个 skip 为
  `test_phase4_harness_runtime.py`、`test_phase4_reliability.py` 的模块级 skip）。
  测试数字与门禁命令的唯一事实源是 `docs/context/TEST_BASELINE.md`（含容器配方与依赖口径）。
  原记录"ACL shim 下 340 passed / 3 failed，`tests/test_experiments.py` 调 git"已证伪：
  该文件无 `subprocess`/`git` 调用，当时的失败同样源于 `tmp_path`。
- **本机 `tmp_path` 集体报错（2026-11-27 观测，环境问题）**：当前工作区下 `python -m pytest`
  全量为 **338 passed / 2 skipped / 99 errors**，99 个 error 全部是
  `OSError: could not create numbered dir ... after 10 tries`（`tmp_path` 创建失败），断言失败数为 0；
  `danger-full-access` 下同样复现，根因未进一步定位。同处观察到继承的 `Everyone:(CI)(DENY)(DC)` ACE，
  其下新建子目录无法删除。该数字低于上文 602 passed，引用时按“环境受限”标注（当前会话实测该问题已不复现）。
- **`NO_PROXY` 含 `[::1]` 会让 Qdrant 客户端构造失败**：本机代理工具同时注入大小写两份
  `NO_PROXY`/`no_proxy` 且含带方括号的 `[::1]`；`httpx 0.28.1` 会把它展开成 `all://*[::1]`，
  在 `QdrantClient(...)` 构造期抛 `httpx.InvalidURL: Invalid port: ':1]'`，RAG 恒定降级到 memory。
  与 Qdrant 是否启动、`QDRANT_URL` 取值、DNS 解析均无关。修复：在源头同时清理两份变量里的
  `[::1]`（保留裸 `::1`）；仅改 `QDRANT_URL` 无效，只改大写那份可能被小写副本覆盖。
- **依赖锁的平台局限**：`requirements-lock.txt` 由 Windows + Python 3.13.3 的 `pip freeze` 生成，
  含平台相关包；其他平台应使用 `requirements.txt` 重新解析。
- **[已解决 2026-11-27] Docker 未验证 + 冷启动静默降级**：`Dockerfile` / `docker-compose.yml` 已在
  `acis-verify2`（Qdrant v1.18.2 + Neo4j 2026.05.0 + `agri-acis-api:1.0.0`）实测跑通。镜像的 `/app` 内
  既无 `tests/`、`results/`（`.dockerignore` 排除），也无 `git` / `pytest` / `matplotlib`，因此容器内验证必须走
  一次性容器 + bind mount：`docker run --rm --network acis-verify2_default -v "<repo>:/app" -w /app --env-file <env>
  --entrypoint sh agri-acis-api:1.0.0 -lc 'pip install -q --user pytest && export PATH=$HOME/.local/bin:$PATH && python -m pytest -q'`
  （Windows 侧需先 `MSYS2_ARG_CONV_EXCL='*' MSYS_NO_PATHCONV=1`，否则 `-w /app` 被 MSYS 改写成宿主路径）。
  冷启动"空库静默降级"由新增的 `python -m scripts.init_datastores` 兜住：`--check` 只读探测 Qdrant collection 点数与
  Neo4j 节点数，`--dry-run` 打印命令计划，默认/`--run` 先探活再串联 `acis.knowledge.rag.retriever --index` 与
  `scripts.import_agrikg --disease-only --yes` 并复检；退出码 0 正常 / 1 前置或链步失败 / 2 存储不可达 / 3 连得上但空库，
  空库与不可达都显式告警，不再静默回答内置回退数据。实测 `--check`：qdrant count=11、neo4j count=102252、exit 0；
  `--check --qdrant-collection does-not-exist` exit 3。
- **[已解决 2026-11-27] 无 `git` 环境下实验归档断言失败**：`tests/test_experiments.py::test_manager_run_archives_full_bundle`
  曾隐含假定宿主机有 `git`；精简镜像里 `capture_git_info` 返回空串，导致归档校验失败。现由
  `acis/evaluation/experiments/manager.py::mark_git_availability` 在消费侧显式标注：有 `git` 时字段原样
  （`available=True`，严格断言一字未改），无 `git` 时写 `short/full/branch="unknown"` 与 `error="git unavailable"`，
  `REPORT.md` 的 Git 行带上该标记；新增无 `git` 单测（monkeypatch `subprocess.run` 抛 `FileNotFoundError`）。
  同时把 `acis/evaluation/experiments/figures.py` 的 matplotlib 改为函数内延迟导入，缺该可选依赖时包仍可导入。
  容器内实测：`pytest` 全量 **602 passed / 2 skipped / 0 failed**。

## 评测与指标

- **[已解决 2026-11-27] 评测入口不加载 `.env`**：已在 `acis/evaluation/evals/` 的 4 个 CLI 入口（`smoke_eval.py`、`fixture_eval.py`、`runner.py`、`ablation.py`）的 `main()` 中补充 `load_env()`（import 时不触发，保持 `setdefault` 语义）；历史在未加载 `.env` 前产出的结果仍只能声明为"规则链路"结果。
- **[已解决 2026-11-27] 评测 CLI 缺 `--llm-judge` 透传**：`acis/evaluation/evals/runner.py` 与
  `scripts/run_delivery_eval.py` 此前无法从命令行开启 LLM Judge（后者硬编码 `use_llm_judge=False`）。
  两处现均提供 `--llm-judge`（不传即 `rules`），`summary.md` 记录 `| llm_judge | on/off |`，
  实际生效的 `judge_mode` 仍写进 `metrics.csv` 与汇总。回归用例：`tests/test_eval_llm_judge_passthrough.py`。
- **[已解决 2026-11-27] 消融产物不可自证运行模式**：`metrics.csv` 与 `REPORT.md` 已记录真实的 `judge_mode`（含 `rules(fallback)`）与 `use_langgraph`（含 `rules_fallback` 降级识别），`ablation.py` 已支持 `--save-traces`（默认关闭）。
- **[部分解决 2026-11-27] `no_tool_router` 在能力口径上不可验证**：`capability_metrics.py` 的 7 个评分器仍没有
  tool_router 对应项，该消融在能力分数上依旧只体现为 `tool_usage` 1→0；现已在评测指标层补上路由指标
  （`tool_router_recall` / `tool_router_precision` / `tool_router_exact`：期望集合取数据集 `expected_tools`，
  实际集合取 Trace `tool_router.requests[].tool_name`，缺任一侧记 `None` 并跳过分母），
  消融的路由退化可由 `metrics.csv` / `summary.md` 直接观察，但尚未进入 `Capability` 评分口径。
- **[已收敛 2026-11-27] `tool_router` 过度派发（precision 0.44 / exact 0.00）**：18 例 enriched 真值用例上的多余派发有两个恒真信号源 +
  `human_review` 的无条件并列派发——`Planner._derive_tools` 原以 `"支持灌溉" in 气象Agent.claim`（18/18 恒真）派发
  `irrigation_control`、以 `debate.missing_evidence`（18/18 恒真）派发 `image_capture`、以 `need_human_review`（9/18）派发
  `human_review`，而传感器异常只认 claim 中的"异常"二字（6 例读数越界全部漏派 `sensor_verify`）。现改为通用阈值收敛：
  读数越界（温度不在 8–35 ℃、湿度不在 40–70 %，端点也算在带内）或传感器 claim 含"异常"才派 `sensor_verify`；读数越界时缺失证据先复测传感器、
  不再追加 `image_capture`；`irrigation_control` 改由裁决文本的水分管理关键词或 `RH > 70`（过湿需排水/停灌）触发；
  `human_review` 降为"无其他具体工具时"的兜底（复核信号仍由 `priority=high` 与 steps 首项承载）。
  同口径容器 E2E（seed 7、rules、enriched 18 例，容器时钟落在模拟「白天」时段）：`precision 0.4398→1.0`、
  `exact 0.0→1.0`、`recall 0.8519→1.0`、`label_accuracy 0.8889→0.8889`（未下降）。**该 `exact=1.0` 是时段相关快照，
  不是稳定读数——见下一条。**未触及 `Capability` 7 项评分口径；阈值取自公开农业温湿适宜带，
  但标定样本仅 18 例，跨数据集/真实传感器泛化仍待验证。回归用例：`tests/test_planner.py`（新增 8 个边界用例）。
- **[新发现 2026-11-28] 评测结果随模拟传感器的时段项漂移（`exact` 不是可复现读数）**：
  模拟读数由 `acis/reasoning/rule_engine/sensor_anomaly.py:20-24` 的 `_tod(hour)` 决定时段项
  （`6 <= hour <= 18` 时 `temp=+3.0`，否则 `-2.0`；湿度按 `-(at - base_temp) * 1.5` 反向耦合，见 `:36-40`），
  而 `_gen()` 用 `datetime.now()`，容器 `TZ=UTC` ⇒ 本机 22:00 对应容器 14:00（时段项 +3.0）。
  同一份代码（`6cc8130` 之后未改路由规则）在不同时段跑同口径 E2E（seed 7、rules、enriched 18 例）：
  时段项 +3.0 时读数约 28.7 ℃ / 60.2 %，`recall/precision/exact = 1.0/1.0/1.0`；
  时段项 -2.0 时读数约 24.1 ℃ / 67.0 %，三项退化为 `0.8704/0.8611/0.7222`（5 例失配：`ce_sugar_beet_root_rot_dry`、
  `ce_cotton_wilt_hot`、`rk_cucumber_downy`、`sc_tomato_irrigate_after_rain`、`sc_cotton_wilt_anomaly`），
  `label_accuracy` 三次均为 0.8889。归因已用探针锁定：把 `_tod` 钉回 `+3.0`（不改代码，仅进程内替换）即恢复 `1.0/1.0/1.0`。
  影响面：任何引用 `tool_router_*` 或 `capability_sensor_cross_validation` 的历史读数都必须标明时段；跨时段/跨机器对比不可直接相减。
  未修原因（本轮范围锁定）：修复需动 `sensor_anomaly.py`（可复现时钟）或 `planner.py` 阈值（本轮冻结），故列为 M4-2 专项。
  同上时段旧规则基线（`aec29f2` 的 `_derive_tools`）为 `0.8519/0.4306/0.0000`，即当前规则在同时段仍为净改进。
  *2026-11-28 第二波*：`docs/context/TEST_BASELINE.md` 的对照基线已标注为时段相关快照（E038）；
  底层 `_tod` 行为未改，需要稳定复现时设置 `ACIS_FIXED_NOW`。
- **[已解决 2026-11-27] 单例决策漂移**：`ce_tomato_mold_dry`（GT=`叶霉病`，`humidity_offset=-30.0`）在规则路径下因 KG 硬约束触发 `vetoed=True`（`humidity>85.0` vs 当前 `33.3`），此前 `JudgeAgent._run_rule_judge` 跳过 `pathology.claim` 并跌落到 `cultivation.claim`（`"已生成栽培管理建议"`），使 `decision_correctness=0`。方案 A（最小修复，未改数据集、未对单例特判）：在 `_run_rule_judge` 的决策分支中新增一条 `context.intent == "diagnose"` 且 `pathology` 有明确首选（非"病理证据不足"）且 `vetoed` 为真时的分支，输出 `待复核诊断：<pathology.claim>（与环境硬约束冲突，需人工复核）`；`vetoed` 的置信度降权（`min(confidence, 0.6)`）、`need_human_review`、非 `diagnose` 意图与"病理证据不足"的原有兜底均保持不变。回归用例：`tests/test_judge_veto.py`。
- **历史 accuracy 口径混用**：Phase 4.1/4.2-R/R3 部分报告中的 `accuracy` 是 factor coverage；
  `scripts/generate_stability_report.py` 的旧字段名易被误读为诊断准确率。对应报告已归档/加注；
  脚本现同时输出显式 `factor_coverage` / `factor_coverage_level` / `factor_ece`（legacy 名保留以便对照
  历史报告），新增 `--metrics-json` 落机器可读 sidecar，但 legacy 字段名本身未重命名。
- **C1 ECE 分箱边界**：`acis/evaluation/openmetaphysics/evaluation/challenge_scorer.py` 的
  `int(conf/bin_size)` 会把 conf=0.3 放进 [0.2,0.3)；报告值 0.339 与 committed scorer 0.3758
  的差异由此产生。修复会影响历史数字，需单独评估。
- **自一致性指标依赖 trace**：SC 的 ECE/corr 使用 trace 中的 `agreement`，该字段不在 raw 结果中；
  仅本地 trace 可复算，公开仓库无法只凭 raw 复现。
- **Phase 6 覆盖不足**：C1 只有两个 seed，seed42 仅 13/24 可评；agreement=0.0 分层 n=3；
  C0/C2 对照未在同等条件下完成，不能据此得出架构结论。
  *2026-11-28 部分收敛*：Challenge Set v1（6 例 × 3 臂 × 3 seed、真实 deepseek Judge、0 回退）已跑齐，
  factor_coverage C1 0.8056±0.0708 > C2 0.7778±0.0856 > C0 0.7083±0.0589（`EVIDENCE_LEDGER.md` E033）；
  但每臂只有 18 例、逐 seed 排名翻转，仍不构成架构结论。
- **架构收益未证明**：C1 未优于 C0；R3 排名跨 seed 翻转；任何“完整架构更好”的表述都缺证据。
  *2026-11-28 追加反面读数*：同一批三 seed 运行里 C1 的 label_accuracy 与 C0 完全持平（0.7778±0.0786），
  abstention 也持平（5.5567%），factor_ece 反而更高（0.4878 vs 0.4597，校准更差）；
  C1 只赢在 factor 覆盖率这一项（E034）。

## 可靠性 / 诊断

- **LLM Judge 端点与重试策略**：历史 Phase 4.2-R 出现 191/216 次连接失败回退；端点/模型/重试
  配置需要统一并重新验证，否则真实 Judge 结果不可用。
  *2026-11-27 部分收敛*：响应格式错误（`JudgeResponseFormatError`）现在会带显式 JSON 修复提示重试
  1 次（`JUDGE_FORMAT_RETRY_LIMIT=1`），仍失败才回退规则；`judge_runtime.format_retries` 记录重试次数，
  网络/鉴权/限流类错误仍不重试（由 SDK `max_retries` 负责）。测试见 `tests/test_judge_format_retry.py`。
  端点本身不可用的 191/216 回退率**未变**，真实 Judge 复测仍待 M3 多 seed 实测。
- **Harness vs 真实 Agent 一致性**：历史预检出现过标签/置信度偏移（C2 ABSTAIN vs 叶霉病等）；
  评测器与真实链路口径尚未完全对齐。
- **静默失败路径**：持久化失败、LangGraph 回退、自一致性采样失败已加日志，但仍可能有未覆盖异常；
  故障注入只验证了部分路径。
  *2026-11-28 第二波*：Neo4j 驱动/探测/查询异常已补 warning，失败时返回
  `neo4j_query_failed:<ExceptionType>` 并与“确实无命中”区分（`tests/test_kg_adapter_failures.py`）；
  Challenge factor coverage 的 LLM 失败已记录 warning 并输出 `coverage_mode` /
  `fallback_reason_code`（`calc_factor_coverage_detail`，旧浮点 API 不变）。
- **视觉/传感器为模拟或 mock**：真实视觉模型效果未验证；传感器与天气不是真实数据，
  不能用于生产或田间结论。
- **[部分解决 2026-11-28] 传感器读数源已可插拔，异常检测三层仍只读模拟器**：
  `acis/perception/sensors/provider.py` 提供 `SensorProvider` / `MockSensorProvider` /
  `HttpSensorProvider` 与 `get_sensor_provider()`，`SensorAgent` 的 `evidence.reading` 已改由 Provider
  产出（默认 `mock` 与改造前完全一致：`evidence` 仍是 `{"reading", "anomaly"}` 两个键）。
  但 `check_anomaly()` / `_hist()`（L1/L2/L3 三层检测与历史窗口）仍直接调用 `sensor_anomaly._gen`，
  因此 `ACIS_SENSOR_PROVIDER=http` 时 `evidence.reading` 与 `evidence.anomaly.current_readings` 可能来自
  两个数据源。收口需给检测层加历史窗口接口（`read_history(gh, hours)`），并重标定 L1 区间阈值。

## 代码风格 / 类型

- `judge_agent.py` 既有 ruff 告警（I001、BLE001、S110）与部分模块的 mypy 历史错误；
  属既有问题，未在 MVP 中扩大修复范围。
- `acis/reasoning/planner/planner.py` mypy overload 警告仍为已知低优先级问题（包化重构已移除 import 时 `load_env()` 的 E402 告警）。
- 能力标注（52/64）与 capability scoring 的严格性仍是研究口径问题；若继续做评测需先冻结定义。
  12 个未标注 case 的精确清单见 `docs/context/CAPABILITY_ANNOTATION.md` §3.1；闭合它们必须改冻结基线
  JSON，需先走研究评审（本轮只记录清单，未改数据）。指标定义与分母口径已冻结在
  `docs/context/METRICS_CONTRACT.md`。

## 工程化 / 依赖（2026-11-27 核验）

- **依赖裸奔（旧 A11/C5）已收口**：新增 `requirements-dev.txt`（测试/lint 门禁所需，CI 与本地同一条命令）
  与 `.github/workflows/ci.yml`（`lint` / `tests` / `web` 三个 job）；测试数字唯一事实源为
  `docs/context/TEST_BASELINE.md`。
- **[已解决 2026-11-28] `.env.example` 配置漂移**：M4 执行层/传感器、路径覆盖、研究校准与
  KG 草稿、Judge session id 已补入模板；未知值仍按代码默认安全降级。
- **[部分解决 2026-11-28] CI 供应链**：`.github/workflows/ci.yml` 已加顶层
  `permissions: contents: read`；`requirements-lock.txt` 为 Windows/Py3.13 专用，CI 继续用
  `requirements-dev.txt` 解析；action SHA 固定与跨平台 lock 仍未做。
- **[已解决 2026-11-28] API 版本漂移**：`acis/api/app.py` 改用 `acis.__version__`，
  `/openapi.json` 的 `info.version` 与包版本一致（`tests/test_api_version.py`）。
- **[非缺陷] pillow 声明被误判为冗余（旧 C4）**：`import PIL` 字面量为 0，但 `from PIL import Image` 有真实
  引用 7 处（`acis/api/app.py:21`、`acis/cli.py:37` doctor 检查、`scripts/generate_stability_report.py:336`
  与 `:868`、`tests/test_delivery_cases_v1.py:315` 与 `:334`、`tests/test_web_frontend.py:5`），
  `requirements.txt` 与 `requirements.docker.txt` 的声明应保留。
- **chronos 未声明（旧 C5）**：`acis/reasoning/rule_engine/sensor_anomaly.py` 在函数内惰性 `import chronos`，
  缺依赖时回退线性回归（`engine="linear_regression_fallback"`）。现已在 `requirements.txt` 显式标注为
  **可选、默认不安装**，需要真实 L3 预测时手工 `pip install chronos-forecasting torch`。
- **`data/README.md`（旧 A15）**：`data/` 被 `.gitignore` 整体忽略，写入其中的 README 对任何人不可见；
  布局说明改落在 `docs/context/DATA_LAYOUT.md`（含各路径生产者、空库检查入口、禁止入库提醒）。
- **[已解决 2026-11-28] 双 MCP server 并存（旧 B4/B5）**：M4-4 已把知识域收敛成单一入口。
  `acis/knowledge/rag/knowledge_base.py` 移除 `FastMCP("agri-knowledge")`、5 个 `@mcp.tool`、
  `@mcp.resource("knowledge://diseases")` 与 `mcp.run()`，转为纯进程内模块（5 个能力 +
  `list_all_diseases()` 全部保留，`retriever.py`、专家 Agent 的调用点零改动）；
  `acis/knowledge/kg/mcp_server.py`（`agri-knowledge-graph`，9 工具 + 单一 `knowledge://diseases`）是
  知识域唯一对外 MCP 入口。旧入口 `python -m acis.knowledge.rag.knowledge_base` 只打印弃用提示并以
  退出码 2 结束（不会静默启动第二个 server），读取 `knowledge_base.mcp` 抛 `AttributeError` 指向 KG。
  契约与去向对照见 `docs/context/MCP_CONTRACT.md`，`tests/test_mcp_server_contract.py` 14 例锁定
  「知识域唯一 server / 全仓 `FastMCP(...)` 清单 / 无 `mcp` 属性 / 弃用入口 rc=2 / KG 9 工具与单一资源 /
  `_fallback_search_disease` / RAG 五能力回归」。
  遗留：工具返回值仍无 JSON Schema 级契约；`vision-perception`（`acis/agents/vision.py`）是独立的感知域
  server，未纳入知识域契约。
- **[部分解决 2026-11-28] API 鉴权只到 scope 级**：`acis/api/auth.py` + `acis/api/app.py` 已支持多 Key +
  `diagnose:read`/`diagnose:write`/`tools:execute`/`admin` 与 401/403 标准拒绝，但仍有四个缺口：
  （1）多 Key 模式下 `POST /session` 直接 503 —— 浏览器前端只有单 Key 模式（或前置认证代理）能正常工作；
  （2）`tools:execute` scope 已定义但没有任何 HTTP 路由暴露 `ToolExecutor`（M4-1 执行层仍只在进程内可选启用）；
  （3）Key 只存在于环境变量，没有轮换/吊销/过期与审计存储；
  （4）没有按 Key 的限流与失败计数。以上均属产品化缺口，不影响当前 401/403 语义与单 Key 兼容性。
