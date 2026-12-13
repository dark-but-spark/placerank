#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""placerank —— 一个可调用的命令行工具。

    placerank serve                    # 起本地站点 http://127.0.0.1:8770
    placerank build [--print]          # 只重建 web/data/site-data.json
    placerank check                    # 数据/基线/注释体检（跑一次构建）
    placerank import <归档目录> [--id X]  # 把一批 per_seed 归档放进 data/batches/
    placerank arm <spec.json>          # 手工补臂（逐 seed 数字）到 data/additions/
    placerank baseline --list | --bench X [--exp E --key K] | --bench X --reset
    placerank note --exp ID [--question ...] [--note ...]
    placerank note --arm "<exp>|<bench>|<key>" [--label ...] [--note ...]
    placerank papers [list|check|collect]  # 公开论文结果库（父仓库 data/paper_results/）
    placerank state [--json]           # 看当前基线/注释覆盖
    placerank version

设计：CLI 只是薄壳——真正的逻辑在 build_data.py / add_data.py / server.py /
script/collect_paper_results.py，保证「网页按钮」「CLI」「cron」走同一条实现。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from . import __version__
from .paths import (BASELINES, COLLECTOR, DATA, HOME, NOTES, PUBLIC_PAPERS,
                    ROOT, WEB)

# Windows 控制台默认 GBK，✓ / 中文组合会抛 UnicodeEncodeError
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _bootstrap():
    """把 HOME 放进 sys.path，导入仓库里的实现模块。"""
    h = str(HOME)
    if h not in sys.path:
        sys.path.insert(0, h)


def _load(name: str):
    _bootstrap()
    return __import__(name)


def _run(argv: list[str], cwd=HOME) -> int:
    return subprocess.call([sys.executable, *argv], cwd=str(cwd))


