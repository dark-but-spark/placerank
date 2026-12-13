---
name: placerank-add-data
description: Add or annotate EXPlace experiment data and published paper results in PlaceRank (.local/PlaceRank), then rebuild the board. Use when the user says "把这批 run 加到 PlaceRank", "加几条结果", "把这篇论文的表格加进去", "把 baseline 换成 uniform", "给这批实验写注释", or asks why a number/method is missing from the ranking. Also documents the `placerank` CLI.
---

# PlaceRank 加数据（run 结果 / 论文结果）

工具位置：`D:\project\PSS-MLOHI\EXPlace\.local\PlaceRank`（独立 git 仓库）。
所有数据在它的 `data/` 下；公开论文库在**父仓库** `data/paper_results/`。
前端只读生成物 `web/data/site-data.json` —— **永远不要手改**。

## 0. 先选路径

| 手上是什么 | 走哪条 |
|---|---|
| 归档目录（含 `per_seed_metrics.csv`） | `placerank import` |
| 几个数字（聊天/截图/LEDGER 正文） | 写 spec.json → `placerank arm` |
| 论文表格里的方法×设计×指标 | `data/paper_results/sources/<id>.json` → `placerank papers collect` |
| 只是想改标题/研究问题/备注 | `placerank note`（或网页 `✎`） |
| 只是想换基线 | `placerank baseline`（或网页行内 `⌖`） |
| 页面缺一条臂 | 先 `placerank build --print` 看 id/bench 是否拼错 |
| 只想查数/导出给脚本 | `placerank query` / `placerank show`（见 §D） |

CLI 入口：`placerank <命令>`（已 `pip install -e .`）；没装就用 `python -m placerank.cli <命令>`。
新增指标/电路不用改代码：`placerank metric --add ...` / `placerank bench --add ...`（见 §E）。
所有命令都在仓库根 `D:\project\PSS-MLOHI\EXPlace` 下跑。

---

# A. 加入几条运行结果

## A1. 有 CSV（从云端取回的归档）

```bash
placerank import <归档目录>              # 用目录名当实验 id
placerank import <目录> --id 20261210_xxx
```

- 必备：`per_seed_metrics.csv`；可选 `README.md`（详情页“目的/结论”从它抽）。
- 认两套 schema：wide（`best_gp_hpwl/best_tns/...`）与 long（`run,config,benchmark,seed,best_gp_hpwl,...`）。
- 导入后会逐臂打印 `bench / key / n / best`，**n 或量级不对就停下检查 CSV**。

## A2. 只有数字（没有 CSV）

写 `spec.json`：

```json
{
  "id": "20261210_xxx",
  "title": "批次标题",
  "question": "这一批要回答什么",
  "tags": ["warm-start"],
  "refs": ["explace"],
  "arms": [
    {"bench": "superblue18", "key": "op_u25", "label": "uniform @25（B 臂）",
     "mode": "uniform", "seeds": [500.0, 505.0], "seed_ids": [3, 7], "evals": 17},
    {"bench": "superblue1", "key": "op_u25", "label": "uniform @25",
     "best": 500.0, "n": 3, "tns_best": -1000.0}
  ]
}
```

```bash
placerank arm spec.json        # 校验 + 写入 data/additions/<id>.json + 重建
```

精度三档（优先高的）：`rows`（逐 seed 全字段）> `seeds`（逐 seed best HPWL）> `best`（只有聚合值）。
字段：`bench`、`key`、`label`、`mode`（adaptive/frozen/uniform/warm/probe/opening/evaluation/grid/inner/postproc/other/paper）、
`final`、`tns_best`、`wns_best`、`evals`、`wall`（秒）、`sd`、`best_episode`、`note`。

**单位**：HPWL 内部是原始 fp；写 `"unit": "M"` 表示整条臂用百万，数值 < 1e5 时也会自动按百万换算并警告。

## A3. 注释与基线

```bash
placerank note --exp 20261210_xxx --question "评估次数 vs 初始点能否互相替代？" --note "⚠ 1 seed，描述性"
placerank note --arm "20261210_xxx|superblue18|op_u25" --label "uniform @17（A 臂）"
placerank note --exp 20261210_xxx --note -           # "-" = 清除该字段覆盖

placerank baseline --list
placerank baseline --bench superblue18 --exp 20261124_B0u_sb18 --key uniform
placerank baseline --bench superblue18 --reset       # 回 meta_overlay 默认
```

