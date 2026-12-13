#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PlaceRank 数据入口 CLI —— 加数据、改基线、写注释、校验收口。

    python .local/PlaceRank/add_data.py import <归档目录> [--id 名字]
    python .local/PlaceRank/add_data.py arm <spec.json>
    python .local/PlaceRank/add_data.py baseline --bench superblue18 --exp E --key K
    python .local/PlaceRank/add_data.py baseline --list
    python .local/PlaceRank/add_data.py baseline --bench superblue18 --reset
    python .local/PlaceRank/add_data.py note --exp 20261210_x --note "⚠ 1 seed"
    python .local/PlaceRank/add_data.py check

数据分层（全部在 .local/PlaceRank/data/ 下）：
    records        experiment_records/*/per_seed_metrics.csv   （父仓库冷归档，只读）
    data/batches/  <id>/per_seed_metrics.csv                    （离线副本，同名时优先）
    data/additions/<id>.json                                     （手工补的臂/实验）
    meta_overlay.json                                            （旧的人工注释，只读回落）
    data/notes.json                                              （网页/CLI 可写的注释）
    data/baselines.json                                          （网页/CLI 可写的基线）
    web/data/site-data.json                                      （生成物，不要手改）

任何写操作只碰 data/*.json；归档与 LEDGER 永远不会被修改。
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# Windows 控制台默认 GBK，✓/✗ 会直接抛 UnicodeEncodeError
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - 非 tty / 旧版本
        pass

import build_data as B  # noqa: E402  (同目录模块)

NOTES = B.NOTES_PATH
BASELINES = B.BASELINES_PATH


# --------------------------------------------------------------------------- #
def die(msg: str, code: int = 2):
    print(f"✗ {msg}", file=sys.stderr)
    raise SystemExit(code)


def ok(msg: str):
    print(f"✓ {msg}")


def rebuild(quiet: bool = False):
    payload = B.build()
    out = B.write_payload(payload)
    if not quiet:
        st = payload["stats"]
        ok(f"重建 {out.name}: {st['arms']} 臂 / {st['experiments']} 批次 "
           f"(归档 {st['records_arms']} · 账本 {st['ledger_arms']} · 手工 {st['manual_arms']})")
    return payload


def load(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        die(f"{path} 不是合法 JSON：{exc}")


def save(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def finite(v) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(v)


# --------------------------------------------------------------------------- #
# import: 把一批归档复制进 data/batches/
# --------------------------------------------------------------------------- #
def cmd_import(args):
    src = Path(args.path).expanduser()
    if not src.is_dir():
        die(f"目录不存在：{src}")
    csv = src / "per_seed_metrics.csv"
    if not csv.exists():
        die(f"{src} 里没有 per_seed_metrics.csv（先把归档补齐）")
    exp_id = args.id or src.name
    dest = B.DATA_BATCHES / exp_id
    if dest.exists() and not args.force:
        die(f"{dest} 已存在；要覆盖加 --force")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(csv, dest / "per_seed_metrics.csv")
    readme = src / "README.md"
    if readme.exists():
        shutil.copy2(readme, dest / "README.md")
    ok(f"已复制到 {dest.relative_to(HERE)}")
    payload = rebuild()
    arms = [a for a in payload["arms"] if a["exp"] == exp_id]
    if not arms:
        die("导入后没有解析出任何臂：检查 CSV 列名（wide/long 两套 schema）", 3)
    for a in arms:
        print(f"   {a['bench']:<12} {a['key']:<24} n={a['n']} "
              f"best={a['best']['hpwl']/1e6:.2f}M")
    print("\n下一步（可选）："
          "\n  python add_data.py note --exp {} --question \"这一批回答什么\"".format(exp_id))


# --------------------------------------------------------------------------- #
# arm: 校验并写入 data/additions/<id>.json
# --------------------------------------------------------------------------- #
def validate_addition(spec: dict) -> list[str]:
    errs = []
    if not isinstance(spec, dict):
        return ["文件内容必须是 JSON 对象"]
    if not spec.get("id"):
        errs.append("缺 id")
    arms = spec.get("arms")
    if not isinstance(arms, list) or not arms:
        return errs + ["缺 arms 数组"]
    for i, a in enumerate(arms):
        p = f"arms[{i}]"
        if not isinstance(a, dict):
            errs.append(f"{p} 不是对象")
            continue
        if not a.get("bench"):
            errs.append(f"{p} 缺 bench")
        if not a.get("key"):
            errs.append(f"{p} 缺 key")
        src = [k for k in ("rows", "seeds", "best") if a.get(k) is not None]
        if not src:
            errs.append(f"{p} 需要 rows / seeds / best 三者之一")
            continue
        if "rows" in src:
            for j, r in enumerate(a["rows"] or []):
                if not finite(r.get("hpwl")):
                    errs.append(f"{p}.rows[{j}] 缺数值 hpwl")
        elif "seeds" in src:
            vals = a["seeds"] or []
            if not vals:
                errs.append(f"{p}.seeds 为空")
            for j, v in enumerate(vals):
                if not finite(v) or v <= 0:
                    errs.append(f"{p}.seeds[{j}] 不是正数：{v!r}")
        elif not (finite(a.get("best")) and a["best"] > 0):
            errs.append(f"{p}.best 不是正数")
    return errs


def cmd_arm(args):
    path = Path(args.spec).expanduser()
    if not path.exists():
        die(f"文件不存在：{path}")
    spec = load(path, None)
    errs = validate_addition(spec)
    if errs:
        die("spec 校验失败：\n  - " + "\n  - ".join(errs))
    dest = B.ADDITIONS / f"{spec['id']}.json"
    if dest.exists() and not args.force:
        die(f"{dest.name} 已存在；确认覆盖请加 --force")
    save(dest, spec)
    ok(f"已写入 {dest.relative_to(HERE)}")
    payload = rebuild()
    added = [a for a in payload["arms"] if a["exp"] == spec["id"]]
    for a in added:
        print(f"   {a['bench']:<12} {a['key']:<24} n={a['n']} "
              f"best={a['best']['hpwl']/1e6:.2f}M")
    if not added:
        die("写入成功但构建后没有出现该臂，检查 bench/key 是否与 spec 一致", 3)


# --------------------------------------------------------------------------- #
# baseline
# --------------------------------------------------------------------------- #
def cmd_baseline(args):
    payload = rebuild(quiet=True)
    store = load(BASELINES, {})

    if args.list:
        for b in payload["benchmarks"]:
            base = b["baseline"]
            v = (base.get("best") or {}).get("hpwl")
            print(f"{b['id']:<14} {'*' if base.get('user_set') else ' '} "
                  f"{(f'{v/1e6:.2f}M' if v else '—'):>10}  {base.get('label') or '未登记'}")
            if base.get("user_set"):
                print(f"{'':<15}默认: {(base.get('default') or {}).get('exp')}"
                      f"|{(base.get('default') or {}).get('key')}")
        return

    bench = args.bench
    if not bench:
        die("需要 --bench（或用 --list 看现有基线）")
    if args.reset:
        if store.pop(bench, None) is None:
            ok(f"{bench} 本来就是默认基线")
        else:
            save(BASELINES, store)
            rebuild(quiet=True)
            ok(f"{bench} 已恢复 meta_overlay.json 默认基线")
        return
    if not (args.exp and args.key):
        die("需要 --exp 和 --key（形如 20261119_rank_penalty_e200 fixed_global）")
    if args.exp.startswith("paper:"):
        die("文献臂不能当内部基线（它只有论文指标，没有 HPWL）", 2)
    match = [a for a in payload["arms"]
             if a["bench"] == bench and a["exp"] == args.exp and a["key"] == args.key]
    if not match:
        near = [f"   {a['exp']}|{a['key']}  {a['label']}"
                for a in payload["arms"] if a["bench"] == bench][:12]
        die(f"在 {bench} 找不到 {args.exp}|{args.key}。候选（前 12）：\n" + "\n".join(near), 3)
    store[bench] = {"exp": args.exp, "key": args.key}
    if args.label:
        store[bench]["label"] = args.label
    save(BASELINES, store)
    rebuild(quiet=True)
    ok(f"{bench} 基线 → {match[0]['label']} "
       f"({match[0]['best']['hpwl']/1e6:.2f}M best)")


# --------------------------------------------------------------------------- #
# note
# --------------------------------------------------------------------------- #
def cmd_note(args):
    store = load(NOTES, {})
    if args.exp:
        bucket = store.setdefault("experiments", {})
        ident = args.exp
        allowed = ("title", "question", "note", "purpose_md", "conclusion_md", "tags")
    elif args.arm:
        bucket = store.setdefault("arms", {})
        ident = args.arm
        allowed = ("label", "note", "mode")
    else:
        die("需要 --exp 或 --arm")

    # 先校验目标存在，避免把拼错的 id 写进 notes.json
    payload = rebuild(quiet=True)
    if args.exp and not any(a["exp"] == args.exp for a in payload["arms"]):
        die(f"没有批次 {args.exp}（用 build_data.py --print 看现有批次）", 3)
    if args.arm and args.arm not in {a["id"] for a in payload["arms"]}:
        die(f"没有臂 {args.arm}（id 形如 <exp>|<bench>|<key>）", 3)

    rec = dict(bucket.get(ident) or {})
    changed = []
    for field in allowed:
        val = getattr(args, field, None)
        if val is None:
            continue
        if isinstance(val, str) and val.strip() == "-":
            rec.pop(field, None)
            changed.append(f"{field}=清除")
        elif isinstance(val, str):
            rec[field] = val.strip()
            changed.append(field)
        else:
            rec[field] = val
            changed.append(field)
    if not changed:
        die(f"没有可写字段；可用：{', '.join(allowed)}")
    if rec:
        bucket[ident] = rec
    else:
        bucket.pop(ident, None)
    save(NOTES, store)
    rebuild(quiet=True)
    ok(f"notes.json 已更新 {ident}: {', '.join(changed)}")


# --------------------------------------------------------------------------- #
# check
# --------------------------------------------------------------------------- #
def cmd_check(args):
    problems = []
    store = load(BASELINES, {})
    if not isinstance(store, dict):
        problems.append("data/baselines.json 必须是对象")
    payload = rebuild(quiet=True)
    arms = {(a["exp"], a["key"], a["bench"]): a for a in payload["arms"]}
    for bench, spec in (store or {}).items():
        if not isinstance(spec, dict) or not spec.get("exp") or not spec.get("key"):
            problems.append(f"baselines.json[{bench}] 需要 exp 与 key")
            continue
        if (spec["exp"], spec["key"], bench) not in arms:
            problems.append(f"baselines.json[{bench}] 指向不存在的臂 "
                            f"{spec['exp']}|{spec['key']}")
    notes = load(NOTES, {})
    for exp, rec in (notes.get("experiments") or {}).items():
        if not any(a["exp"] == exp for a in payload["arms"]):
            problems.append(f"notes.experiments[{exp}] 没有对应批次（拼错了？）")
        if not isinstance(rec, dict):
            problems.append(f"notes.experiments[{exp}] 必须是对象")
    for aid, rec in (notes.get("arms") or {}).items():
        if aid not in {a["id"] for a in payload["arms"]}:
            problems.append(f"notes.arms[{aid}] 没有对应臂（拼错了？）")
        if not isinstance(rec, dict):
            problems.append(f"notes.arms[{aid}] 必须是对象")
    if problems:
        print("✗ 发现问题：")
        for p in problems:
            print("  - " + p)
        raise SystemExit(1)
    st = payload["stats"]
    ok(f"数据自洽：{st['arms']} 臂 / {st['experiments']} 批次 / "
       f"{len(store or {})} 个自定义基线 / "
       f"{len((notes.get('experiments') or {}))} 个批次注释")


# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("import", help="把归档目录复制进 data/batches/<id>/")
    p.add_argument("path")
    p.add_argument("--id")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("arm", help="校验并写入 data/additions/<id>.json")
    p.add_argument("spec")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_arm)

    p = sub.add_parser("baseline", help="设置/列出/重置每个电路的基线")
    p.add_argument("--bench")
    p.add_argument("--exp")
    p.add_argument("--key")
    p.add_argument("--label")
    p.add_argument("--reset", action="store_true")
    p.add_argument("--list", action="store_true")
    p.set_defaults(func=cmd_baseline)

    p = sub.add_parser("note", help="写实验/臂注释（data/notes.json）")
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

    p = sub.add_parser("check", help="校验 data/*.json 与构建结果")
    p.set_defaults(func=cmd_check)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
