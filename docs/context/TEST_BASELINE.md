# 测试与门禁基线（单一事实源）

> 更新：2026-11-28（M4-4 双 MCP 归一：`tests/test_mcp_server_contract.py` 由 8 例扩为 14 例；M4-3 API 多 Key + Scope 鉴权新增 22 例；M4-2 `SensorProvider` 新增 31 例；v1.0.1 第一波 P1-01/03/04/07/08/10 新增 4 个测试文件 / 20 例；第二波 P1-02/09/P2-09 新增 2 个测试文件 / 8 例；宿主与容器均实测 630 passed）。本文件是「当前测试数字」的唯一事实源；README、`KNOWN_DEBT.md` 与本文件不一致时以本文件为准。
> 刷新方式：跑完下列命令后更新数字与日期，不要只改一处。

## 1. 当前基线

| 项 | 值 | 命令 / 环境 |
|---|---|---|
| 测试文件数 | 53（`tests/test_*.py`） | `ls -1 tests/test_*.py | wc -l` |
| 收集用例数 | 630 | `python -m pytest -q --collect-only` |
| 宿主全量（Windows + Python 3.13 `.venv`） | **630 passed / 2 skipped / 0 failed** | `python -m pytest -q` |
| 容器全量（`agri-acis-api:1.0.0`，Python 3.11，镜像内无 `git`/`matplotlib`/`pytest`） | **630 passed / 2 skipped / 0 failed**（v1.0.1 第二波实测：一次性容器 + bind mount，先 `pip install pytest`） | 见 §3 容器配方 |
| Ruff | `All checks passed!` | `python -m ruff check acis tests scripts` |
| 两个 skip 的原因 | `tests/test_phase4_harness_runtime.py:11`、`tests/test_phase4_reliability.py:10` —— Phase 4 直接 harness 不在本仓库 | 属已知缺口，见 `KNOWN_DEBT.md` |

CI 与本地使用完全相同的命令（`.github/workflows/ci.yml`：`lint` / `tests` / `web` 三个 job）：

```powershell
python -m ruff check acis tests scripts
python -m pytest -q
npm --prefix web run typecheck
npm --prefix web run test
```

`web` job 用 Node 22 + `npm --prefix web ci`（缓存 `web/package-lock.json`），2026-11-27 本地实测
`npm --prefix web run typecheck` exit 0。

## 2. 依赖口径

| 文件 | 用途 | 内容 |
|---|---|---|
| `requirements.txt` | 本机全量运行时 | 含 torch / transformers / scikit-learn 等重依赖 |
| `requirements.docker.txt` | 镜像瘦身运行时 | 只有 API 必需项；视觉/异常检测/校准自动降级 |
| `requirements-dev.txt` | 测试与 lint 门禁（CI 用） | `-r requirements.docker.txt` + `numpy` / `pytest` / `ruff` / `matplotlib` |

结论：**跑测试不需要 torch**。容器实测证明 630 个用例在瘦运行时下全绿（v1.0.1 第二波，一次性容器 + bind mount）；需要真实视觉推理时才装 `requirements.txt`。

## 3. 容器内验证配方（Windows 宿主）

镜像 `.dockerignore` 排除了 `tests/`、`results/`，且镜像内无 `pytest`，因此容器验证必须走一次性容器 + bind mount：

```bash
export MSYS2_ARG_CONV_EXCL='*' MSYS_NO_PATHCONV=1   # 否则 -w /app 被 MSYS 改写成宿主路径
docker run --rm --network acis-verify2_default -v "<repo>:/app" -w /app \
  --env-file <env-file> --entrypoint sh agri-acis-api:1.0.0 -lc \
  'python -m pip install -q --user pytest && export PATH=$HOME/.local/bin:$PATH && python -m pytest -q'
```

`<env-file>` 由 `docker inspect acis-verify2-api-1` 的 env 生成，只用于评测类用例；纯单测不依赖 Qdrant/Neo4j。
评测（而非单测）还需要 `python -m scripts.init_datastores --check` 先判空库，见 `scripts/AGRiKG_SETUP.md` §七。

## 4. 尚未纳入门禁的部分（M2 起处理）

- 容器内 pytest 只在本地手工执行，未进 CI（需要先有可复现的空库初始化与镜像构建缓存）。
- Web build（`npm --prefix web run build`）未进 CI，只跑 typecheck + unit test。
- 评测回归（`enriched.json` 18 例的 `label_accuracy` / `tool_router_*`）未进 CI；用一条命令跑并有空库守卫：
  `python -m scripts.run_container_eval -- python -m acis.evaluation.evals.runner --dataset acis/evaluation/benchmarks/datasets/enriched.json --seed 7 --save-traces --output-dir results/docker-verify/launcher`（见 `scripts/AGRiKG_SETUP.md` §八）。
  对照基线（**时段相关快照，见 `EVIDENCE_LEDGER.md` E038**）：`label_accuracy=0.8889`、
  `tool_router_recall/precision/exact=1.0`。该组读数绑定模拟传感器的时段项
  （`acis/reasoning/rule_engine/sensor_anomaly.py` 的 `_tod`）；跨时段会退化
  （同 seed 的另一时段实测 `0.8704/0.8611/0.7222`）。**不可跨时段直接做差值回归**，
  引用时必须注明运行时刻与容器 `TZ`；需要稳定复现时用 `ACIS_FIXED_NOW` 钉死时钟。