注释写 `data/notes.json`（只存“人改过的字段”，空值=删除覆盖）、基线写 `data/baselines.json`。
网页里 `✎` / `⌖` 是同一套实现。

---

# B. 加入论文结果 + 思路

公开库在**父仓库**，可随 GitHub 发布；一格一个值，先写 source 再合并：

```bash
placerank papers list      # 现有论文/方法/思路
vim data/paper_results/sources/<id>.json      # 或让 agent 写
placerank papers check     # 校验（重复格/未声明指标/单位无法归一化都会报错）
placerank papers collect   # 合并成 paper_results.json
placerank build            # 文献臂进入板面
```

`source` 文件结构（最小可用）：

```json
{
  "paper": {"id": "xxx2026", "title": "...", "venue": "ICLR 2026", "year": 2026,
            "citation": "...", "baseline_method": "DREAMPlace"},
  "extraction": {"tool": "pdftotext -table (xpdf 4.06)", "table": "Table 2",
                 "page": 8, "date": "2026-12-10", "verified": "抽 3 格与 PDF 对照"},
  "methods": [
    {"name": "EXPlace", "idea": "专家 mask + step 奖励的 RL，再 DPO 微调", "idea_source": "原文 §3/§4"}
  ],
  "metrics": [{"id": "rWL", "label": "routed wirelength", "unit": "m", "direction": "min"}],
  "benchmarks": [{"id": "superblue18", "family": "ICCAD 2015"}],
  "results": [{"method": "EXPlace", "benchmark": "superblue18", "metric": "rWL",
               "value": 55.8, "unit": "m"}],
  "ranks": [{"method": "EXPlace", "metric": "rWL", "value": 1.38}]
}
```

规则：

0. **同一篇论文可以拆成多个 source 文件**（如 Table 2 = ICCAD、Table 3 = OpenROAD），
   只要 `paper.id` 相同。合并按 `(paper, method, benchmark, metric)` 去重：
   值相同 = 重复加入 → 静默跳过（幂等）；值不同 → **直接报错**、不写文件。
   所以「同一批文献数据加两次」是安全的。
1. **一个格子一条 result**，`unit` 必填；同名指标单位可以不同（WNS: `ns` vs `1e3 ps`），
   换算系数写在 `data/paper_results/units.json`，新单位必须补进去，否则 `papers check` 报错。
2. 指标 id 用统一名：`rWL / rOverflowH / rOverflowV / NVP / WNS / TNS`
   （原文叫 `rO-H`/`rO-V` 的写 `metric_aliases` 或在抽取时映射）。
3. `methods[].idea` 一句话说清“怎么做布局”，必须能指回原文；核实不了就写 `idea: null` +
   `idea_source: "未从原文核实"`，**不要编**。
4. `paper.baseline_method` 决定文献臂的 Δ% 参照（默认 DREAMPlace）。
   该设计若没有基线值，页面显示「无基线」，不会算 Δ%。
5. 只收表格里印出来的数；正文叙述的“提升 3.41%”不是原始值，不收。

### 跨论文核对（加完必看）

```bash
placerank papers collect      # 有未确认的跨论文冲突会直接失败，并打印两边的数值 + 文件路径
placerank conflicts           # 看所有 >5% 的差异（--json 可机读）
```

- 同一个 `(method, design, metric)` 被两篇论文报告时：≤1% 视为一致，>5% 视为口径不同。
- 口径确实不同 → 在该论文 source 里登记原因，不用改数值：
  `"conflict_ack": {"DREAMPlace|superblue18|WNS": "PPAPlace 用 LaMPlace 的 STA 设置"}`
- 录错了 → 改 source 数值再 collect。
- `--allow-conflicts` 只用于临时放行（不留记录），不要当常态。

加完后页面上：左栏多出 rWL/rOvH/rOvV/NVP/DRC/Power/Area 指标 chip，文献臂带 `文献` 徽章参与排序，
点开能看到「思路 → 同表对比 → 全部指标 → 出处」；「公开数据 · 论文」视图按设计画一组横条。

### 指标来源（页面会显示）

| 指标 | 谁产出的 | 单位 |
|---|---|---|
| HPWL | DREAMPlace（全局布局） | 原始 fp |
| TNS / WNS | OpenTimer / OpenROAD STA | ns |
| rWL | OpenROAD global router | m |
| rOverflowH / rOverflowV | OpenROAD global router | % |
| NVP | OpenROAD global router | ×1e3 |
| DRC | OpenROAD detailed routing | 计数 |
| Power | OpenROAD | W |
| CellArea | OpenROAD | ×1e4 µm² |

