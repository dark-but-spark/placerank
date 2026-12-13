# PlaceRank

[在线演示](https://dark-but-spark.github.io/placerank/) · **芯片布局的“成绩管理范式”**：把已发表论文的方法和我们自己的实验，放进同一套可查询、可排序、可设基线的排行榜。

- **给 AI 用**：`placerank` 命令行 + skill，增删改查都是稳定接口（JSON 可机读）。
- **给人看**：本地网页，按电路一张榜，点开看思路、消融、逐 seed、出处。
- **两套数据分开**：论文数据可公开；自己的实验数据只在本机（`gitignore` + 示例模板，公开仓库里没有数字）。
- **可扩展**：加一批实验、加一篇论文、换基线、加指标/基准电路。

> 字段细节与操作手册见本地长版 `README.reference.md`（含具体数字，不入库）。
> 独立项目：`pip install -e .` 后得到 `placerank` 命令；仓库只含代码/注册表/示例，
> 私有数据（`meta_overlay.json`、`data/notes.json`、`data/batches/*`）不入库。

---

## 三种入口

```bash
placerank serve --open                 # 网页：http://127.0.0.1:8770
placerank query --metric hpwl --bench superblue18 --top 10
placerank query --metric drc --bench ariane133 --source paper --json
placerank show "20261128_opening_strategies"
```

| 命令 | 作用 |
|---|---|
| `query` / `show` | **只读查询**：按指标排序、按电路/来源过滤、导出 JSON |
| `import` / `arm` | 加数据：CSV 归档 / 手写数字（三档精度） |
| `baseline` | 看/设/重置每个电路的基线 |
| `note` | 写批次或臂的注释（覆盖层，不改归档） |
| `papers` | 公开论文库：`list` / `check` / `collect`（幂等 + 冲突报错） |
| `site` | 导出**只含论文数据**的静态站点（GitHub Pages 用） |
| `metric` / `bench` | 指标、基准电路注册表（加维度/加电路不改代码） |
| `audit` | 数据连接体检：断裂引用、基线缺口、外链覆盖、论文覆盖矩阵、跨论文一致性 |
| `conflicts` | 跨论文数值冲突：同方法/设计/指标在不同论文里的取值、极差、来源文件 |
| `build` / `check` / `state` / `serve` | 重建、体检、看状态、起站点 |

skill：`skills/placerank-add-data/SKILL.md`（已装到 `~/.pi/agent/skills/`），
教 AI 走「判断数据属于哪层 → 写入 → 校验 → 收口」的固定流程。

---

## 公开站点（GitHub Pages）

<https://dark-but-spark.github.io/placerank/> —— 只含**已发表论文**的数据：

```bash
placerank site --out dist        # 生成静态站点（public_only，无内部 run）
python -m http.server -d dist 8781
```

原则：公开页面上只允许出现论文数据。`site` 会把 bundle 降级为
`public_only=true`：只保留 `source=paper` 的臂与实验，基线只取论文里的 DREAMPlace 值，
内部 run、注释、基线、逐 seed 全部不导出。GitHub Actions（`.github/workflows/pages.yml`）
在 push 到 `main` 时自动构建并部署，构建后还会断言“没有任何非 paper 臂”。

---

## 数据模型

实体、连接约束、存储分层与云端快照设计见 [`docs/data-model.md`](docs/data-model.md)。

```bash
placerank audit           # 规模 + 连接完整性 + 基线缺口 + 外链覆盖 + 覆盖矩阵
placerank audit --json    # 给脚本/CI 用（有断裂引用时退出码 1）
```

---

## 数据边界（关键）

```
data/public/          公开：论文表格 + 思路 + 单位归一化 + 表号复核（随仓库发布）
data/registry.json    公开：指标/基准电路注册表（加维度/加电路只改这里）
data/batches/*        私有：离线 per_seed CSV（gitignore，只留 README）
data/additions/*.json 私有：手写数字（gitignore，保留 example.json）
meta_overlay.json     私有：批次注释/基线/账本臂（gitignore，保留 example）
data/notes.json       私有：网页写的注释（gitignore）
data/baselines.json   私有：选定的基线（gitignore）
web/data/             生成物：上面合并结果（⚠ 含私有数字，不要部署）
```

- 公开仓库（GitHub）只含代码、注册表与示例；私有文件被 gitignore，`placerank check` 会拦住被误跟踪的私有数据。
- `web/data/site-data.json` 是**混合产物**：只在本机用，不要传到任何公网位置。

---

## 现在实现了什么

| 目标 | 状态 | 说明 |
|---|---|---|
| 统一排行榜（论文 + 自己实验） | ✅ | 文献臂带 `文献` 徽章，基线是各自论文的 DREAMPlace |
| 命令行修改/访问/查询 | ✅ | `query/show/import/arm/baseline/note/papers`，均支持 `--json` |
| AI 可用的 skill | ✅ | 覆盖加 run、加论文、注释、基线、校验、排错 |
| 网页查看 | ✅ | 10 个指标（3 主 + 7 文献）、详情页、论文 bar 图、点击高亮 |
| 私有数据不上云 | ✅ | 私有文件 gitignore + 示例模板；`check` 检测被跟踪的私有文件 |
| 设置 baseline | ✅ | 电路级默认 + 网页 `⌖` / CLI 覆盖；论文级 `baseline_method` |
| 防重复写入 | ✅ | 论文库：同值幂等跳过、异值报错；批次导入：`--force` |
| 扩充指标（论文） | ✅ | `placerank metric --add` 或改 `data/registry.json` + `units.json` |
| 扩充指标（自有 run） | ✅ | registry 里给 `columns.wide` 指向 per-seed CSV 列即可 |
| 扩充 benchmark | ✅ | `placerank bench --add --family --order`，排序与分组都由 registry 驱动 |
| 云端同步/多人 | ❌ | 单机工具；公开库可另存，私有数据不设计同步 |

---

## 扩展点（按改动成本排序）

1. **新论文 / 新表格**：写 `data/paper_results/sources/<id>.json` → `placerank papers collect`。
2. **新实验批次**：`placerank import <目录>` 或 `arm spec.json` → `placerank build`。
3. **换基线**：`placerank baseline --bench X --exp E --key K`（或网页行内 `⌖`）。
4. **新指标**：`placerank metric --add <id> --label ... --unit ... --direction min`
   （论文指标再加 `--paper-id`；自有 run 的指标再加 `--column best_xxx`）→ 前端自动出现。
5. **新基准电路**：`placerank bench --add <id> --family "ICCAD 2015" --order 8`。
6. **新论文表格**：见 `data/paper_results/README.md`，`placerank papers collect`。

---

## 快速开始

```bash
git clone https://github.com/dark-but-spark/placerank && cd placerank
pip install -e .

# 首次：从示例长出本地状态（这些文件不会进 git）
cp meta_overlay.example.json meta_overlay.json
cp data/notes.example.json data/notes.json
cp data/baselines.example.json data/baselines.json

placerank import <你的批次目录>       # 放自己的实验
placerank baseline --bench superblue18 --exp <批次> --key fixed_global
placerank check
placerank query --metric hpwl --top 10
placerank serve --open
```

数据自洽时 `check` 只输出一行；基线指向不存在的臂、注释拼错 id 会直接报错。
