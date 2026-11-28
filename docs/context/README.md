# docs/context 索引

面向 AI/Agent 的专题 Context。全局规则见根目录 `AGENTS.md`。

| 文件 | 内容 | 类型 |
|---|---|---|
| `CAPABILITY_ANNOTATION.md` | 能力标注 Schema、一致性校验、运行时能力评分 | 规范 |
| `TRACE_CONTRACT.md` | Trace/TraceEvent 契约、阶段、运行时验证现状 | 规范 |
| `EXPERIMENTS_ABLATION.md` | 实验定义 YAML、消融、结果目录约定 | 规范 |
| `TEST_BASELINE.md` | 当前测试数字、门禁命令、容器验证配方、依赖口径 | 规范 |
| `DATA_LAYOUT.md` | `data/` 目录构成、生产者、空库检查入口 | 规范 |
| `MCP_CONTRACT.md` | 唯一对外 MCP server、工具/资源清单契约 | 规范 |
| `METRICS_CONTRACT.md` | 评测指标定义、分母口径、缺失值处理、口径变更流程 | 规范 |
| `KNOWN_DEBT.md` | 已登记技术债与口径风险 | 台账 |
| `EVIDENCE_LEDGER.md` | 有来源的事实/假设台账 | 台账 |

维护规则：规范类文档中的路径/类名/命令变更时必须同步更新；台账类文档只追加有来源条目。
