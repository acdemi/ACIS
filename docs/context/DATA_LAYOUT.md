# data/ 目录布局（本机运行时数据）

> 更新：2026-11-27。`data/` 整体被 `.gitignore` 忽略（AGENTS.md 红线：本地产物不入库），
> 因此布局说明放在这里而不是 `data/README.md` —— 后者会被 git 忽略、任何人都看不到。

## 1. 目录内容

| 路径 | 内容 | 生产者 |
|---|---|---|
| `data/Agriculture_KnowledgeGraph-master/` | 农业知识图谱原始仓库（导入 Neo4j 的源数据） | 手工下载解压；`scripts/import_agrikg.py` 以 `--repo-dir` 指向它（默认值 `AGRIKG_REPO_DIR`） |
| `data/agri.db` | 运行时 SQLite（记忆 / 病例 / 反馈） | API、CLI、评测运行时自动创建 |
| `data/eval.db` | 评测侧 SQLite | 评测/实验运行时自动创建 |
| `data/evaluation/` | 评测运行产物（与 `results/` 平级的历史落盘） | 评测脚本 |

## 2. 谁读它

- `acis.config` 的 `data_dir()` / `db_path()` / `resolve_path()` 是唯一入口，不要在代码里硬编码 `data/...`。
- Neo4j 导入：`python -m scripts.import_agrikg --disease-only --yes --repo-dir data/Agriculture_KnowledgeGraph-master`。
- Docker：`docker-compose.yml` 只把 `./data` 挂到容器 `/app/data`；镜像内不含数据。

## 3. 空库检查（评测前必做）

```bash
python -m scripts.init_datastores --check      # 只读探测，空库退出码 3
python -m scripts.init_datastores --run        # 串联 retriever --index 与 import_agrikg
```

参考实测（2026-11-27，`acis-verify2`）：Qdrant collection `agri_knowledge_v1` 有点、Neo4j 102252 个节点；
空库或不可达时明确告警而不是静默降级，详见 `scripts/AGRiKG_SETUP.md` §七。

## 4. 不要做的事

- 不要 `git add -f data/`：把几十万节点的图谱或 SQLite 提交进仓库。
- 不要把 `data/` 当共享缓存：每个 worktree / 容器各自准备，重新生成比拷来拷去便宜。