def _read(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def cmd_build(args) -> int:
    bd = _load("build_data")
    payload = bd.build()
    if args.print:
        print(json.dumps(payload["stats"], ensure_ascii=False, indent=2))
        for b in payload["benchmarks"]:
            print(f"{b['label']:<14} arms={b['count']:>3}  baseline={b['baseline']['label']}")
        return 0
    out = bd.write_payload(payload)
    st = payload["stats"]
    print(f"✓ {out.relative_to(HOME)}  {out.stat().st_size/1024:.0f} KB")
    print(f"  {st['experiments']} 批次 · {st['arms']} 臂 "
          f"(归档 {st['records_arms']} · 账本 {st['ledger_arms']} · 手工 {st['manual_arms']}) "
          f"· {st['seeds']} (run,seed)")
    papers = payload.get("papers") or {}
    if papers.get("papers"):
        ps = papers.get("stats", {})
        print(f"  公开文献 {ps.get('papers', '?')} 篇 / {ps.get('results', '?')} 条 "
              f"→ 文献臂 {sum(1 for a in payload['arms'] if a['source'] == 'paper')} 条")
    return 0


def cmd_serve(args) -> int:
    path = WEB / "data" / "site-data.js"
    if not path.exists() and not args.no_build:
        print("data missing -> building ...")
        cmd_build(SimpleNamespace(print=False))
    if args.open:
        import threading
        import webbrowser
        url = f"http://{args.host if args.host != '0.0.0.0' else '127.0.0.1'}:{args.port}/"
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    return _run(["server.py", "--host", args.host, "--port", str(args.port)]
                + (["--no-build"] if args.no_build else []))


def cmd_check(args) -> int:
    ad = _load("add_data")
    rc = 0
    try:
        ad.cmd_check(SimpleNamespace())
    except SystemExit as exc:
        rc = int(exc.code or 1)

    # 隐私自检：私有实验数据只在本机，别让 git 把它带出去
    def git(*a):
        return subprocess.run(["git", "-C", str(HOME), *a],
                              capture_output=True, text=True).stdout.strip()

    remotes = git("remote", "-v")
    private = [f for f in git("ls-files", "meta_overlay.json", "data/notes.json",
                              "data/baselines.json", "data/batches", "data/additions",
                              "web/data").splitlines()
               if f and not f.endswith(("example.json", ".gitkeep", "README.md"))]
    if private:
        print("⚠ 这些私有数据被 git 跟踪了，push 前务必移出：")
        for f in private[:10]:
            print("    " + f)
        print("    （meta_overlay / notes / baselines / batches / additions / web/data 都应 gitignore）")
        rc = rc or 1
    elif remotes:
        print("✓ 隐私边界：remote 上只有代码/注册表/示例，私有数据未跟踪")
    else:
        print("✓ 隐私边界：无 remote，web/data/ 未被跟踪")
    return rc


def cmd_import(args) -> int:
    ad = _load("add_data")
    try:
        ad.cmd_import(SimpleNamespace(path=args.path, id=args.id, force=args.force))
    except SystemExit as exc:
        return int(exc.code or 1)
    return 0


def cmd_arm(args) -> int:
    ad = _load("add_data")
    try:
        ad.cmd_arm(SimpleNamespace(spec=args.spec, force=args.force))
    except SystemExit as exc:
        return int(exc.code or 1)
    return 0


def cmd_baseline(args) -> int:
    ad = _load("add_data")
    ns = SimpleNamespace(bench=args.bench, exp=args.exp, key=args.key,
                         label=args.label, reset=args.reset, list=args.list)
    try:
        ad.cmd_baseline(ns)
    except SystemExit as exc:
        return int(exc.code or 1)
    return 0


def cmd_note(args) -> int:
    ad = _load("add_data")
    ns = SimpleNamespace(exp=args.exp, arm=args.arm, title=args.title,
                         question=args.question, note=args.note,
                         purpose_md=args.purpose_md, conclusion_md=args.conclusion_md,
                         tags=args.tags, label=args.label, mode=args.mode)
    try:
        ad.cmd_note(ns)
    except SystemExit as exc:
        return int(exc.code or 1)
    return 0


def cmd_papers(args) -> int:
    if not COLLECTOR.exists():
        print(f"✗ 找不到 {COLLECTOR}（公开库采集脚本在父仓库 script/）", file=sys.stderr)
        return 2
    if args.action in ("check", "collect"):
        flags = ["--check"] if args.action == "check" else []
        if args.tol != 5.0:
            flags += ["--tol", str(args.tol)]
        if args.allow_conflicts:
            flags += ["--allow-conflicts"]
        return _run([str(COLLECTOR), *flags], cwd=ROOT)
    if args.action == "list":
        p = _read(PUBLIC_PAPERS, {})
        if not p:
            print(f"没有公开库（{PUBLIC_PAPERS}）；先跑 placerank papers collect", file=sys.stderr)
            return 1
        st = p.get("stats", {})
        print(f"{st.get('papers', '?')} 篇 · {st.get('methods', '?')} 个方法 · "
              f"{st.get('benchmarks', '?')} 个设计 · {st.get('results', '?')} 条结果 "
              f"· schema {p.get('schema')}")
        for paper in p.get("papers", []):
            n = sum(1 for r in p.get("results", []) if r["paper"] == paper["id"])
            ex = paper.get("extraction") or {}
            print(f"  {paper['id']:<18} {paper.get('venue', ''):<12} {n:>4} 条  "
                  f"{ex.get('table', '')}{' p.' + str(ex['page']) if ex.get('page') else ''}")
        for m in p.get("methods", []):
            idea = m.get("idea")
            print(f"  - {m['name']:<20} {idea if idea else '（未核实思路）'}")
        return 0
    print("用法：placerank papers [list|check|collect]", file=sys.stderr)
    return 2


def cmd_state(args) -> int:
    payload = {"home": str(HOME), "root": str(ROOT),
               "baselines": _read(BASELINES, {}),
               "notes": _read(NOTES, {}),
               "papers": str(PUBLIC_PAPERS),
               "bundle": str(WEB / "data" / "site-data.json")}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"home      {HOME}")
    print(f"root      {ROOT}")
    print(f"bundle    {WEB / 'data' / 'site-data.json'}"
          + ("" if (WEB / 'data' / 'site-data.json').exists() else "  (缺失，先 build)"))
    print(f"papers    {PUBLIC_PAPERS}"
          + ("" if PUBLIC_PAPERS.exists() else "  (缺失)"))
    print(f"baselines {len(payload['baselines'])} 条自定义")
    for b, v in payload["baselines"].items():
        print(f"          {b}: {v.get('exp')}|{v.get('key')}")
    n_exp = len((payload["notes"].get("experiments") or {}))
    n_arm = len((payload["notes"].get("arms") or {}))
    print(f"notes     {n_exp} 个批次 / {n_arm} 条臂 有覆盖")
    data_files = sorted(p.name for p in DATA.glob("*.json")) if DATA.exists() else []
    print(f"data/     {', '.join(data_files) or '(空)'}")
    return 0


