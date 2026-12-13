#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并/校验公开的论文结果数据库（data/paper_results/）。

    python script/collect_paper_results.py            # 校验 + 写 paper_results.json
    python script/collect_paper_results.py --check    # 只校验
    python script/collect_paper_results.py --summary  # 打印摘要

数据源：data/paper_results/sources/<paper_id>.json（人工抽取，一格一条 result）。
输出：  data/paper_results/paper_results.json（唯一发布文件，前端/外部都读它）。

原则
----
* 一格一个结果，带 unit 与会带来歧义的指标名（rWL ≠ HPWL，WNS 单位可能是 1e3 ps）。
* 只收录能从 PDF 表格里逐格核对的值；不确定的就不录。
* 每个 source 必须写清抽取工具、表号、页码，便于别人复核。
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # tools/ -> 项目根
PUB = ROOT / "data" / "public"
SRC = PUB / "sources"
OUT = PUB / "paper_results.json"
UNITS = PUB / "units.json"
SCHEMA_VERSION = "paper_results/1.1"

# 跨论文冲突策略（--allow-conflicts / --tol 会覆盖）
allow_conflicts = False
allow_tol = 5.0


def read_json(path: Path):
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def fail(msg: str) -> None:
    print(f"✗ {msg}", file=sys.stderr)
    raise SystemExit(1)


def validate(doc: dict, path: Path, units_cfg: dict) -> list[str]:
    errs: list[str] = []
    paper = doc.get("paper") or {}
    pid = paper.get("id")
    if not pid:
        errs.append("缺 paper.id")
    for k in ("title", "venue", "year", "citation"):
        if not paper.get(k):
            errs.append(f"缺 paper.{k}")
    if not doc.get("extraction") or not doc["extraction"].get("table"):
        errs.append("缺 extraction.table（表号）")

    metrics = {m["id"]: m for m in doc.get("metrics", [])}
    benchmarks = {b["id"] for b in doc.get("benchmarks", [])}
    if not metrics:
        errs.append("metrics 为空")
    if not benchmarks:
        errs.append("benchmarks 为空")
    for mid, m in metrics.items():
        if m.get("direction") not in ("min", "max"):
            errs.append(f"metrics[{mid}].direction 必须是 min/max")
        if not m.get("unit"):
            errs.append(f"metrics[{mid}] 缺 unit")

    seen = set()
    for i, r in enumerate(doc.get("results", [])):
        tag = f"results[{i}]"
        for k in ("method", "benchmark", "metric", "value", "unit"):
            if k not in r:
                errs.append(f"{tag} 缺 {k}")
        if r.get("metric") not in metrics:
            errs.append(f"{tag} metric={r.get('metric')!r} 未在 metrics 里声明")
        if r.get("benchmark") not in benchmarks:
            errs.append(f"{tag} benchmark={r.get('benchmark')!r} 未在 benchmarks 里声明")
        if not isinstance(r.get("value"), (int, float)):
            errs.append(f"{tag} value 不是数字：{r.get('value')!r}")
        conv = (units_cfg.get(r.get("metric")) or {}).get("map") or {}
        if r.get("unit") not in conv:
            errs.append(f"{tag} unit={r.get('unit')!r} 不在 units.json[{r.get('metric')}] 里（无法归一化）")
        seen.add((r.get("method"), r.get("benchmark"), r.get("metric")))

    rank_seen = set()
    for i, r in enumerate(doc.get("ranks", [])):
        tag = f"ranks[{i}]"
        if not isinstance(r.get("value"), (int, float)):
            errs.append(f"{tag} value 不是数字")
        if r.get("metric") not in metrics:
            errs.append(f"{tag} metric 未声明")
        rank_seen.add((r.get("method"), r.get("metric")))

    bm = (doc.get("paper") or {}).get("baseline_method")
    declared = {m.get("name") for m in doc.get("methods", [])}
    if bm and bm not in declared:
        errs.append(f"baseline_method={bm!r} 不在 methods 里")
    for m in doc.get("methods", []):
        if not m.get("name"):
            errs.append("methods[] 缺 name")
    return errs


