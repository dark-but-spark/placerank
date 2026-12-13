# 数据模型与存储

PlaceRank 管的是「**谁** 在 **哪个电路** 上、用 **什么指标**、达到了 **多少**，以及 **拿什么当基线**」。
所有数字都挂在实体上，不允许孤立数字。

## 1. 实体与关系

```
papers ──< methods ──< results >── benchmarks
   │                      │
   └─ links(arxiv/doi/code)│
                          └──< metrics（id / unit / direction / source）

experiments ──< arms >── benchmarks
                 │   └──< metrics
                 ├── baseline（每条臂引用一个基线：电路级 或 论文级）
                 └── notes（覆盖层，不修改原始记录）
```

| 实体 | 文件 | 关键字段 |
|---|---|---|
| paper | `data/public/sources/*.json` | `id, title, venue, year, citation, links{arxiv,doi,code,...}, baseline_method` |
| method | 同上 `methods[]` | `name, idea, idea_source` |
| result | 同上 `results[]` | `paper, method, benchmark, metric, value, unit`（+ `value_norm` 由 units.json 算出） |
| benchmark | `data/registry.json` + sources | `id, label, family, order` |
| metric | `data/registry.json` | `id, label, unit, direction, source, kinds, paper_id, columns.wide` |
| arm | 由 build 生成 | `exp, bench, key, source(records/ledger/manual/paper), best{}, final{}, n, evals` |
| experiment | `experiment_records/` 或 `data/additions/` | `id, title, question, tags, refs, control` |
| run/seed | `per_seed_metrics.csv` | 逐 seed 一行，指标列由 registry 的 `columns.wide` 决定 |

## 2. 连接是怎么保证的

1. **指标必须先注册**：`results[].metric` 必须在论文 source 的 `metrics` 里声明，
   且能对上 `units.json` 的换算表；否则 `papers check` 拒绝。
2. **电路必须先声明**：`results[].benchmark` 必须在 source 的 `benchmarks` 里出现。
3. **去重**：合并键 `(paper, method, benchmark, metric)`；同值幂等跳过、异值报错。
4. **文献臂的基线**：`paper.baseline_method`（默认 DREAMPlace）在同一张表里必须有对应行，
   否则该设计显示「无基线」，不算 Δ%。
5. **内部臂的基线**：`benchmarks.<id>.baseline`（`meta_overlay.json`）指向 `exp|key`；
   `placerank check` 会校验它是否存在。
6. **全量体检**：`placerank audit` 打印规模、断裂引用、基线缺口、外链覆盖、论文覆盖矩阵。

## 3. 跨论文一致性（同名方法被多篇论文报告）

`(method, benchmark, metric)` 不是唯一键——不同论文可以各自报告同一个格子。
PlaceRank **不合并**它们，而是并列 + 计算浮动：

| 极差 | 判定 | 处理 |
|---|---|---|
| ≤1% | 一致 | 可直接看均值 |
| 1–5% | 基本一致 | 默认看原值，均值仅供参考 |
| >5% | 口径不同 | 不取平均；必须在 source 里登记原因 |

`placerank conflicts` 列出所有 >5% 的格子，带**来源文件**（`data/public/sources/*.json`）和数值；
`papers collect` 遇到未登记的冲突会**直接报错并列出两边的位置**，让 agent / 人决定：

- 确实口径不同 → 在该论文 source 里加
  `"conflict_ack": {"DREAMPlace|superblue18|WNS": "为什么不同"}`；
- 录错了 → 改数值后重新 collect。

网页上：文献行显示 `N 篇 · ±x%`，侧栏有「跨来源核对」入口，文献详情有
「跨论文核对」表（各论文原值、均值、极差、判定/已确认）。

## 4. 现在怎么存

```
公开（随仓库 / 网站发布）
  data/registry.json            指标与电路注册表
  data/public/                  论文库：sources/*.json → paper_results.json（+ manifest 由 site 生成）

私有（本机，gitignore）
  experiment_records/<批次>/per_seed_metrics.csv   云端跑出来的逐 seed 数据
  data/batches/<批次>/                             离线副本（可选）
  data/additions/*.json                            手写数字
  meta_overlay.json / data/notes.json / data/baselines.json

生成物（唯一的读取面）
  web/data/site-data.json       内部 + 论文的合并 bundle
  dist/                         公开站点（只有论文数据，GitHub Pages 发布）
```

选文件的理由：可 diff、可 review、可手改、无需服务；数据量（几百条臂 / 几千个 seed）远未到需要数据库。

## 5. 云端版本：固定数据

Pages 上的数据是**只读快照**，不提供写接口：

- `placerank site` 只导出 `source=paper` 的臂与实验，内部 run / 注释 / 基线全部剔除；
- 同时生成 `data/manifest.json`：`generator`、`generated_at`、`stats`、`files{sha256}`、
  `immutable_snapshot: true`；
- 版本 = git commit（构建时）+ manifest 的 sha256（数据内容）；两者一起就能锁定“当时看的是哪份数据”；
- 想更新快照就重新跑 Actions，不改历史。

也就是说：**云端不存可变状态**，不存在“两个人同时写”的问题。

## 6. 如果以后要上数据库

读写分离，先加 SQLite（单机/CI）再考虑 Postgres（多人）：

```sql
papers(id TEXT PK, title, venue, year, citation, links JSON, baseline_method)
methods(name TEXT PK, idea, idea_source)
benchmarks(id TEXT PK, label, family, ord INTEGER)
metrics(id TEXT PK, label, unit, direction, source, kinds JSON, paper_id)
results(paper, method, benchmark, metric, value REAL, unit, value_norm REAL,
        PRIMARY KEY (paper, method, benchmark, metric))      -- 天然去重
experiments(id TEXT PK, title, question, tags JSON, source)
arms(id TEXT PK, exp, bench, key, source, n, evals, wall,
     best JSON, final JSON, paper_base JSON)
runs(arm, seed, metric, value REAL, episode INTEGER)          -- 逐 seed 长表
notes(scope, target_id, field, value, updated_at)             -- 覆盖层
baselines(bench, exp, key, label, set_at)                     -- 电路级基线
```

迁移路径：现在的 JSON 就是导出格式，写一个 `placerank db import` 即可灌入；
读路径仍然是 `build_data`（SQLite/Postgres 只替换 loader，前端不用动）。

## 7. 约束清单（改数据前先看）

- 论文数字只能来自表格（正文里的“提升 3.41%”不收）；单位原样记录，只做 `units.json` 换算。
- 新指标：`placerank metric --add`；新电路：`placerank bench --add`；不要改代码。
- 内部数据永远不进公开库；`placerank check` 会拦住被 git 跟踪的私有文件。
- `placerank audit` 有断裂引用时退出码非 0，可以挂到 CI。