设计分组：`superblue1/3/4/5/7/10/16/18` = ICCAD 2015；`ariane133/ariane136/bp/bp_be/bp_fe/swerv_wrapper`
= OpenROAD benchmarks。

---

# D. 查询（只读，给 AI / 脚本用）

```bash
placerank query --metric hpwl --bench superblue18 --top 10
placerank query --metric rwl --source paper --top 5 --json
placerank query --metric drc --bench ariane133 --basis best --json
placerank show "20261128_opening_strategies"       # 一个批次的全部臂（JSON）
placerank show "20261210_xxx|superblue18|op_u25"   # 一条臂
placerank state --json                             # 路径 + 当前基线/注释
```

- 指标名：`hpwl tns wns rwl roverflowh roverflowv nvp drc power cellarea`
- `--source all|records|ledger|manual|paper`，`--basis best|final`，`--top N`
- 返回按 Δ% 升序（**越前越好，负值=更好**）；文献臂的 Δ% 相对各自论文的 DREAMPlace。
- 汇报结论时写清参照：`vs EXPlace` / `vs uniform` / `vs DREAMPlace`。

# C. 收口（每次必做）

```bash
placerank check            # 基线/注释是否指向不存在的臂 + 构建是否通过
placerank papers check     # 改了论文库时
placerank build            # 或 placerank serve 里点「重 建 数 据」
placerank state            # 看当前基线与注释覆盖
```

# E. 加指标 / 加基准电路（改注册表，不改代码）

```bash
placerank metric --list
# 论文指标（来源 OpenROAD 等）
placerank metric --add congestion --label Congestion --unit % --source "OpenROAD global router"   --kinds paper --paper-id Congestion
# 自有 run 的新指标：指向 per_seed_metrics.csv 的列名
placerank metric --add max_disp --label MaxDisp --unit um --source "DREAMPlace"   --kinds internal --column best_max_disp --column-final final_max_disp
placerank bench --add ispd17_a --label ispd17_a --family "ISPD 2017" --order 30
placerank metric --remove congestion
```

写的是 `data/registry.json`，前端与 CLI 都从这里生成指标/排序，改完自动 `build`。

## 硬规则

1. **不手写数字**：只从 `per_seed_metrics.csv` 或显式 `rows/seeds/best` 进来；不抄 README 正文。
2. **不改生成物**：`web/data/*` 随时重建；要改就改 `data/` 或 `meta_overlay.json`。
3. **不动归档**：`experiment_records/`、`research/LEDGER.md` 只读；LEDGER 只追加更正行。
4. **n=1 或 3 seed**：只能写“描述性”；差值落在 seed sd（页面条纹）内不算结论。
5. **评估次数不同**：同时报墙钟，否则“更少评估”会被误读成“更强”。
6. **只改一个变量**：内层改动冻结外层（`reward_weight_mode=fixed`）。
7. **文献臂与内部臂不混着比**：文献 Δ% 相对 DREAMPlace，内部 Δ% 相对电路基线；
   汇报时写清“vs EXPlace / vs uniform / vs DREAMPlace”。
8. 写完跑 `placerank check`；报错就修 `data/*.json`，别绕过。
9. **私有数据不出本机**：`data/`、`web/data/` 是自有实验数据/合并产物，不要 push、
   不要部署到公网；可公开的只有父仓库 `data/paper_results/`。`placerank check` 会提示 remote 风险。

## 排错

| 现象 | 处理 |
|---|---|
| `import` 后 0 条臂 | CSV 列名不认识：看 `build_data.py: canonical_row`（wide/long） |
| 页面没更新 | `placerank build` 后强刷；file:// 打开要重新双击 |
| `check` 说基线指向不存在的臂 | `placerank baseline --list` 找正确 `exp|key`，或 `--reset` |
| 数字变成 0.00M | HPWL 量级写错：用 `241200000` 或 `"unit":"M"` |
| 文献臂没出现 | 没跑 `placerank build`；或 `paper.baseline_method` 不在 `methods` 里被 check 拦下 |
| `papers check` 说 unit 无法归一化 | 往 `data/paper_results/units.json` 补 `{单位: 系数}` |
| 想删掉某条手工臂 | 删 `data/additions/<id>.json` 后 `placerank build` |
