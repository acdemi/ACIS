# MCP 契约（唯一对外 server 与工具清单）

> 更新：2026-11-28（M4-4 双 MCP 归一）。本文件是 MCP 表面的**权威声明**；改动工具时必须同时改本文件与
> `tests/test_mcp_server_contract.py`，否则契约测试会失败。

## 1. 权威归属

| server | 模块 | FastMCP 名称 | 角色 |
|---|---|---|---|
| 知识图谱 MCP | `acis/knowledge/kg/mcp_server.py` | `agri-knowledge-graph` | **唯一对外 MCP 入口**（知识域；宿主/IDE/外部 Agent 只注册这一个） |
| 视觉感知 MCP | `acis/agents/vision.py` | `vision-perception` | 独立感知域 server，**不属于知识检索**，M4-4 未改动 |

启动入口只有一条：`python -m acis.knowledge.kg.mcp_server`。
`acis/knowledge/rag/knowledge_base.py` 已转为**纯进程内模块**（无 `FastMCP` 实例、无 `@mcp.tool`、
无 `@mcp.resource`）；旧入口 `python -m acis.knowledge.rag.knowledge_base` 只向 stderr 打印弃用提示并以
退出码 2 结束，不会静默启动第二个 server。访问该模块的 `mcp` 属性会抛 `AttributeError` 并指向 KG 入口。

`mcp` 依赖在 `requirements.docker.txt` 中固定为 `<2.0.0`（2.x 搬动了 `mcp.server.fastmcp` 的位置）。

## 2. 工具清单（契约）

`agri-knowledge-graph`（KG，9 个工具，唯一对外工具集）：

| 工具 | 说明 |
|---|---|
| `search_disease(symptoms, crop="")` | 症状检索病害（Neo4j 不可用时回退内置 `DISEASE_DB`） |
| `get_disease_chain(disease_name)` | 病害→病原→防治链路 |
| `list_crop_diseases(crop_name)` | 某作物的病害清单 |
| `search_pesticide(disease_name)` | 对应药剂 |
| `search_by_conditions(temperature=None, humidity=None)` | 按温湿度筛选 |
| `get_kg_status()` | 图谱状态 |
| `search_entity(title)` | 实体检索 |
| `get_entity_relations(title)` | 实体关系 |
| `find_entity_path(entity1, entity2)` | 两实体间路径 |

工具集合被契约测试**精确锁定**：新增/删除任何一个工具都必须同时改本文件与测试。

## 3. 资源（契约）

全仓只有 KG 注册 `knowledge://diseases`；RAG 侧的同名资源已随 FastMCP 表面一起移除（`list_all_diseases()`
保留为进程内辅助函数）。若将来要暴露第二份概览，必须先改名（例如 `rag://diseases`）再改本文件。

## 4. 原 RAG 5 个工具的去向

| 旧工具 | 去向 | 理由 |
|---|---|---|
| `search_disease(symptoms, crop="")` | 进程内函数 `knowledge_base.search_disease` 保留 | 与 KG 同名工具重复；`acis/knowledge/rag/retriever.py:18` 直接调用它做向量/规则检索兜底 |
| `get_disease_info(disease_id)` | 进程内函数保留 | 纯 `DISEASE_DB` 查表，无外部调用方，不需要 MCP 表面 |
| `get_farming_guide(crop)` | 进程内函数保留 | `acis/agents/cultivation_agent.py:5` 直接 import |
| `get_optimal_conditions(crop, growth_stage="")` | 进程内函数保留 | `acis/agents/kg_agent.py:6` 直接 import |
| `diagnose_and_advise(crop, symptoms, current_conditions=None)` | 进程内函数保留 | `acis/agents/pathology_agent.py:5` 直接 import；组合流程依赖其余四个函数 |

结论：RAG 侧的**能力**零丢失，只移除了对外 MCP 暴露；知识域的检索路径仍分工为 KG 走 Neo4j
（`acis/knowledge/kg/adapter.py`）、RAG 走向量/规则（`acis/knowledge/rag/retriever.py`）。

## 5. 进程内 API（不是 MCP 表面）

`acis/knowledge/rag/knowledge_base.py` 导出的函数：`search_disease`、`get_disease_info`、
`get_farming_guide`、`get_optimal_conditions`、`diagnose_and_advise`、`list_all_diseases`，
以及数据 `CROP_MAP`、`DISEASE_DB`、`DISEASE_KEYWORDS`（被 `acis/knowledge/kg/adapter.py:34` 与
`acis/knowledge/rag/retriever.py:18` 复用）。这些符号**不是**契约表面，可自由重构，但不得在 import 时产生副作用。

## 6. 契约测试覆盖（`tests/test_mcp_server_contract.py`）

1. `agri-knowledge-graph` 是知识域唯一 `FastMCP` 实例（`acis/knowledge/**` 扫描结果精确等于它）；
2. 全仓 `FastMCP("...")` 清单精确等于 `{agri-knowledge-graph, vision-perception}`，防止悄悄新增第三个 server；
3. RAG 模块无 `mcp` 属性、无 `FastMCP(`、`python -m acis.knowledge.rag.knowledge_base` 以 2 退出并指向 KG；
4. KG 工具集合与本文件精确对齐、资源集合只有 `knowledge://diseases`；
5. KG `_fallback_search_disease` 在无图谱时仍可用；
6. RAG 五个进程内能力 + `list_all_diseases` 的回归断言（检索、查表、指南、条件、组合诊断）。

`mcp` 升级若改变私有内省接口（`server._tool_manager` / `server._resource_manager`），测试会对症
`pytest.skip` 并打印原因，不会假绿。

## 7. 已知缺口

- 工具**返回值**尚无 JSON Schema 级契约，只锁参数签名与集合；语义一致性靠人工审阅。
- `vision-perception` 仍是独立域的 MCP server，未纳入本契约（它的工具/资源由视觉模块自管）。
- 历史 `results/`、`logs/`、`docs/archive/` 中出现的 `agri-knowledge` 名称只是当时快照，不代表当前表面。
