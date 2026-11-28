# MCP 契约（唯一对外 server 与工具清单）

> 更新：2026-11-27。本文件是 MCP 表面的**权威声明**；改动工具时必须同时改本文件与
> `tests/test_mcp_server_contract.py`，否则契约测试会失败。

## 1. 权威归属

| server | 模块 | FastMCP 名称 | 角色 |
|---|---|---|---|
| 知识图谱 MCP | `acis/knowledge/kg/mcp_server.py` | `agri-knowledge-graph` | **唯一对外 MCP 入口**（宿主/IDE/外部 Agent 注册这一个） |
| 知识库 MCP | `acis/knowledge/rag/knowledge_base.py` | `agri-knowledge` | 进程内 / 实验性，**不对外注册**；保留供 RAG 场景与回归对照 |

两者都通过 `from mcp.server.fastmcp import FastMCP` 暴露；`mcp` 依赖在 `requirements.docker.txt` 中固定为 `<2.0.0`
（2.x 搬动了 `mcp.server.fastmcp` 的位置）。

## 2. 工具清单（契约）

`agri-knowledge-graph`（KG，9 个工具）：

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

`agri-knowledge`（RAG，5 个工具）：

| 工具 | 说明 |
|---|---|
| `search_disease(symptoms, crop="")` | **与 KG 版同名同签名**，返回 RAG 检索结果 |
| `get_disease_info(disease_id)` | 病害详情 |
| `get_farming_guide(crop)` | 栽培指南 |
| `get_optimal_conditions(crop, growth_stage="")` | 适宜条件 |
| `diagnose_and_advise(...)` | 检索 + 建议的组合流程 |

## 3. 资源（契约）

两个 server 都注册了 `knowledge://diseases`。**对外只暴露 KG 那一份**；RAG 版属进程内资源。
若将来需要同时暴露，必须先改名（例如 `rag://diseases`）再改本文件。

## 4. 为什么允许暂时并存

- 两个 server 的检索路径不同：KG 走 Neo4j（`acis/knowledge/kg/adapter.py`），RAG 走向量库（`acis/knowledge/rag/retriever.py`）。
- 合并成单一 server 属跨模块重构（会影响 `acis/agents/kg_agent.py` 等调用方），安排在 M4 产品化阶段。
- 在此之前用契约测试锁住「同名工具必须同签名」「工具集合不得静默变化」，避免两套表面漂移。

## 5. 已知缺口

- 工具**返回值**尚无 JSON Schema 级契约，只锁参数签名与集合；语义一致性靠人工审阅 + 未来合并解决。
- 两个 server 的 `search_disease` 命中集不同（KG 走图谱，RAG 走向量），对外只暴露 KG 版正是为了避免调用方按 RAG 结果推断。