# AgriKG 集成指南

将 [qq547276542/Agriculture_KnowledgeGraph](https://github.com/qq547276542/Agriculture_KnowledgeGraph)
（AgriKG）真实数据接入本系统的知识图谱 MCP Server。

## 0. 重要：AgriKG 的真实数据结构

早期版本的 `import_agrikg.py` / `knowledge_graph_mcp.py` 假设了 `crop.json / disease.json /
pest.json / pesticide.json / relations.json` 这样的结构化文件——**这些文件在 AgriKG 仓库中并不
存在**，因此旧脚本根本无法运行。AgriKG 的真实数据是一个**通用知识图谱**：

| 数据文件 | 内容 |
|----------|------|
| `MyCrawler/MyCrawler/data/hudong_pedia*.json(.zip)` | 互动百科爬取的农业实体（约 15 万条），含 title/detail/baseInfoKeyList/baseInfoValueList |
| `attributes.csv` | 实体属性三元组 `Entity,AttributeName,Attribute` |
| `wikidataSpider/wikidataProcessing/new_node.csv` | wikidata 补充节点 `title` |
| `wikidataSpider/wikidataProcessing/wikidata_relation.csv` | `HudongItem1,relation,HudongItem2` |
| `wikidataSpider/wikidataProcessing/wikidata_relation2.csv` | `HudongItem,relation,NewNode` |

导入后的 Neo4j 图谱 schema：

```
节点 :HudongItem {title, detail, url, image, openTypeList, baseInfoKeyList, baseInfoValueList}
节点 :NewNode {title}
标签 :Disease / :Pest   （导入时按标题关键词为部分 HudongItem 追加，便于检索）
关系 (:HudongItem|:NewNode)-[:RELATION {type}]->(:HudongItem|:NewNode)
```

> AgriKG **没有**结构化的「温度/湿度/症状/病原/农药」字段，这些信息以自然语言形式存在于
> `detail` 与 `baseInfoKeyList/baseInfoValueList` 中。`acis/knowledge/kg/mcp_server.py` 的查询逻辑已据此实现。

## 一、环境准备（Windows）

### 1. 安装 Neo4j

**方法 A：Neo4j Desktop（推荐）** — https://neo4j.com/download/ ，创建本地数据库并设置唯一强密码，启动并确认 7687 端口可用。将密码仅保存在本地环境变量 `NEO4J_PASSWORD` 中。

**方法 B：Docker**
```powershell
$env:NEO4J_PASSWORD = Read-Host "Enter a unique Neo4j password"
docker run -d --name neo4j -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 `
  -e "NEO4J_AUTH=neo4j/$env:NEO4J_PASSWORD" neo4j:5.26-community
```

### 2. 安装 Python 依赖
```powershell
pip install neo4j
# 如需直接以 MCP 进程运行，还需 mcp：
pip install mcp
```

### 3. 获取 AgriKG 数据

把仓库放到 `data/Agriculture_KnowledgeGraph-master`（两种方式任选其一）：

```powershell
# 方式 A：git clone
git clone https://github.com/qq547276542/Agriculture_KnowledgeGraph.git data/Agriculture_KnowledgeGraph-master --depth 1

# 方式 B：用已下载的 zip 解压
# Expand-Archive E:\download\Agriculture_KnowledgeGraph-master.zip -DestinationPath .
# 解压后会得到 data\Agriculture_KnowledgeGraph-master\...
```

> 仓库内的 `hudong_pedia*.json` 是 zip 压缩的。导入脚本会在首次运行时**自动解压**，无需手动处理。

## 二、导入数据到 Neo4j

```powershell
# 完整导入（约 15 万实体，首次几分钟）
python scripts\import_agrikg.py --repo-dir .\data\Agriculture_KnowledgeGraph-master --clean --yes

# 或：只导入病害/虫害相关实体（图小、导入快，适合 MVP 先跑通）
python scripts\import_agrikg.py --repo-dir .\data\Agriculture_KnowledgeGraph-master --disease-only --clean --yes
```

可选参数：
- `--repo-dir` AgriKG 仓库根目录（默认 `./Agriculture_KnowledgeGraph-master`）
- `--disease-only` 仅导入标题含病害/虫害关键词的实体
- `--batch-size N` 批量写入大小（默认 1000）
- `--clean` 清空现有图谱后导入；`--yes` 跳过交互确认

环境变量（可选）：`NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD`
（默认 `bolt://localhost:7687` / `neo4j` / `neo4j`）

导入结束会打印节点/关系统计，例如：
```
:HudongItem: 149930
:NewNode: 30000+
:Disease: ...
:RELATION: ...
```

> 想把「Qdrant 向量索引 + Neo4j 图谱导入」一步做完，并且**先确认存储不是空的**：
> 见文末「七、一键初始化与空库检查」。

## 三、启动测试

```powershell
# 1. 确认 Neo4j 已启动
# 2. 单独跑知识图谱 MCP Server（stdio）
python -m kg.mcp_server

# 3. 或在 orchestrator.py 中集成测试
$env:DEEPSEEK_API_KEY = "sk-xxx"
python orchestrator.py
```

Neo4j 不可用时，MCP 自动降级到内置的 `FALLBACK_DISEASES` 硬编码规则库，保证系统不中断。

## 四、MCP 工具与真实图谱的对应

| 工具 | 实现（Neo4j 模式） | 说明 |
|------|--------------------|------|
| `search_disease(symptoms, crop)` | 在 `:Disease` 中按 detail/baseInfo 做症状关键词评分 | 自然语言匹配，非精确字段 |
| `get_disease_chain(name)` | 取 `:Disease` 节点的 detail、base_info、`[:RELATION]` 邻居 | 返回百科详情 + 属性 + 关系 |
| `list_crop_diseases(crop)` | `:Disease` 中标题/detail 含该作物 | |
| `search_pesticide(name)` | 该病害 `[:RELATION]` 邻居中防治/药剂相关项 + base_info 防治字段 | AgriKG 无结构化农药，为尽力而为 |
| `search_by_conditions(temp,humid)` | **始终用 fallback** | AgriKG 无温湿度字段 |
| `search_entity(title)` | 模糊搜索 `:HudongItem/:NewNode` | 通用检索 |
| `get_entity_relations(title)` | 出入 `[:RELATION]` 邻居 | 通用检索 |
| `find_entity_path(e1,e2)` | `shortestPath`（≤6 跳） | 通用检索 |
| `get_kg_status()` | 连接状态 + 节点/关系计数 | |

## 五、文件清单

| 文件 | 作用 |
|------|------|
| `kg/mcp_server.py` | 基于 Neo4j 的知识图谱 MCP Server（查询真实 AgriKG schema，Neo4j 不可用时自动降级） |
| `scripts/import_agrikg.py` | 将 AgriKG 真实数据（hudong_pedia JSON + CSV）导入 Neo4j |
| `scripts/init_datastores.py` | 一键初始化入口：先探活 Qdrant/Neo4j，再串 `retriever --index` 与 `import_agrikg --disease-only` |
| `scripts/AGRiKG_SETUP.md` | 本文档 |
| `data/Agriculture_KnowledgeGraph-master/` | AgriKG 仓库数据（git clone / 解压得到） |

## 六、实现现状与后续计划

已实现（当前代码）：

- `acis/knowledge/kg/mcp_server.py`：基于 Neo4j 的知识图谱 MCP Server，Neo4j 不可用时降级到内置 `FALLBACK_DISEASES`。
- `acis/knowledge/kg/adapter.py`：Judge 的混合 KG 检索门面（`query_kg()`），Neo4j 优先，`acis/knowledge/rag/knowledge_base.py` 的 `DISEASE_DB` 兜底。

计划（未实现）：

- 完全依赖 Neo4j、弃用 `DISEASE_DB` 兜底，让 `adapter.query_kg()` 只查询真实图谱。

## 七、一键初始化与空库检查

`scripts/init_datastores.py` 把两件初始化工作串起来：Qdrant 向量索引（`retriever --index`）
与 Neo4j 图谱导入（`import_agrikg --disease-only --yes`）。它在**动手之前**先探活两个存储，
所以不会出现「命令跑完、库里还是空的」这种静默降级。

```powershell
# 只体检，不改任何数据（只读）：集合是否存在、点到多少、节点有多少
python -m scripts.init_datastores --check

# 探活 + 打印将要执行的命令，不执行
python -m scripts.init_datastores --dry-run

# 真正执行：探活 -> retriever --index -> import_agrikg --disease-only --yes -> 复检
python -m scripts.init_datastores
```

退出码：

| 码 | 含义 |
|----|------|
| 0 | 两个存储都有数据 |
| 1 | 链路某一步失败，或 AgriKG 仓库目录不存在 |
| 2 | 存储不可达（Qdrant 连不上 / 未设置 `NEO4J_PASSWORD` / Neo4j 连不上）——拒绝执行 |
| 3 | 存储连得上但为空（集合不存在、0 点、0 节点） |

它只读既有的环境变量，不引入新的：`QDRANT_URL`、`QDRANT_COLLECTION`（默认
`agri_knowledge_v1`）、`NEO4J_URI`、`NEO4J_USER`、`NEO4J_PASSWORD`；同名命令行参数可覆盖
（`--qdrant-url` / `--qdrant-collection` / `--neo4j-uri` / `--neo4j-user`），`--repo-dir` 指向
AgriKG 仓库（默认 `data/Agriculture_KnowledgeGraph-master`）。密码只从 `NEO4J_PASSWORD` 读取，
不接受命令行参数，也不会被打进日志。

> 图谱已经导入过（例如 96k 节点）时不要跑默认模式：嵌入与导入都是重活，重复做没有收益。
> 这种情况用 `--check` 确认状态即可。


## 八、在容器里跑评测（一条命令 + 空库守卫）

镜像按 `.dockerignore` 不含 `tests/`、`results/`，也没有 `pytest`，所以容器内评测必须把仓库 bind mount 进 `/app`。
`scripts/run_container_eval.py` 把这套 `docker run` 配方固化成一条命令，并在**执行评测之前**先跑一次空库探针：

```powershell
python -m scripts.run_container_eval -- `
  python -m acis.evaluation.evals.runner `
  --dataset acis/evaluation/benchmarks/datasets/enriched.json `
  --seed 7 --save-traces --output-dir results/docker-verify/launcher
```

它做三件事：

1. `docker inspect` 目标容器，取其 **镜像 / compose 网络 / 环境变量**（默认 `acis-verify2-api-1`，`--template-container` 可换）；容器本身只被读取，不执行任何东西。
2. 在同镜像的一次性容器里跑 `python -m scripts.init_datastores --check`；退出码非 0 就**不启动评测**，并提示下一步（空库 → `python -m scripts.init_datastores --run`）。`--no-guard` 可跳过（不推荐）。
3. 以同样的挂载与环境变量执行你给的命令，产物写回宿主 `results/`。

环境变量处理：只透传 `NEO4J_*` / `QDRANT_*` / `AGRI_AI_*` / `ACIS_*`；`AGRI_AI_JUDGE_PROVIDER` 强制 `rules`、`AGRI_AI_JUDGE_API_KEY` 置空、`NO_PROXY`/`no_proxy` 置空（避免 `[::1]` 导致 RAG 静默降级），并补 `PYTHONPATH=/app`。
带 `_API_KEY`/`_TOKEN`/`_SECRET` 后缀的变量不会透传；环境变量写进临时 env 文件（`--env-file`），不回显值、用完即删。

其它参数：

| 参数 | 用途 |
|------|------|
| `--dry-run` | 只打印将要执行的 `docker run`，不执行（配合 `--env-file-out` 可把 env 文件留住手工复跑） |
| `--inspect-json PATH` | 用已保存的 `docker inspect` 输出代替实时查询（无 Docker 环境/离线复查） |
| `--set KEY=VALUE` | 额外覆盖单个环境变量（可重复） |
| `--repo PATH` | 换 bind mount 的宿主仓库根（默认项目根） |

2026-11-27 实测（`--inspect-json` 抓取真实容器 + 生成的 `docker run` 直接执行）：空库守卫 `exit 0`（`qdrant count=11`、`neo4j count=102252`），
18 例评测 `label_accuracy=0.888889`、`tool_router_recall/precision/exact=1.0`，产物 `results/docker-verify/launcher/{metrics.csv,summary.md,traces/}`。