def collect():
    units_cfg = read_json(UNITS) if UNITS.exists() else {}
    docs = []
    problems = []
    for path in sorted(SRC.glob("*.json")):
        doc = read_json(path)
        errs = validate(doc, path, units_cfg)
        if errs:
            problems += [f"{path.name}: {e}" for e in errs]
        docs.append((path, doc))
    if problems:
        print("✗ 数据有问题：", file=sys.stderr)
        for p in problems:
            print("  - " + p, file=sys.stderr)
        raise SystemExit(1)

    papers_by_id, benchmarks, metrics, methods_idx = {}, {}, {}, {}
    results, ranks = [], []
    seen, seen_rank = {}, {}
    cells, acks = {}, {}
    dup_skipped = 0

    def conflict(msg):
        print(f"[error] {msg}", file=sys.stderr)
        problems.append(msg)

    for path, doc in docs:
        pid = doc["paper"]["id"]
        src = f"sources/{path.name}"
        paper = papers_by_id.setdefault(pid, {
            **doc["paper"], "source_files": [], "extractions": [],
            "methods": []})
        for k in ("title", "venue", "year", "citation", "baseline_method"):
            a, b = paper.get(k), doc["paper"].get(k)
            if a and b and a != b:
                conflict(f"paper {pid}: {k} 不一致（{src} 与已有来源）：{a!r} != {b!r}")
        # links（arxiv / doi / code / openreview）按 key 合并；冲突报错
        links = paper.setdefault("links", {})
        for k, v in (doc["paper"].get("links") or {}).items():
            if v is None:
                links.setdefault(k, None)
                continue
            if not isinstance(v, str) or not v.strip():
                conflict(f"paper {pid}: links.{k} 必须是非空字符串")
                continue
            if k in ("doi", "arxiv") and "://" in v:
                conflict(f"paper {pid}: links.{k} 不要写完整 URL，只写编号（{v}）")
                continue
            if k in ("code", "url", "openreview", "pdf", "venue_url") and not v.startswith("http"):
                conflict(f"paper {pid}: links.{k} 需要完整 URL（{v}）")
                continue
            if links.get(k) and links[k] != v:
                conflict(f"paper {pid}: links.{k} 不一致：{links[k]!r} != {v!r}（{src}）")
            links[k] = v
        for k, v in (doc["paper"].get("conflict_ack") or {}).items():
            acks.setdefault(k, v)
        ex = dict(doc.get("extraction") or {})
        if ex:
            ex["file"] = path.name
            paper["extractions"].append(ex)
            paper.setdefault("extraction", ex)
        if src not in paper["source_files"]:
            paper["source_files"].append(src)

        for m in doc.get("methods", []):
            cur = methods_idx.setdefault(m["name"], {
                "name": m["name"], "idea": None, "idea_source": None, "papers": []})
            if m.get("idea"):
                if cur["idea"] and cur["idea"] != m["idea"]:
                    print(f"[warn] method {m['name']}: idea 在 {src} 里写法不同，保留第一个",
                          file=sys.stderr)
                cur["idea"] = cur["idea"] or m["idea"]
                cur["idea_source"] = cur["idea_source"] or m.get("idea_source")
            if pid not in cur["papers"]:
                cur["papers"].append(pid)
            if m["name"] not in paper["methods"]:
                paper["methods"].append(m["name"])

        for b in doc["benchmarks"]:
            cur = benchmarks.setdefault(b["id"], {"id": b["id"],
                                                 "family": b.get("family", ""),
                                                 "label": b.get("label", b["id"])})
            if b.get("family") and cur["family"] and cur["family"] != b["family"]:
                conflict(f"benchmark {b['id']}: family 冲突 "
                         f"{cur['family']} vs {b['family']}（{src}）")

        for m in doc["metrics"]:
            cur = metrics.setdefault(m["id"], {"id": m["id"],
                                              "label": m.get("label", m["id"]),
                                              "direction": m["direction"],
                                              "unit": m["unit"],
                                              "units": []})
            if cur["direction"] != m["direction"]:
                conflict(f"metric {m['id']}: direction 冲突（{src}）")
            if cur.get("source") and m.get("source") and cur["source"] != m["source"]:
                print(f"[warn] metric {m['id']}: source 不一致"
                      f"（{cur['source']} vs {m['source']}），保留第一个", file=sys.stderr)
            cur.setdefault("source", m.get("source"))
            if m["unit"] not in cur["units"]:
                cur["units"].append(m["unit"])

        table = ex.get("table", "")
        for r in doc["results"]:
            key = (pid, r["method"], r["benchmark"], r["metric"])
            conv = units_cfg[r["metric"]]["map"][r["unit"]]
            prev = seen.get(key)
            if prev is not None:
                if abs(prev["value"] - r["value"]) < 1e-9 and prev["unit"] == r["unit"]:
                    dup_skipped += 1          # 重复加入=幂等，直接跳过
                    continue
                conflict(f"重复但取值冲突 {key}: {prev['value']}{prev['unit']}"
                         f"（{prev['table']}） vs {r['value']}{r['unit']}（{table}）")
                continue
            rec = {"paper": pid, "table": table,
                   "method": r["method"], "benchmark": r["benchmark"],
                   "metric": r["metric"], "value": r["value"], "unit": r["unit"],
                   "value_norm": r["value"] * conv,
                   "unit_norm": units_cfg[r["metric"]]["canonical"],
                   "note": r.get("note", "")}
            seen[key] = rec
            results.append(rec)
            cells.setdefault((r["method"], r["benchmark"], r["metric"]), []).append(
                (pid, rec["value_norm"], r["unit"], src))

        for r in doc.get("ranks", []):
            # average rank 是按“表”给的（Table 2 = ICCAD 8 设计，Table 3 = OpenROAD 6 设计）
            key = (pid, table, r["method"], r["metric"])
            prev = seen_rank.get(key)
            if prev is not None:
                if abs(prev["value"] - r["value"]) < 1e-9:
                    dup_skipped += 1
                    continue
                conflict(f"avg rank 冲突 {key}: {prev['value']} vs {r['value']}（{table}）")
                continue
            rec = {"paper": pid, "table": table, "method": r["method"],
                   "metric": r["metric"], "value": r["value"]}
            seen_rank[key] = rec
            ranks.append(rec)

    # ---- 跨论文核对：同一 (method, design, metric) 被多篇论文报告 ----
    cross, conflicts = [], []
    for (method, bench, metric), vals in sorted(cells.items()):
        if len({p for p, *_ in vals}) < 2:
            continue
        xs = [v for _, v, _, _ in vals]
        mean = sum(xs) / len(xs)
        spread = (max(xs) - min(xs)) / abs(mean) * 100 if mean else 0.0
        ack_key = f"{method}|{bench}|{metric}"
        entry = {"method": method, "benchmark": bench, "metric": metric,
                 "n": len(vals), "mean": mean, "min": min(xs), "max": max(xs),
                 "spread_pct": round(spread, 3),
                 "values": [{"paper": p, "value": v, "unit": u, "source": f}
                            for p, v, u, f in sorted(vals)],
                 "ack": acks.get(ack_key)}
        cross.append(entry)
        if spread > allow_tol and not entry["ack"]:
            conflicts.append(entry)

    if conflicts and not allow_conflicts:
        print(f"✗ 有 {len(conflicts)} 个跨论文冲突（极差 > {allow_tol:g}%）", file=sys.stderr)
        for c in conflicts:
            print(f"  - {c['method']} | {c['benchmark']} | {c['metric']}"
                  f"  极差 {c['spread_pct']:.1f}%", file=sys.stderr)
            for v in c["values"]:
                print(f"      {v['paper']}: {v['value']:.4g}（{v['unit']}）  {v['source']}",
                      file=sys.stderr)
            print(f"      处理：确认是口径不同就在该论文 source 里加 "
                  f"\"conflict_ack\": {{\"{c['method']}|{c['benchmark']}|{c['metric']}\": \"原因\"}}；"
                  f"否则修正数值", file=sys.stderr)
        print("  临时放行：--allow-conflicts", file=sys.stderr)
        raise SystemExit(1)
    acked = [c for c in cross if c["spread_pct"] > allow_tol and c["ack"]]
    for c in acked:
        print(f"[info] 已确认的跨论文差异：{c['method']}|{c['benchmark']}|{c['metric']}"
              f" {c['spread_pct']:.1f}%（{c['ack']}）", file=sys.stderr)

    if problems:
        print(f"✗ 合并后有 {len(problems)} 个问题（重复且冲突/元数据不一致），未写文件",
              file=sys.stderr)
        raise SystemExit(1)

    papers = list(papers_by_id.values())
    payload = {
        "schema": SCHEMA_VERSION,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "note": ("公开的论文结果数据库：一格一个值，带单位、表号与来源工具。"
                 "rWL 与 GP-HPWL 不是同一口径，不要混排比较。"
                 "同一 paper 可以有多个 source 文件，按 (method,benchmark,metric) 去重；"
                 "取值冲突会直接报错。"),
        "papers": papers,
        "benchmarks": list(benchmarks.values()),
        "metrics": list(metrics.values()),
        "methods": list(methods_idx.values()),
        "results": results,
        "ranks": ranks,
        "cross_paper": cross,
        "stats": {"papers": len(papers), "results": len(results), "ranks": len(ranks),
                  "benchmarks": len(benchmarks), "metrics": len(metrics),
                  "methods": len(methods_idx), "duplicates_skipped": dup_skipped,
                  "cross_paper": len(cross),
                  "cross_paper_conflicts": len(conflicts),
                  "cross_paper_ack": len(acked)},
    }
    return payload


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="只校验，不写文件")
    ap.add_argument("--allow-conflicts", action="store_true",
                    help="跨论文数值冲突时也继续（仅记录）")
    ap.add_argument("--tol", type=float, default=5.0,
                    help="跨论文冲突阈值（极差百分比，默认 5）")
    ap.add_argument("--summary", action="store_true", help="打印每个论文的收录情况")
    args = ap.parse_args()

    global allow_conflicts, allow_tol
    allow_conflicts = args.allow_conflicts
    allow_tol = args.tol
    payload = collect()
    if args.summary or args.check:
        st = payload["stats"]
        print(f"{st['papers']} 篇论文 · {st['methods']} 个方法 · {st['benchmarks']} 个设计 · "
              f"{st['metrics']} 个指标 · {st['results']} 条结果 · {st['ranks']} 条平均排名")
        for p in payload["papers"]:
            n = sum(1 for r in payload["results"] if r["paper"] == p["id"])
            tables = " + ".join(e.get("table", "") for e in (p.get("extractions") or []))
            print(f"  {p['id']:<18} {p['venue']:<10} {n:>4} 条  {tables}")
    if args.check:
        return 0
    PUB.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} "
          f"({OUT.stat().st_size/1024:.0f} KB, {payload['stats']['results']} results)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