# --------------------------------------------------------------------------- #
# 静态站点（GitHub Pages）：只导出公开论文数据
# --------------------------------------------------------------------------- #
def public_payload(payload: dict) -> dict:
    """只保留论文臂/论文实验，并清掉内部基线数值——用于公开部署。"""
    paper_metrics = {m["id"] for m in payload["registry"]["metrics"]
                     if "paper" in (m.get("kinds") or [])}
    arms = [a for a in payload["arms"] if a["source"] == "paper"]
    exps = [e for e in payload["experiments"] if e["source"] == "paper"]
    dream = {}
    for a in arms:
        if a["key"] == "DREAMPlace":
            dream.setdefault(a["bench"], a.get("best") or {})
    benches = []
    for b in payload["benchmarks"]:
        if not any(a["bench"] == b["id"] for a in arms):
            continue
        nb = json.loads(json.dumps(b, ensure_ascii=False))
        base = nb.get("baseline") or {}
        nb["baseline"] = {
            "arm_id": None,
            "label": base.get("paper_label") or "文献基线（DREAMPlace）",
            "source": "data/public",
            "user_set": False,
            # 只用论文自己报告的 DREAMPlace 数值，避免把内部基线的 tns/wns 带出去
            "best": {k: v for k, v in (dream.get(b["id"]) or {}).items()
                     if k in paper_metrics and v is not None},
            "final": {},
            "paper_label": base.get("paper_label"),
        }
        nb["noise_sd"] = None
        nb["note"] = ""
        benches.append(nb)
    out = dict(payload)
    out.update({
        "arms": arms,
        "experiments": exps,
        "benchmarks": benches,
        "ledger_entries": [],
        "public_only": True,
        "stats": {"experiments": len(exps), "arms": len(arms), "records_arms": 0,
                  "ledger_arms": 0, "manual_arms": 0, "seeds": 0},
    })
    return out


def cmd_site(args) -> int:
    payload = public_payload(_payload())
    out = Path(args.out)
    if not out.is_absolute():
        out = Path.cwd() / out
    if out.exists() and args.clean:
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(WEB, out, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("data"))
    (out / "data").mkdir(exist_ok=True)
    (out / "data" / "site-data.js").write_text(
        "window.__PLACERANK_DATA__ = "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";" + chr(10),
        encoding="utf-8")
    (out / "data" / "site-data.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")

    # 云端“固定数据”：manifest 记录版本、计数与 sha256，任何人可核对
    raw_json = (out / "data" / "site-data.json").read_bytes()
    raw_js = (out / "data" / "site-data.js").read_bytes()
    manifest = {
        "schema": "placerank.site/1",
        "generator": f"placerank {__version__}",
        "generated_at": payload.get("generated_at"),
        "public_only": True,
        "immutable_snapshot": True,
        "stats": payload["stats"],
        "papers": [p["id"] for p in (payload.get("papers") or {}).get("papers", [])],
        "benchmarks": [b["id"] for b in payload["benchmarks"]],
        "metrics": [m["id"] for m in payload["registry"]["metrics"]],
        "files": {
            "site-data.json": hashlib.sha256(raw_json).hexdigest(),
            "site-data.js": hashlib.sha256(raw_js).hexdigest(),
        },
    }
    (out / "data" / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    st = payload["stats"]
    pub = payload.get("papers") or {}
    print(f"✓ 静态站点 -> {out}")
    print(f"  文献臂 {st['arms']} 条 · 论文 {len(pub.get('papers') or [])} 篇 · "
          f"{len(payload['benchmarks'])} 个设计")
    print(f"  只含公开论文数据；内部 run / 注释 / 基线未导出")
    print(f"  manifest: data/manifest.json  sha256={manifest['files']['site-data.json'][:12]}…")
    return 0


# --------------------------------------------------------------------------- #
# 数据体检：连接情况（arm↔benchmark/metric/baseline/paper）
# --------------------------------------------------------------------------- #
def cmd_audit(args) -> int:
    payload = _payload()
    reg = payload.get("registry") or {}
    metrics = reg.get("metrics") or []
    metric_ids = [m["id"] for m in metrics]
    internal_ids = [m["id"] for m in metrics if "internal" in (m.get("kinds") or [])]
    paper_ids = [m["id"] for m in metrics if "paper" in (m.get("kinds") or [])]
    benches = {b["id"]: b for b in payload["benchmarks"]}
    arms = payload["arms"]
    exps = {e["id"]: e for e in payload["experiments"]}
    papers = payload.get("papers") or {}
    paper_by_id = {p["id"]: p for p in papers.get("papers", [])}

    issues = []
    # 1) arm -> benchmark / metric
    for a in arms:
        if a["bench"] not in benches:
            issues.append(f"arm {a['id']} 的电路 {a['bench']} 不在 benchmark 列表")
        for k, v in (a.get("best") or {}).items():
            if v is not None and k not in metric_ids:
                issues.append(f"arm {a['id']} 有未注册指标 {k}")
    # 2) 内部臂 -> 基线
    base_ok = {}
    for b in payload["benchmarks"]:
        best = (b.get("baseline") or {}).get("best") or {}
        base_ok[b["id"]] = best.get("hpwl") is not None or best.get("rwl") is not None
    for a in arms:
        if a["source"] != "paper" and not base_ok.get(a["bench"]):
            issues.append(f"内部臂 {a['id']} 所在电路没有基线（Δ% 不可算）")
    # 3) 文献臂 -> 论文 / 文献基线
    missing_paper_base = {}
    for a in arms:
        if a["source"] != "paper":
            continue
        if a.get("paper") not in paper_by_id:
            issues.append(f"文献臂 {a['id']} 指向未知论文 {a.get('paper')}")
        pb = (a.get("paper_base") or {}).get("best") or {}
        if a["key"] != a.get("paper_base_method") and not any(v is not None for v in pb.values()):
            missing_paper_base.setdefault(a["bench"], []).append(a["key"])
    # 4) 对比连接
    with_ctrl = [e for e in payload["experiments"]
                 if (e.get("controls") or {}) and e["source"] != "paper"]
    fam = {}
    for a in arms:
        if a["source"] != "paper":
            fam[(a["exp"], a["bench"])] = fam.get((a["exp"], a["bench"]), 0) + 1
    ledger_linked = sum(1 for e in payload["experiments"] if e.get("ledger"))
    # 5) 论文链接与覆盖
    link_cov = {"arxiv": 0, "doi": 0, "code": 0, "none": 0}
    for p in paper_by_id.values():
        l = p.get("links") or {}
        if l.get("arxiv"):
            link_cov["arxiv"] += 1
        if l.get("doi"):
            link_cov["doi"] += 1
        if l.get("code"):
            link_cov["code"] += 1
        if not any(l.get(k) for k in ("arxiv", "doi", "code", "openreview", "url", "pdf")):
            link_cov["none"] += 1
    coverage = {}
    for r in papers.get("results", []):
        key = (r["paper"], r["benchmark"])
        coverage.setdefault(key, set()).add(r["metric"])

    cross = payload.get("cross_paper") or []
    weak = [c for c in cross if c["spread_pct"] > 5]
    acked = [c for c in weak if c.get("ack")]
    buckets = {"strong": 0, "ok": 0, "weak": 0}
    for c in cross:
        buckets[c.get("agreement", "ok")] = buckets.get(c.get("agreement", "ok"), 0) + 1

    if args.json:
        out = {
            "stats": payload["stats"],
            "cross_paper": {"cells": len(cross), **buckets,
                            "weak_acked": len(acked)},
            "registry": {"metrics": metric_ids, "internal": internal_ids,
                         "paper": paper_ids, "benchmarks": list(benches)},
            "issues": issues,
            "baselines": base_ok,
            "paper_missing_baseline": missing_paper_base,
            "controls": len(with_ctrl),
            "ablation_families": len(fam),
            "papers_with_ledger": ledger_linked,
            "links": link_cov,
            "coverage": {"|".join(k): sorted(v) for k, v in coverage.items()},
        }
        print(json.dumps({"ok": not issues, "command": "audit", "data": out},
                         ensure_ascii=False, indent=2))
        return 0 if not issues else 1

    st = payload["stats"]
    print("== 数据规模")
    print(f"  论文 {len(paper_by_id)} 篇 / 方法 {len(papers.get('methods', []))} 个 / "
          f"设计 {len(benches)} 个 / 指标 {len(metrics)} 个"
          f"（内部 {len(internal_ids)}，文献 {len(paper_ids)}）")
    print(f"  论文结果 {len(papers.get('results', []))} 条 / avg rank {len(papers.get('ranks', []))} 条")
    print(f"  臂 {st['arms']} 条（归档 {st['records_arms']} · 账本 {st['ledger_arms']} · "
          f"文献 {sum(1 for a in arms if a['source'] == 'paper')}）· "
          f"批次 {st['experiments']} · {st['seeds']} (run,seed)")
    print("== 连接完整性")
    print(f"  arm→benchmark/metric：{'OK' if not [i for i in issues if '电路' in i or '指标' in i] else '有问题'}")
    ok_b = sum(1 for v in base_ok.values() if v)
    print(f"  电路基线：{ok_b}/{len(base_ok)} 可解析")
    if missing_paper_base:
        print("  文献基线缺口：")
        for b, ks in missing_paper_base.items():
            print(f"    {b}: {', '.join(sorted(set(ks))[:4])}{' …' if len(set(ks)) > 4 else ''}")
    print(f"  论文外链：arXiv {link_cov['arxiv']} · DOI {link_cov['doi']} · 代码 {link_cov['code']}"
          f" · 待补 {link_cov['none']}")
    print("== 对比连接")
    print(f"  带对照臂的实验 {len(with_ctrl)} 个 · 消融家族 {len(fam)} 个 · "
          f"挂到批次上的账本条目 {ledger_linked}")
    print("== 跨论文核对")
    print(f"  {len(cross)} 个格子有多篇来源：一致(≤1%) {buckets.get('strong', 0)} · "
          f"基本一致(≤5%) {buckets.get('ok', 0)} · 差异>5% {buckets.get('weak', 0)}"
          f"（已确认 {len(acked)}）")
    for c in sorted(weak, key=lambda x: -x["spread_pct"])[:3]:
        names = ", ".join(f"{v['paper']}={v['value']:.4g}" for v in c["values"])
        print(f"    {c['method']} | {c['bench']} | {c['metric']} ±{c['spread_pct']:.1f}%  [{names}]"
              + ("  已确认" if c.get("ack") else "  ⚠ 未确认"))
    if weak and len(acked) < len(weak):
        print("    → 未确认的跑 `placerank conflicts` 看来源文件与数值")
    print("== 论文覆盖（设计×指标）")
    for pid in sorted(paper_by_id):
        ds = [b for (p, b) in coverage if p == pid]
        ms = sorted({m for (p, _b), s in coverage.items() if p == pid for m in s})
        print(f"  {pid:<18} {len(ds):>2} 设计 · {len(ms)} 指标：{', '.join(ms)}")
    if issues:
        print(f"== 问题 {len(issues)} 条")
        for i in issues[:12]:
            print("  - " + i)
        if len(issues) > 12:
            print(f"  … 还有 {len(issues) - 12} 条")
        return 1
    print("== 结果：连接完整，没有断裂引用")
    return 0


# --------------------------------------------------------------------------- #
# 跨论文冲突：同一 (method, design, metric) 在多篇论文里差多少
# --------------------------------------------------------------------------- #
def cmd_conflicts(args) -> int:
    payload = _payload()
    cross = payload.get("cross_paper") or []
    srcs = {p["id"]: p.get("source_files") or []
            for p in (payload.get("papers") or {}).get("papers", [])}
    rows = [c for c in cross if c["spread_pct"] > args.tol]
    rows.sort(key=lambda c: -c["spread_pct"])
    unacked = [c for c in rows if not c.get("ack")]
    detail = [{
        "method": c["method"], "benchmark": c["bench"], "metric": c["metric"],
        "spread_pct": round(c["spread_pct"], 2), "n": c["n"],
        "mean": c["mean"], "min": c["min"], "max": c["max"], "ack": c.get("ack"),
        "values": [{**v, "source": srcs.get(v["paper"], [])} for v in c["values"]],
    } for c in rows]

    if args.json:
        print(json.dumps({"ok": not unacked, "command": "conflicts", "tol": args.tol,
                          "count": len(rows), "unacked": len(unacked),
                          "conflicts": detail}, ensure_ascii=False, indent=2))
        return 0 if not unacked else 1

    print(f"# 跨论文冲突（极差 > {args.tol:g}%）：{len(rows)} 个，未确认 {len(unacked)} 个")
    if not rows:
        print("✓ 没有超阈值的跨论文差异")
        return 0
    for c in detail:
        print()
        print(f"{c['method']} | {c['benchmark']} | {c['metric']}"
              f"  ±{c['spread_pct']:.1f}%（n={c['n']}，均值 {c['mean']:.6g}）")
        for v in c["values"]:
            where = ", ".join(v["source"]) or "（未知来源文件）"
            print(f"    {v['paper']:<16} {v['value']:.6g}   {where}")
        if c["ack"]:
            print(f"    状态：已确认 — {c['ack']}")
        else:
            print("    状态：未确认 — 口径不同就在该论文 source 里加 conflict_ack"
                  f"[\"{c['method']}|{c['benchmark']}|{c['metric']}\"]，否则修正数值")
    return 0 if not unacked else 1


# --------------------------------------------------------------------------- #
# registry（指标 / 基准电路）——加维度、加电路只改 data/registry.json
# --------------------------------------------------------------------------- #
REGISTRY = DATA / "registry.json"


def _reg_load():
    if not REGISTRY.exists():
        print(f"✗ 找不到 {REGISTRY}", file=sys.stderr)
        raise SystemExit(2)
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def _reg_save(reg):
    REGISTRY.write_text(
        json.dumps(reg, ensure_ascii=False, indent=2) + chr(10),
        encoding="utf-8")


def cmd_metric(args) -> int:
    reg = _reg_load()
    metrics = reg.setdefault("metrics", [])
    if args.list or not (args.add or args.remove):
        print(f"{'id':<14}{'label':<14}{'unit':<8}{'dir':<5}{'kinds':<18}source")
        for m in metrics:
            print(f"{m['id']:<14}{m.get('label',''):<14}{m.get('unit',''):<8}"
                  f"{m.get('direction','min'):<5}{','.join(m.get('kinds') or ['internal']):<18}"
                  f"{m.get('source','')}")
        return 0
    if args.remove:
        before = len(metrics)
        reg["metrics"] = [m for m in metrics if m["id"] != args.remove]
        if len(reg["metrics"]) == before:
            print(f"✗ 没有指标 {args.remove}", file=sys.stderr)
            return 1
        _reg_save(reg)
        cmd_build(SimpleNamespace(print=False))
        print(f"✓ 已删除指标 {args.remove}")
        return 0
    mid = args.add
    if not args.label:
        print("✗ --add 需要 --label", file=sys.stderr)
        return 2
    spec = {
        "id": mid, "label": args.label, "short": args.short or args.label,
        "unit": args.unit or "", "direction": args.direction,
        "source": args.source or "", "desc": args.desc or "",
        "kinds": args.kinds, "primary": bool(args.primary),
    }
    if args.paper_id:
        spec["paper_id"] = args.paper_id
    if args.column:
        spec["columns"] = {"wide": args.column,
                           "wide_final": args.column_final or ""}
    old = next((m for m in metrics if m["id"] == mid), None)
    if old:
        old.update(spec)
    else:
        metrics.append(spec)
    _reg_save(reg)
    cmd_build(SimpleNamespace(print=False))
    print(f"✓ 已{'更新' if old else '新增'}指标 {mid}")
    return 0


def cmd_bench(args) -> int:
    reg = _reg_load()
    benches = reg.setdefault("benchmarks", [])
    if args.list or not (args.add or args.remove):
        print(f"{'id':<18}{'order':<7}{'family':<14}label")
        for b in sorted(benches, key=lambda x: x.get("order", 999)):
            print(f"{b['id']:<18}{b.get('order', ''):<7}{b.get('family',''):<14}{b.get('label','')}")
        return 0
    if args.remove:
        before = len(benches)
        reg["benchmarks"] = [b for b in benches if b["id"] != args.remove]
        if len(reg["benchmarks"]) == before:
            print(f"✗ 没有基准电路 {args.remove}", file=sys.stderr)
            return 1
        _reg_save(reg)
        cmd_build(SimpleNamespace(print=False))
        print(f"✓ 已删除基准电路 {args.remove}")
        return 0
    bid = args.add
    spec = {"id": bid, "label": args.label or bid, "family": args.family or "",
            "order": args.order if args.order is not None else 100}
    if args.noise_sd is not None:
        spec["noise_sd"] = args.noise_sd
    old = next((b for b in benches if b["id"] == bid), None)
    if old:
        old.update(spec)
    else:
        benches.append(spec)
    _reg_save(reg)
    cmd_build(SimpleNamespace(print=False))
    print(f"✓ 已{'更新' if old else '新增'}基准电路 {bid}")
    return 0


# --------------------------------------------------------------------------- #
# 查询（只读）：给 AI / 脚本用的稳定接口
# --------------------------------------------------------------------------- #
MAX_DIR = {"hpwl", "rwl", "drc", "power", "cellarea"}
HUMAN_M = {"hpwl", "rwl"}


def _payload():
    return _load("build_data").build()


def _arm_val(arm, metric, basis):
    bucket = arm.get("best" if basis == "best" else "final") or {}
    return bucket.get(metric)


def _arm_base(payload, arm, metric, basis):
    if arm.get("source") == "paper":
        return ((arm.get("paper_base") or {}).get(basis) or {}).get(metric)
    bench = next((b for b in payload["benchmarks"] if b["id"] == arm["bench"]), None)
    base = (bench or {}).get("baseline") or {}
    return ((base.get("best") if basis == "best" else base.get("final")) or {}).get(metric)


def _delta(v, base, metric):
    """统一成“负 = 更好”：min 指标直接算相对差，max 指标（TNS/WNS）用绝对值。"""
    if v is None or base is None or base == 0:
        return None
    if metric in MAX_DIR:
        return (v - base) / abs(base) * 100.0
    return (v - abs(base)) / abs(base) * 100.0


def _fmt_val(metric, v):
    if v is None:
        return "—"
    if metric in HUMAN_M:
        return f"{v/1e6:.2f}M"
    if abs(v) >= 1000:
        return f"{v:.1f}"
    return f"{v:.3f}".rstrip("0").rstrip(".")


def cmd_query(args) -> int:
    payload = _payload()
    metric = (args.metric or "hpwl").strip().lower()
    reg_ids = [m["id"] for m in (payload.get("registry") or {}).get("metrics", [])]
    if metric not in reg_ids:
        print(f"✗ 未注册的指标 {metric!r}；可用：{', '.join(reg_ids) or '（registry 为空）'}",
              file=sys.stderr)
        print("  加指标：placerank metric --add <id> --label ... --unit ...", file=sys.stderr)
        return 2
    rows = []
    for arm in payload["arms"]:
        if args.source != "all" and arm["source"] != args.source:
            continue
        if args.bench != "all" and arm["bench"] != args.bench:
            continue
        v = _arm_val(arm, metric, args.basis)
        if v is None:
            continue
        base = _arm_base(payload, arm, metric, args.basis)
        rows.append({"arm": arm, "value": v, "base": base, "delta": _delta(v, base, metric)})
    rows.sort(key=lambda r: (r["delta"] is None, r["delta"] if r["delta"] is not None else 0))
    rows = rows[: args.top] if args.top else rows

    if args.json:
        out = [{"arm": r["arm"]["id"], "label": r["arm"]["label"],
                "bench": r["arm"]["bench"], "source": r["arm"]["source"],
                "exp": r["arm"]["exp"], "metric": metric, "basis": args.basis,
                "value": r["value"], "base": r["base"],
                "delta_pct": None if r["delta"] is None else round(r["delta"], 3),
                "n": r["arm"].get("n"), "evals": r["arm"].get("evals")}
               for r in rows]
        print(json.dumps({"ok": True, "command": "query", "metric": metric,
                          "basis": args.basis, "bench": args.bench,
                          "source": args.source, "rows": out},
                         ensure_ascii=False, indent=2))
        return 0

    print(f"# {metric} · {args.basis} · bench={args.bench} · source={args.source}"
          f" · {len(rows)} 条")
    print(f"{'#':>3}  {'臂':<34} {'电路':<14} {'值':>10} {'Δ%':>9}  {'来源':<8} 实验")
    for i, r in enumerate(rows, 1):
        a = r["arm"]
        d = "—" if r["delta"] is None else f"{r['delta']:+.2f}%"
        label = (a["label"] or a["key"])[:32]
        print(f"{i:>3}  {label:<34} {a['bench']:<14} {_fmt_val(metric, r['value']):>10}"
              f" {d:>9}  {a['source']:<8} {a['exp']}")
    return 0


def cmd_show(args) -> int:
    payload = _payload()
    arms = payload["arms"]
    hit = next((a for a in arms if a["id"] == args.id), None)
    if hit:
        payload_out = hit
    else:
        payload_out = next((e for e in payload["experiments"] if e["id"] == args.id), None)
        if payload_out:
            ids = set(payload_out.get("arm_ids") or [])
            payload_out = {"experiment": {k: payload_out.get(k) for k in
                                          ("id", "title", "source", "dir", "tags", "note", "question")},
                           "arms": [a for a in arms if a["id"] in ids]}
    if not payload_out:
        print(f"✗ 没有这个 arm/experiment：{args.id}", file=sys.stderr)
        return 1
    print(json.dumps(payload_out, ensure_ascii=False, indent=2))
    return 0


# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="placerank",
        description="PlaceRank：EXPlace 实验结果浏览器 / 数据入口（单命令）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例
  placerank serve --port 8770 --open
  placerank import D:\\runs\\20261210_xxx --id 20261210_xxx
  placerank baseline --bench superblue18 --exp 20261124_B0u_sb18 --key uniform
  placerank papers list
""")
    ap.add_argument("-V", "--version", action="version", version=f"placerank {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("build", help="重建 web/data/site-data.json")
    p.add_argument("--print", action="store_true", help="只打印摘要，不写文件")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("serve", help="起本地站点")
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--no-build", action="store_true")
    p.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("check", help="数据/基线/注释体检")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("import", help="导入一批 per_seed 归档到 data/batches/")
    p.add_argument("path")
    p.add_argument("--id")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("arm", help="手工补臂（spec.json）")
    p.add_argument("spec")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_arm)

    p = sub.add_parser("baseline", help="设置/列出/重置基线")
    p.add_argument("--bench")
    p.add_argument("--exp")
    p.add_argument("--key")
    p.add_argument("--label")
    p.add_argument("--reset", action="store_true")
    p.add_argument("--list", action="store_true")
    p.set_defaults(func=cmd_baseline)

    p = sub.add_parser("note", help="写实验/臂注释")
    p.add_argument("--exp")
    p.add_argument("--arm")
    p.add_argument("--title")
    p.add_argument("--question")
    p.add_argument("--note")
    p.add_argument("--purpose_md")
    p.add_argument("--conclusion_md")
    p.add_argument("--tags", nargs="*")
    p.add_argument("--label")
    p.add_argument("--mode")
    p.set_defaults(func=cmd_note)

    p = sub.add_parser("papers", help="公开论文结果库")
    p.add_argument("action", nargs="?", default="list",
                   choices=["list", "check", "collect"])
    p.add_argument("--allow-conflicts", action="store_true",
                   help="跨论文数值冲突时也写入（只记录）")
    p.add_argument("--tol", type=float, default=5.0, help="冲突阈值（极差百分比）")
    p.set_defaults(func=cmd_papers)

    p = sub.add_parser("conflicts", help="跨论文数值冲突（同方法/设计/指标）")
    p.add_argument("--tol", type=float, default=5.0)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_conflicts)

    p = sub.add_parser("audit", help="数据连接体检（arm↔电路/指标/基线/论文）")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("site", help="导出静态站点（GitHub Pages，只含论文数据）")
    p.add_argument("--out", default="dist")
    p.add_argument("--clean", action="store_true", help="先删掉输出目录")
    p.set_defaults(func=cmd_site)

    p = sub.add_parser("metric", help="指标注册表：--list / --add / --remove")
    p.add_argument("--list", action="store_true")
    p.add_argument("--add")
    p.add_argument("--remove")
    p.add_argument("--label")
    p.add_argument("--short")
    p.add_argument("--unit")
    p.add_argument("--direction", default="min", choices=["min", "max"])
    p.add_argument("--source")
    p.add_argument("--desc")
    p.add_argument("--kinds", nargs="*", default=["paper"],
                   choices=["internal", "paper"])
    p.add_argument("--paper-id", dest="paper_id",
                   help="论文库里的指标名（如 rWL / DRC）")
    p.add_argument("--column", help="内部 per-seed CSV 的 best 列名")
    p.add_argument("--column-final", dest="column_final")
    p.add_argument("--primary", action="store_true", help="放在左栏大按钮里")
    p.set_defaults(func=cmd_metric)

    p = sub.add_parser("bench", help="基准电路注册表：--list / --add / --remove")
    p.add_argument("--list", action="store_true")
    p.add_argument("--add")
    p.add_argument("--remove")
    p.add_argument("--label")
    p.add_argument("--family")
    p.add_argument("--order", type=int)
    p.add_argument("--noise-sd", dest="noise_sd", type=float)
    p.set_defaults(func=cmd_bench)

    p = sub.add_parser("query", help="按指标查排行榜（只读，给 AI/脚本用）")
    p.add_argument("--metric", default="hpwl",
                   help="hpwl/tns/wns/rwl/roverflowh/roverflowv/nvp/drc/power/cellarea")
    p.add_argument("--bench", default="all")
    p.add_argument("--source", default="all", choices=["all", "records", "ledger", "manual", "paper"])
    p.add_argument("--basis", default="best", choices=["best", "final"])
    p.add_argument("--top", type=int, default=15)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_query)

    p = sub.add_parser("show", help="看一条臂/一个批次的完整记录（JSON）")
    p.add_argument("id")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("state", help="当前基线/注释/路径")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_state)

    return ap


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
