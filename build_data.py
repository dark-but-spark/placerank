#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PlaceRank data builder.

Scans ``experiment_records/`` + ``research/LEDGER.md`` + ``meta_overlay.json``
and writes a single JSON bundle consumed by the PlaceRank frontend.

    python .local/PlaceRank/build_data.py            # write data/
    python .local/PlaceRank/build_data.py --print    # summary only

Design notes
------------
* Two archive schemas exist:
    wide  (aggregate_metrics.csv era): per_seed_metrics.csv has
          best_gp_hpwl / best_tns / best_wns / best_gp_hpwl_tns ...
    long  (arm_summary era): per_seed_metrics.csv has
          run,config,benchmark,seed,best_gp_hpwl,final_gp_hpwl,wall_seconds
  Both are normalised into the same per-seed record here.
* HPWL is "lower is better"; TNS/WNS are "closer to zero is better"
  (they are stored as negative violations).  Deltas/folds are computed in the
  frontend from the raw numbers + benchmark baseline so there is exactly one
  formula in the codebase.
* Numbers are never transcribed from README prose: every archived arm comes
  from per_seed_metrics.csv.  Numbers that only exist in research/LEDGER.md
  (runs whose raw CSV never came back from the GPU box) are declared
  explicitly in meta_overlay.json -> ledger_arms and tagged source="ledger".
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                      # .local/PlaceRank -> EXPlace
RECORDS = ROOT / "experiment_records"
LEDGER = ROOT / "research" / "LEDGER.md"
OVERLAY = HERE / "meta_overlay.json"
OUT_DIR = HERE / "web" / "data"

# ---- 本地数据层（唯一可写状态；全部在 .local 下，不进父仓库） ---------------
#   data/batches/<id>/per_seed_metrics.csv   离线档案（与 experiment_records 同 schema）
#   data/additions/<id>.json                 手工补的实验/臂（无 CSV 的数字，逐 seed 写清）
#   data/baselines.json                      每个电路当前基线（网页可写）
#   data/notes.json                          实验/臂注释（网页可写，覆盖 meta_overlay）
DATA = HERE / "data"
DATA_BATCHES = DATA / "batches"
ADDITIONS = DATA / "additions"
BASELINES_PATH = DATA / "baselines.json"
NOTES_PATH = DATA / "notes.json"
CACHE = DATA / "cache"
REGISTRY_PATH = DATA / "registry.json"
# 公开论文结果库（只读）：PLACERANK_PAPERS > data/public/ > 父仓库 data/paper_results/
def _public_papers_path() -> Path:
    env = os.environ.get("PLACERANK_PAPERS")
    if env:
        return Path(env).expanduser()
    local = HERE / "data" / "public" / "paper_results.json"
    if local.exists():
        return local
    return ROOT / "data" / "paper_results" / "paper_results.json"


PUBLIC_PAPERS = _public_papers_path()

DATA_SCHEMA_NOTE = ("records -> data/batches -> data/additions -> "
                    "meta_overlay.json -> data/notes.json + data/baselines.json")

BENCH_ORDER = ["superblue18", "superblue1", "superblue3", "superblue4",
               "superblue5", "superblue7", "superblue10", "superblue16"]
BENCH_LABEL = {b: b for b in BENCH_ORDER}

NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def fnum(value):
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in ("nan", "none", "null"):
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return v


def mean(values):
    xs = [v for v in values if v is not None]
    return sum(xs) / len(xs) if xs else None


def pstdev(values):
    xs = [v for v in values if v is not None]
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")


def read_json(path: Path, default):
    """容错读 JSON：文件缺失/损坏时退化成 default，不打断构建。"""
    if not path.exists():
        return default
    try:
        return json.loads(read_text(path))
    except Exception as exc:  # noqa: BLE001 - 数据是手写的，坏了要能看见但不致命
        print(f"[warn] {path.name}: {exc}", file=sys.stderr)
        return default


DEFAULT_REGISTRY = {
    "metrics": [
        {"id": "hpwl", "label": "HPWL", "short": "HPWL", "unit": "fp",
         "direction": "min", "source": "DREAMPlace", "kinds": ["internal"],
         "columns": {"wide": "best_gp_hpwl", "wide_final": "final_gp_hpwl"}},
        {"id": "tns", "label": "TNS", "short": "TNS", "unit": "ns",
         "direction": "max", "source": "OpenTimer / OpenROAD STA",
         "kinds": ["internal", "paper"], "paper_id": "TNS",
         "columns": {"wide": "best_tns", "wide_final": "final_tns"}},
        {"id": "wns", "label": "WNS", "short": "WNS", "unit": "ns",
         "direction": "max", "source": "OpenTimer / OpenROAD STA",
         "kinds": ["internal", "paper"], "paper_id": "WNS",
         "columns": {"wide": "best_wns", "wide_final": "final_wns"}},
        {"id": "rwl", "label": "rWL", "short": "rWL", "unit": "m",
         "direction": "min", "source": "OpenROAD global router",
         "kinds": ["paper"], "paper_id": "rWL"},
        {"id": "roverflowh", "label": "rOverflowH", "short": "rOvH", "unit": "%",
         "direction": "min", "source": "OpenROAD global router",
         "kinds": ["paper"], "paper_id": "rOverflowH"},
        {"id": "roverflowv", "label": "rOverflowV", "short": "rOvV", "unit": "%",
         "direction": "min", "source": "OpenROAD global router",
         "kinds": ["paper"], "paper_id": "rOverflowV"},
        {"id": "nvp", "label": "NVP", "short": "NVP", "unit": "1e3",
         "direction": "min", "source": "OpenROAD global router",
         "kinds": ["paper"], "paper_id": "NVP"},
        {"id": "drc", "label": "DRC", "short": "DRC", "unit": "count",
         "direction": "min", "source": "OpenROAD detailed routing",
         "kinds": ["paper"], "paper_id": "DRC"},
        {"id": "power", "label": "Power", "short": "Power", "unit": "W",
         "direction": "min", "source": "OpenROAD",
         "kinds": ["paper"], "paper_id": "Power"},
        {"id": "cellarea", "label": "CellArea", "short": "Area", "unit": "1e4 um2",
         "direction": "min", "source": "OpenROAD",
         "kinds": ["paper"], "paper_id": "CellArea"},
    ],
    "benchmarks": [],
}


def load_registry():
    """指标 / 基准电路注册表：加指标或电路只改 data/registry.json。"""
    reg = read_json(REGISTRY_PATH, None) or DEFAULT_REGISTRY
    metrics = [m for m in reg.get("metrics", []) if m.get("id")]
    if not any(m["id"] == "hpwl" for m in metrics):
        metrics.insert(0, DEFAULT_REGISTRY["metrics"][0])
    for m in metrics:
        m.setdefault("short", m.get("label", m["id"]))
        m.setdefault("direction", "min")
        m.setdefault("unit", "")
        m.setdefault("source", "")
        m.setdefault("kinds", ["internal"] if m["id"] in ("hpwl", "tns", "wns") else ["paper"])
        m.setdefault("color", m["id"])
        m.setdefault("desc", "")
        m.setdefault("primary", "internal" in m["kinds"] and not m.get("paper_id") is None and m["id"] in ("hpwl", "tns", "wns"))
    benches = [b for b in reg.get("benchmarks", []) if b.get("id")]
    if not benches:
        benches = [{"id": b, "label": b, "family": "ICCAD 2015", "order": i}
                   for i, b in enumerate(BENCH_ORDER)]
    for i, b in enumerate(benches):
        b.setdefault("label", b["id"])
        b.setdefault("family", "")
        b.setdefault("order", i)
    return {"metrics": metrics, "benchmarks": benches}


def metric_ids(registry, kind=None):
    out = []
    for m in registry["metrics"]:
        kinds = m.get("kinds") or []
        if kind is None or kind in kinds:
            out.append(m["id"])
    return out


def paper_metric_map(registry):
    """论文库里的指标名（rWL / DRC …）-> PlaceRank 的指标 id。"""
    return {m["paper_id"]: m["id"] for m in registry["metrics"]
            if m.get("paper_id")}


def read_csv(path: Path):
    with path.open(encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        return list(reader), list(reader.fieldnames or [])


def split_row(line: str):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def esc(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def inline_md(s: str) -> str:
    s = esc(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w])\*([^*\n]+)\*(?![\w])", r"<em>\1</em>", s)
    s = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
    s = s.replace("\\*", "*").replace("\\_", "_")
    return s


def md_to_html(md: str) -> str:
    """Tiny markdown subset: headings, lists, tables, code, quotes, bold."""
    if not md or not md.strip():
        return ""
    lines = md.splitlines()
    out, i = [], 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        s = raw.strip()
        if not s:
            i += 1
            continue
        if s.startswith("```"):
            j = i + 1
            buf = []
            while j < n and not lines[j].strip().startswith("```"):
                buf.append(lines[j])
                j += 1
            out.append("<pre><code>" + esc("\n".join(buf)) + "</code></pre>")
            i = j + 1
            continue
        if re.match(r"^[-*_]{3,}$", s):
            out.append("<hr>")
            i += 1
            continue
        # table
        if s.startswith("|") and i + 1 < n and re.match(
                r"^\|?[\s:|-]+\|?$", lines[i + 1].strip()):
            head = split_row(s)
            j = i + 2
            body = []
            while j < n and lines[j].strip().startswith("|"):
                body.append(split_row(lines[j].strip()))
                j += 1
            html = ["<table><thead><tr>"]
            html += [f"<th>{inline_md(c)}</th>" for c in head]
            html.append("</tr></thead><tbody>")
            for row in body:
                html.append("<tr>" + "".join(
                    f"<td>{inline_md(c)}</td>" for c in row) + "</tr>")
            html.append("</tbody></table>")
            out.append('<div class="tbl-wrap">' + "".join(html) + "</div>")
            i = j
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            lvl = len(m.group(1))
            tag = "h4" if lvl <= 2 else "h5"
            out.append(f"<{tag}>{inline_md(m.group(2))}</{tag}>")
            i += 1
            continue
        if s.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append("<blockquote>" + md_to_html("\n".join(buf)) + "</blockquote>")
            continue
        if re.match(r"^([-*+]|\d+[.)])\s+", s):
            ordered = bool(re.match(r"^\d+[.)]\s+", s))
            tag = "ol" if ordered else "ul"
            items = []
            while i < n:
                ln = lines[i]
                st = ln.strip()
                if not st:
                    if i + 1 < n and re.match(r"^\s{2,}([-*+]|\d+[.)])\s+", lines[i + 1]):
                        i += 1
                        continue
                    break
                if re.match(r"^\s{2,}([-*+]|\d+[.)])\s+", ln):
                    items.append(("sub", re.sub(r"^\s{2,}([-*+]|\d+[.)])\s+", "", ln)))
                    i += 1
                    continue
                if re.match(r"^([-*+]|\d+[.)])\s+", st):
                    items.append(("item", re.sub(r"^([-*+]|\d+[.)])\s+", "", st)))
                    i += 1
                    continue
                if items and not re.match(r"^(#{1,6}\s|\||>)", st):
                    items[-1] = (items[-1][0], items[-1][1] + " " + st)
                    i += 1
                    continue
                break
            html = [f"<{tag}>"]
            for kind, text in items:
                cls = ' class="sub"' if kind == "sub" else ""
                html.append(f"<li{cls}>{inline_md(text)}</li>")
            html.append(f"</{tag}>")
            out.append("".join(html))
            continue
        # paragraph
        buf = []
        while i < n:
            st = lines[i].strip()
            if not st or re.match(r"^(#{1,6}\s|\||>|```)", st) or \
               re.match(r"^([-*+]|\d+[.)])\s+", st) or re.match(r"^[-*_]{3,}$", st):
                break
            buf.append(st)
            i += 1
        out.append("<p>" + inline_md(" ".join(buf)) + "</p>")
    return "\n".join(out)


def norm_heading(text: str) -> str:
    t = re.sub(r"[`*_]", "", text).strip()
    t = re.sub(r"^[0-9]+[.、]\s*", "", t)
    return t.lower()


def split_sections(md: str):
    title = None
    sections = {}
    cur = "__preamble__"
    sections[cur] = []
    for line in md.splitlines():
        m = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m:
            lvl, text = len(m.group(1)), m.group(2).strip()
            if lvl == 1 and title is None:
                title = re.sub(r"[`*]", "", text)
                continue
            key = norm_heading(text)
            sections.setdefault(key, [])
            cur = key
            continue
        sections.setdefault(cur, []).append(line)
    return title, {k: "\n".join(v).strip() for k, v in sections.items()}


PURPOSE_HEADINGS = ["目的", "purpose", "motivation", "why this run exists",
                    "背景", "background", "问题"]
CONCLUSION_HEADINGS = ["结论", "conclusions", "关键观察", "headline results",
                       "result", "结果", "decision", "判定"]


def pick_section(sections: dict, names):
    for name in names:
        for key, text in sections.items():
            if key == name and text:
                return text
    for name in names:
        for key, text in sections.items():
            if key.startswith(name) and text:
                return text
    return ""


# --------------------------------------------------------------------------- #
# per-seed archive loading
# --------------------------------------------------------------------------- #
def canonical_row(row: dict, schema: str, metrics=None) -> dict:
    """per-seed CSV 行 -> 统一记录。指标列由 registry 的 columns 决定。"""
    get = row.get
    metrics = metrics or DEFAULT_REGISTRY["metrics"]
    rec = {
        "seed": int(float(get("seed") or 0)),
        "tns_at_best": fnum(get("best_gp_hpwl_tns")),
        "wns_at_best": fnum(get("best_gp_hpwl_wns")),
    }
    if schema == "wide":
        rec.update({
            "evals": fnum(get("physical_evaluations")),
            "invalid": fnum(get("invalid_evaluations")) or 0.0,
            "best_episode": fnum(get("best_gp_hpwl_episode")),
            "wall": None,
            "complete": None,
            "run": run_id_from_path(get("metrics_path")),
        })
    else:
        rec.update({
            "evals": fnum(get("evals")),
            "invalid": fnum(get("invalid_evals")) or 0.0,
            "best_episode": fnum(get("best_episode")),
            "wall": fnum(get("wall_seconds")),
            "complete": fnum(get("complete")),
            "run": (get("run") or "").strip() or None,
        })
    for m in metrics:
        cols = m.get("columns") or {}
        if schema == "wide" and cols.get("wide"):
            rec[m["id"]] = fnum(get(cols["wide"]))
            rec[m["id"] + "_final"] = fnum(get(cols.get("wide_final", "")))
        else:
            # long schema 只有 GP-HPWL 两列；其它指标没有
            rec[m["id"]] = fnum(get("best_gp_hpwl")) if m["id"] == "hpwl" else None
            rec[m["id"] + "_final"] = fnum(get("final_gp_hpwl")) if m["id"] == "hpwl" else None
    rec.setdefault("hpwl", fnum(get("best_gp_hpwl")))
    rec.setdefault("hpwl_final", fnum(get("final_gp_hpwl")))
    return rec


def run_id_from_path(path):
    if not path:
        return None
    m = re.search(r"long_runs/([^/]+)/", path)
    if m:
        return m.group(1)
    return path.split("/")[-4] if path.count("/") >= 4 else path


def arm_key_for(row: dict, schema: str) -> str:
    if schema == "wide":
        arm = (row.get("arm") or "").strip()
        if arm:
            return arm
        return (row.get("variant") or "variant").strip()
    cfg = (row.get("config") or row.get("variant") or "config").strip()
    return cfg.split("/")[-1]


def load_batch(dirpath: Path, metrics=None):
    ps = dirpath / "per_seed_metrics.csv"
    if not ps.exists():
        return None
    rows, header = read_csv(ps)
    if not rows:
        return None
    schema = "wide" if "best_gp_hpwl_episode" in header else "long"

    groups = {}
    for row in rows:
        bench = (row.get("benchmark") or "").strip()
        key = arm_key_for(row, schema)
        rec = canonical_row(row, schema, metrics)
        groups.setdefault((key, bench), []).append(rec)

    arms = []
    for (key, bench), recs in sorted(groups.items()):
        recs.sort(key=lambda r: r["seed"])
        seeds = [r["seed"] for r in recs]
        benches = [r for r in recs if r["hpwl"] is not None]
        if not benches:
            continue
        max_ev = max([r["evals"] or 0 for r in recs] or [0])
        partial = []
        for r in recs:
            bad = (r["complete"] == 0)
            if not bad and max_ev and r["evals"] is not None and r["evals"] < 0.4 * max_ev:
                bad = True
            if bad:
                partial.append(r["seed"])
        arms.append({
            "exp": dirpath.name,
            "bench": bench,
            "key": key,
            "n": len(benches),
            "seeds": seeds,
            "best": {m["id"]: mean(r.get(m["id"]) for r in recs) for m in (metrics or [])},
            "final": {m["id"]: mean(r.get(m["id"] + "_final") for r in recs)
                      for m in (metrics or [])},
            "at_best": {
                "tns": mean(r["tns_at_best"] for r in recs),
                "wns": mean(r["wns_at_best"] for r in recs),
            },
            "evals": mean(r["evals"] for r in recs),
            "invalid": sum((r["invalid"] or 0) for r in recs),
            "wall": mean(r["wall"] for r in recs),
            "best_episode": mean(r["best_episode"] for r in recs),
            "sd": pstdev(r["hpwl"] for r in recs),
            "complete": (None if any(r["complete"] is None for r in recs)
                         else int(any(r["complete"] for r in recs))),
            "run_ids": sorted({r["run"] for r in recs if r["run"]}),
            "partial_seeds": partial,
            "rows": recs,
        })
    return {"dir": dirpath.name, "schema": schema, "arms": arms,
            "readme": read_text(dirpath / "README.md") if
            (dirpath / "README.md").exists() else ""}


# --------------------------------------------------------------------------- #
# data/additions/*.json  ->  手工补的臂（没有 per_seed_metrics.csv 的数字）
# --------------------------------------------------------------------------- #
ADDITION_ARM_FIELDS = ("seed", "hpwl", "hpwl_final", "tns", "wns",
                       "evals", "wall", "best_episode")
_HPWL_UNIT_WARNED = set()


def _normalize_hpwl_units(spec: dict, rows: list) -> None:
    """HPWL 内部一律用原始 fp。允许 spec 写 "unit": "M"（或 "k"）；
    未声明但数值 < 1e5 时按“百万”换算并警告一次（这些电路不可能只有几十万 fp 的 HPWL）。"""
    unit = str(spec.get("unit") or spec.get("hpwl_unit") or "").strip().lower()
    scale = {"m": 1e6, "million": 1e6, "k": 1e3}.get(unit)
    for r in rows:
        for k in ("hpwl", "hpwl_final"):
            v = r.get(k)
            if v is None:
                continue
            if scale:
                r[k] = v * scale
            elif 0 < v < 1e5:
                if "auto" not in _HPWL_UNIT_WARNED:
                    _HPWL_UNIT_WARNED.add("auto")
                    print("[warn] additions: HPWL < 1e5，按“百万”单位换算（×1e6）；"
                          "要显式控制请写 \"unit\": \"M\" 或给原始 fp", file=sys.stderr)
                r[k] = v * 1e6


def addition_rows(spec: dict):
    """把一个 addition 臂里的数字统一成 per-seed 行。

    支持三种写法（从精确到粗略），优先级 rows > seeds > 标量：
      rows  : [{"seed":3,"hpwl":500.0,"tns":-110.1,...}, ...]
      seeds : [500.0, 505.0]  + seed_ids: [3, 7]
      best/final + n/sd     : 只有聚合值的旧账本写法（页面会标「账本」）
    """
    rows = []
    raw = spec.get("rows")
    if isinstance(raw, list) and raw:
        for i, r in enumerate(raw):
            row = {k: (fnum(r.get(k)) if k != "seed" else int(float(r.get("seed", i + 1) or i + 1)))
                   for k in ADDITION_ARM_FIELDS}
            rows.append(row)
    elif isinstance(spec.get("seeds"), list) and spec["seeds"]:
        ids = spec.get("seed_ids") or list(range(1, len(spec["seeds"]) + 1))
        for i, v in enumerate(spec["seeds"]):
            rows.append({
                "seed": int(ids[i]) if i < len(ids) else i + 1,
                "hpwl": fnum(v), "hpwl_final": fnum(spec.get("final")),
                "tns": fnum(spec.get("tns_best")), "wns": fnum(spec.get("wns_best")),
                "evals": fnum(spec.get("evals")), "wall": fnum(spec.get("wall")),
                "best_episode": fnum(spec.get("best_episode")),
            })
    elif spec.get("best") is not None:
        rows.append({
            "seed": 1, "hpwl": fnum(spec.get("best")),
            "hpwl_final": fnum(spec.get("final")),
            "tns": fnum(spec.get("tns_best")), "wns": fnum(spec.get("wns_best")),
            "evals": fnum(spec.get("evals")), "wall": fnum(spec.get("wall")),
            "best_episode": fnum(spec.get("best_episode")),
        })
    _normalize_hpwl_units(spec, rows)
    return rows


def addition_arm(exp_id: str, spec: dict):
    """spec -> 与 load_batch 同形状的 arm 字典。"""
    rows = addition_rows(spec)
    if not rows:
        return None
    hp = [r["hpwl"] for r in rows if r["hpwl"] is not None]
    if not hp:
        return None
    n = int(spec.get("n") or len(rows))
    return {
        "exp": exp_id,
        "exp_title": spec.get("exp_title", ""),
        "bench": spec["bench"],
        "key": spec["key"],
        "label": spec.get("label") or spec["key"],
        "mode": spec.get("mode") or "other",
        "source": spec.get("source") or "manual",
        "n": n,
        "seeds": [r["seed"] for r in rows],
        "best": {"hpwl": mean(hp),
                 "tns": mean(r["tns"] for r in rows),
                 "wns": mean(r["wns"] for r in rows)},
        "final": {"hpwl": mean(r["hpwl_final"] for r in rows),
                  "tns": None, "wns": None},
        "at_best": {"tns": None, "wns": None},
        "evals": fnum(spec.get("evals")) if spec.get("evals") is not None
                 else mean(r["evals"] for r in rows),
        "invalid": int(spec.get("invalid") or 0),
        "wall": fnum(spec.get("wall")) if spec.get("wall") is not None
                else mean(r["wall"] for r in rows),
        "best_episode": fnum(spec.get("best_episode")),
        "sd": fnum(spec.get("sd")) if spec.get("sd") is not None else pstdev(hp),
        "complete": None,
        "run_ids": [],
        "partial_seeds": [],
        "rows": rows,
        "note": spec.get("note", ""),
    }


def load_additions():
    """读 data/additions/*.json，返回 [(file_stem, experiment_dict)]。"""
    out = []
    if not ADDITIONS.exists():
        return out
    for path in sorted(ADDITIONS.glob("*.json")):
        if path.name == "example.json" or path.name.startswith(("_", ".")):
            continue                      # 模板/草稿不算数据
        spec = read_json(path, None)
        if not isinstance(spec, dict):
            print(f"[warn] additions/{path.name}: 不是 JSON 对象，已跳过", file=sys.stderr)
            continue
        spec.setdefault("id", path.stem)
        out.append((path.stem, spec))
    return out


# --------------------------------------------------------------------------- #
# data/paper_results  ->  文献臂（与内部臂同图排序，但基准是自己的文献基线）
# --------------------------------------------------------------------------- #
PAPER_METRIC_KEYS = {"rWL": "rwl", "rOverflowH": "roverflowh",
                    "rOverflowV": "roverflowv", "NVP": "nvp",
                    "WNS": "wns", "TNS": "tns",
                    "DRC": "drc", "Power": "power", "CellArea": "cellarea"}
ARM_METRIC_KEYS = ("hpwl", "tns", "wns", "rwl", "roverflowh", "roverflowv",
                   "nvp", "drc", "power", "cellarea")


def build_paper_arms(papers: dict, registry: dict):
    """公开论文库 -> 文献臂 + 文献实验。

    * 单位已经在 data/paper_results 里归一化（value_norm），这里直接用。
    * 基线是每篇论文自己声明的 baseline_method（默认 DREAMPlace），
      所以同一行里的 Δ% 是“相对解析式经典基线”的改善，跨论文可比。
    """
    if not papers or not papers.get("papers"):
        return [], []
    pmap = paper_metric_map(registry)
    all_ids = [m["id"] for m in registry["metrics"]]
    idx = {}
    table_idx = {}
    for r in papers.get("results", []):
        key = pmap.get(r["metric"], r["metric"])
        if r.get("value_norm") is None:
            continue
        k = (r["paper"], r["method"], r["benchmark"])
        idx.setdefault(k, {})[key] = r["value_norm"]
        table_idx.setdefault(k, r.get("table", ""))
    # average rank 是按“表”给的（ICCAD 表 vs OpenROAD 表，设计集合不同）
    rank_idx = {}
    for r in papers.get("ranks", []):
        rank_idx[(r["paper"], r.get("table", ""), r["method"],
                  pmap.get(r["metric"], r["metric"]))] = r["value"]
    idea_idx = {m["name"]: m for m in papers.get("methods", [])}

    exps, arms = [], []
    for p in papers["papers"]:
        pid = p["id"]
        exp_id = f"paper:{pid}"
        base_method = p.get("baseline_method") or "DREAMPlace"
        benches = sorted({b for (pp, _m, b) in idx if pp == pid})
        exp = {
            "id": exp_id,
            "source": "paper",
            "dir": f"data/paper_results/{p.get('source_file', 'sources/' + pid + '.json')}",
            "date": "00000000",
            "title": p.get("title") or pid,
            "question": "",
            "purpose_html": "",
            "conclusion_html": "",
            "tags": ["paper", p.get("venue", "")],
            "refs": [],
            "benchmarks": benches,
            "arm_ids": [],
            "ledger": [],
            "control": {},
            "controls": {},
            "note": p.get("note", ""),
            "citation": p.get("citation", ""),
            "extraction": p.get("extraction", {}),
            "user_edited": [],
        }
        for (pp, method, bench), vals in sorted(idx.items()):
            if pp != pid:
                continue
            base_vals = idx.get((pid, base_method, bench), {})
            arm_id = f"paper:{pid}|{bench}|{method}"
            meta = idea_idx.get(method, {})
            exp["arm_ids"].append(arm_id)
            arms.append({
                "exp": exp_id,
                "exp_title": exp["title"],
                "bench": bench,
                "key": method,
                "id": arm_id,
                "label": method,
                "mode": "paper",
                "source": "paper",
                "n": None,
                "seeds": [],
                "best": {k: vals.get(k) for k in all_ids},
                "final": {k: vals.get(k) for k in all_ids},
                "at_best": {"tns": None, "wns": None},
                "evals": None,
                "invalid": 0,
                "wall": None,
                "best_episode": None,
                "sd": None,
                "complete": None,
                "run_ids": [],
                "partial_seeds": [],
                "rows": [],
                "paper": pid,
                "paper_title": p.get("title"),
                "paper_venue": p.get("venue"),
                "paper_year": p.get("year"),
                "paper_citation": p.get("citation"),
                "paper_table": table_idx.get((pid, method, bench)),
                "paper_page": (p.get("extraction") or {}).get("page"),
                "paper_base_method": base_method,
                "paper_base": {"best": {k: base_vals.get(k) for k in all_ids},
                               "final": {k: base_vals.get(k) for k in all_ids}},
                "idea": meta.get("idea"),
                "idea_source": meta.get("idea_source"),
                "rank": rank_idx.get((pid, table_idx.get((pid, method, bench)), method, "rwl")),
                "rank_metric": "rwl",
                "note": "",
                "user_edited": [],
            })
        exps.append(exp)
    return exps, arms


# --------------------------------------------------------------------------- #
# 跨论文一致性：同一个 (method, design, metric) 被多篇论文报告时的浮动
# --------------------------------------------------------------------------- #
def build_cross_paper(arms, upstream=None):
    """返回 (cells, by_arm)。

    cells: [{"method","bench","metric","n","mean","min","max","spread_pct","values"}]
    by_arm: {arm_id: {metric: cell}}  供前端在行内/详情里标注
    """
    cells = {}
    for a in arms:
        if a.get("source") != "paper":
            continue
        for mid, v in (a.get("best") or {}).items():
            if v is None:
                continue
            cells.setdefault((a["key"], a["bench"], mid), []).append((a["paper"], v))
    ack_idx = {}
    for c in (upstream or []):
        ack_idx[(c.get("method"), c.get("benchmark"), c.get("metric"))] = c.get("ack")
    out, by_arm = [], {}
    for (method, bench, mid), vals in sorted(cells.items()):
        if len({p for p, _ in vals}) < 2:
            continue
        xs = [v for _, v in vals]
        mean = sum(xs) / len(xs)
        lo, hi = min(xs), max(xs)
        spread = (hi - lo) / abs(mean) * 100 if mean else 0.0
        cell = {
            "method": method, "bench": bench, "metric": mid, "n": len(vals),
            "mean": mean, "min": lo, "max": hi, "spread_pct": spread,
            "agreement": ("strong" if spread <= 1 else "ok" if spread <= 5 else "weak"),
            "ack": ack_idx.get((method, bench, mid)),
            "values": [{"paper": p, "value": v} for p, v in sorted(vals)],
        }
        out.append(cell)
        for p, _ in vals:
            # 论文臂 id 规则： paper:<pid>|<bench>|<method>
            arm_id = f"paper:{p}|{bench}|{method}"
            by_arm.setdefault(arm_id, {})[mid] = cell
    return out, by_arm


# --------------------------------------------------------------------------- #
# LEDGER
# --------------------------------------------------------------------------- #
LEDGER_HEAD_RE = re.compile(
    r"^#{2,3}\s+(R\d+(?:/[A-Z]\d+)?)\s*[—–-]\s*(.+)$")


def parse_ledger(text: str):
    lines = text.splitlines()
    heads = []
    for idx, line in enumerate(lines):
        m = LEDGER_HEAD_RE.match(line.strip())
        if m:
            heads.append((idx, m.group(1), m.group(2).strip()))
    entries = []
    for k, (idx, rid, title) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        body = "\n".join(lines[idx + 1:end]).strip()
        clean_title = re.sub(r"[*`]", "", title).strip()
        entries.append({
            "uid": f"{rid}#{k + 1}",
            "id": rid,
            "title": clean_title,
            "body": body,
            "html": md_to_html(body),
        })
    return entries


def dirs_for_entry(entry, dir_names):
    toks = re.findall(r"`([^`]+)`", entry["title"] + " " + entry["body"][:800])
    found = set()
    for tok in toks:
        t = tok.replace("*", "").strip()
        if not t or " " in t or "/" in t:
            continue
        for d in dir_names:
            if d == tok or (len(t) >= 8 and (d.startswith(t) or t.startswith(d))):
                found.add(d)
    return sorted(found)


# --------------------------------------------------------------------------- #
# main build
# --------------------------------------------------------------------------- #
def build():
    overlay = json.loads(read_text(OVERLAY)) if OVERLAY.exists() else {}
    batches_meta = overlay.get("batches", {})
    refs = overlay.get("refs", {})
    bench_meta = overlay.get("benchmarks", {})
    notes = read_json(NOTES_PATH, {}) or {}
    notes_exp = notes.get("experiments", {}) or {}
    notes_arm = notes.get("arms", {}) or {}
    base_override = read_json(BASELINES_PATH, {}) or {}
    papers = read_json(PUBLIC_PAPERS, None)
    registry = load_registry()
    internal_metrics = [m for m in registry["metrics"] if "internal" in (m.get("kinds") or [])]
    reg_order = {b["id"]: b for b in registry["benchmarks"]}

    dirs = sorted([d for d in RECORDS.iterdir() if d.is_dir()]) if RECORDS.exists() else []
    dir_names = [d.name for d in dirs]
    # 离线档案：data/batches/<id>/per_seed_metrics.csv（同 schema，优先于云端 records）
    offline = sorted(d for d in DATA_BATCHES.iterdir() if d.is_dir()) if DATA_BATCHES.exists() else []
    for d in offline:
        if d.name not in dir_names:
            dirs.append(d)
            dir_names.append(d.name)
        else:
            dirs = [d if x.name == d.name else x for x in dirs]

    ledger_entries = parse_ledger(read_text(LEDGER)) if LEDGER.exists() else []
    ledger_by_uid = {e["uid"]: e for e in ledger_entries}
    ledger_by_id = {}
    for e in ledger_entries:
        ledger_by_id.setdefault(e["id"], []).append(e)
    for e in ledger_entries:
        e["dirs"] = dirs_for_entry(e, dir_names)

    experiments = []
    arms = []

    for d in dirs:
        batch = load_batch(d, internal_metrics)
        readme_title, sections = None, {}
        if batch:
            readme_title, sections = split_sections(batch["readme"])
            meta = batches_meta.get(d.name, {})
            user = notes_exp.get(d.name, {}) or {}
            purpose_md = (user.get("purpose_md") or meta.get("purpose_md")
                          or pick_section(sections, PURPOSE_HEADINGS))
            if not purpose_md:
                purpose_md = pick_section(
                    sections, ["配置", "run configuration", "setup", "scope"])
            if not purpose_md:
                preamble = sections.get("__preamble__", "")
                preamble = "\n".join(
                    ln for ln in preamble.splitlines()
                    if not ln.strip().startswith(">") and "机器可读汇总" not in ln)
                purpose_md = preamble.strip()[:800]
            conclusion_md = (user.get("conclusion_md") or meta.get("conclusion_md")
                             or pick_section(sections, CONCLUSION_HEADINGS))
            exp = {
                "id": d.name,
                "source": "records",
                "dir": f"experiment_records/{d.name}" if d.parent == RECORDS
                       else f"data/batches/{d.name}",
                "date": d.name[:8],
                "title": user.get("title") or meta.get("title") or readme_title or d.name,
                "question": user.get("question", meta.get("question", "")),
                "purpose_html": md_to_html(purpose_md),
                "conclusion_html": md_to_html(conclusion_md),
                "tags": user.get("tags") or meta.get("tags", []),
                "refs": [{"key": r, **(refs.get(r) or {"title": r})}
                         for r in (user.get("refs") or meta.get("refs", []))],
                "benchmarks": sorted({a["bench"] for a in batch["arms"]}),
                "arm_ids": [],
                "ledger": [],
                "control": meta.get("control", {}),
                "note": user.get("note", meta.get("note", "")),
                "controls": {},
                "user_edited": sorted(user.keys()),
            }
            for a in batch["arms"]:
                arm_id = f"{d.name}|{a['bench']}|{a['key']}"
                exp["arm_ids"].append(arm_id)
                mode = (meta.get("modes", {}).get(f"{a['bench']}|{a['key']}")
                        or meta.get("modes", {}).get(a["key"])
                        or classify_mode(a["key"], exp["title"]))
                label = (meta.get("arm_labels", {}).get(f"{a['bench']}|{a['key']}")
                         or meta.get("arm_labels", {}).get(a["key"])
                         or default_label(a["key"], exp["title"]))
                user_arm = notes_arm.get(arm_id, {}) or {}
                arms.append({**a,
                             "id": arm_id,
                             "label": user_arm.get("label") or label,
                             "mode": user_arm.get("mode") or mode,
                             "source": "records",
                             "exp_title": exp["title"],
                             "note": user_arm.get("note", a.get("note", "")),
                             "user_edited": sorted(user_arm.keys())})
            experiments.append(exp)

    # ---- data/additions/*.json（手工补充的实验/臂，或给已有批次追加臂）---------
    for stem, spec in load_additions():
        exp_id = spec.get("id") or stem
        existing = next((e for e in experiments if e["id"] == exp_id), None)
        if existing is None:
            existing = {
                "id": exp_id,
                "source": "additions",
                "dir": f"data/additions/{stem}.json",
                "date": str(spec.get("date", ""))[:8],
                "title": spec.get("title") or exp_id,
                "question": spec.get("question", ""),
                "purpose_html": md_to_html(spec.get("purpose_md", "")),
                "conclusion_html": md_to_html(spec.get("conclusion_md", "")),
                "tags": spec.get("tags", []),
                "refs": [{"key": r, **(refs.get(r) or {"title": r})}
                         for r in spec.get("refs", [])],
                "benchmarks": [],
                "arm_ids": [],
                "ledger": [],
                "control": spec.get("control", {}),
                "note": spec.get("note", ""),
                "controls": {},
                "user_edited": ["addition"],
            }
            experiments.append(existing)
        for aspec in spec.get("arms", []):
            if not aspec.get("bench") or not aspec.get("key"):
                print(f"[warn] additions/{stem}.json: 臂缺 bench/key，已跳过", file=sys.stderr)
                continue
            aspec.setdefault("exp_title", existing["title"])
            a = addition_arm(exp_id, aspec)
            if not a:
                continue
            a["id"] = f"{exp_id}|{a['bench']}|{a['key']}"
            if any(x["id"] == a["id"] for x in arms):
                print(f"[warn] additions/{stem}.json: {a['id']} 与归档臂同名，保留归档",
                      file=sys.stderr)
                continue
            arms.append(a)
            existing["arm_ids"].append(a["id"])
            if a["bench"] not in existing["benchmarks"]:
                existing["benchmarks"].append(a["bench"])
        existing["benchmarks"].sort()

    # ---- ledger-only arms -------------------------------------------------
    ledger_arms = overlay.get("ledger_arms", [])
    by_ledger = {}
    for spec in ledger_arms:
        by_ledger.setdefault(spec["ledger"], []).append(spec)
    for uid, specs in by_ledger.items():
        # 引用可以是稳定 id（"R53"）或旧式 uid（"R53#41"）。LEDGER 会重新编号，
        # 所以优先按 R 编号解析；同号多条时再用 uid/label 里的关键词消歧。
        entry = None
        if uid in ledger_by_uid:
            entry = ledger_by_uid[uid]
        else:
            cands = ledger_by_id.get(uid.split("#")[0]) or []
            if len(cands) == 1:
                entry = cands[0]
            elif cands:
                hint = " ".join(str(s.get("id", "")) + " " + str(s.get("label", "")) for s in specs)
                entry = next((e for e in cands if any(w and w in e["title"] for w in
                                                      re.split(r"[^\w\-]+", hint.lower()))), None)
                if entry is None:
                    print(f"[warn] LEDGER {uid} 有 {len(cands)} 条同号记录，无法消歧"
                          f"（{len(specs)} 条臂被跳过）；请在 meta_overlay.json 里写完整 uid",
                          file=sys.stderr)
                    continue
        if entry is None:
            print(f"[warn] meta_overlay.ledger_arms 引用了不存在的 LEDGER 记录 {uid}"
                  f"（{len(specs)} 条臂被跳过）；请改成现有 R 编号", file=sys.stderr)
            continue
        exp_id = f"ledger:{entry['uid']}"
        exp = {
            "id": exp_id,
            "source": "ledger",
            "dir": f"research/LEDGER.md#{entry['id']}",
            "date": "",
            "title": f"{entry['id']} — {entry['title']}",
            "question": next((s.get("question", "") for s in specs if s.get("question")), ""),
            "purpose_html": "",
            "conclusion_html": "",
            "tags": ["ledger"],
            "refs": [{"key": r, **refs.get(r, {"title": r})}
                     for r in next((s.get("refs") for s in specs if s.get("refs")), [])],
            "benchmarks": sorted({s["bench"] for s in specs}),
            "arm_ids": [],
            "ledger": [{"uid": entry["uid"], "id": entry["id"],
                        "title": entry["title"], "html": entry["html"]}],
            "control": {},
            "note": "原始 per-seed CSV 未回流本地，数字来自 LEDGER 记录（source=ledger）。",
        }
        for s in specs:
            arm_id = f"{exp_id}|{s['bench']}|{s['id']}"
            n = s.get("n") or len(s.get("seeds") or [])
            seeds = s.get("seeds") or []
            seed_ids = s.get("seed_ids") or list(range(1, len(seeds) + 1))
            rows = [{"seed": seed_ids[i] if i < len(seed_ids) else i + 1,
                     "hpwl": v, "hpwl_final": None, "tns": None,
                     "tns_final": None, "wns": None, "wns_final": None,
                     "tns_at_best": None, "wns_at_best": None,
                     "evals": s.get("evals"), "invalid": 0, "best_episode": None,
                     "wall": None, "complete": None, "run": None}
                    for i, v in enumerate(seeds)]
            exp["arm_ids"].append(arm_id)
            arms.append({
                "exp": exp_id,
                "exp_title": exp["title"],
                "bench": s["bench"],
                "key": s["id"],
                "id": arm_id,
                "label": s["label"],
                "mode": s.get("mode", "other"),
                "source": "ledger",
                "n": n,
                "seeds": seed_ids,
                "best": {"hpwl": s.get("best"),
                         "tns": s.get("tns_best"),
                         "wns": s.get("wns_best")},
                "final": {"hpwl": s.get("final"), "tns": None, "wns": None},
                "at_best": {"tns": None, "wns": None},
                "evals": s.get("evals"),
                "invalid": 0,
                "wall": s.get("wall"),
                "best_episode": None,
                "sd": s.get("sd"),
                "complete": None,
                "run_ids": [],
                "partial_seeds": [],
                "rows": rows,
                "note": s.get("note", ""),
            })
        experiments.append(exp)

    # ---- attach ledger entries to archive experiments ---------------------
    for exp in experiments:
        if exp["source"] != "records":
            continue
        for entry in ledger_entries:
            if exp["id"] in entry["dirs"]:
                exp["ledger"].append({"uid": entry["uid"], "id": entry["id"],
                                      "title": entry["title"],
                                      "html": entry["html"]})

    # ---- 文献臂（公开论文库：与内部臂同图排序，基准是自己的文献基线）------
    paper_exps, paper_arm_list = build_paper_arms(papers, registry)
    experiments.extend(paper_exps)
    arms.extend(paper_arm_list)

    _pmap = paper_metric_map(registry)
    _upstream = [{**c, "metric": _pmap.get(c.get("metric"), c.get("metric"))}
                 for c in ((papers or {}).get("cross_paper") or [])]
    cross_cells, cross_by_arm = build_cross_paper(arms, _upstream)
    for a in arms:
        cc = cross_by_arm.get(a["id"])
        if cc:
            a["cross_paper"] = cc

    # ---- benchmarks / baselines ------------------------------------------
    arm_by_id = {a["id"]: a for a in arms}
    benchmarks = []
    for bench, meta in bench_meta.items():
        spec = meta.get("baseline", {})
        ovr = base_override.get(bench) or {}
        # 用户在网页/CLI 里选定的基线优先于 meta_overlay.json
        chosen = {"exp": ovr.get("exp"), "key": ovr.get("key")} if ovr.get("exp") else spec
        base_arm = None
        for a in arms:
            if a["bench"] != bench:
                continue
            if a["exp"] == chosen.get("exp") and a["key"] == chosen.get("key"):
                base_arm = a
                break
        values = spec.get("values", {})
        user_set = bool(ovr.get("exp")) and base_arm is not None
        baseline = {
            "arm_id": base_arm["id"] if base_arm else None,
            "label": ((ovr.get("label") or base_arm["label"]) if user_set else
                      (spec.get("label") or (base_arm["label"] if base_arm else "基线"))),
            "source": ("用户设置（data/baselines.json）" if user_set
                       else spec.get("source", "")),
            "user_set": user_set,
            "default": {"exp": spec.get("exp"), "key": spec.get("key"),
                        "label": spec.get("label", "")},
            "n": base_arm["n"] if base_arm else spec.get("n"),
            "best": (dict(base_arm["best"]) if base_arm else dict(values.get("best", {}))),
            "final": (dict(base_arm["final"]) if base_arm else dict(values.get("final", {}))),
        }
        rb = reg_order.get(bench, {})
        benchmarks.append({
            "id": bench,
            "label": meta.get("label") or rb.get("label") or bench,
            "family": rb.get("family", ""),
            "noise_sd": meta.get("noise_sd"),
            "order": rb.get("order", meta.get("order", 99)),
            "note": meta.get("note", ""),
            "baseline": baseline,
            "count": sum(1 for a in arms
                         if a["bench"] == bench and a["best"]["hpwl"] is not None),
        })
    known = {b["id"] for b in benchmarks}
    for bench in sorted({a["bench"] for a in arms if a["bench"]}):
        if bench in known:
            continue
        paper_only = any(a["source"] == "paper" for a in arms if a["bench"] == bench)
        rb = reg_order.get(bench, {})
        order = rb.get("order", BENCH_ORDER.index(bench) if bench in BENCH_ORDER else 50)
        benchmarks.append({
            "id": bench, "label": rb.get("label", bench), "family": rb.get("family", ""),
            "order": order, "noise_sd": None,
            "note": ("仅文献数据（无内部 run）；文献臂的基线是各自论文声明的 DREAMPlace。"
                     if paper_only else "未在 meta_overlay.json 登记基线。"),
            "baseline": {"arm_id": None, "label": "文献基线（DREAMPlace）",
                         "source": "data/paper_results", "user_set": False,
                         "n": None, "best": {}, "final": {}},
            "count": sum(1 for a in arms if a["bench"] == bench),
        })
    benchmarks.sort(key=lambda b: b.get("order", 99))

    # 文献指标（rWL / rOverflow / NVP）的电路级基线 = 该设计的 DREAMPlace（文献臂）
    PAPER_ONLY_KEYS = ("rwl", "roverflowh", "roverflowv", "nvp")
    dream_by_bench = {}
    for a in arms:
        if a["source"] == "paper" and a["key"] == "DREAMPlace":
            dream_by_bench.setdefault(a["bench"], a)
    for b in benchmarks:
        base = b["baseline"]
        base.setdefault("best", {})
        base.setdefault("final", {})
        filled = False
        for k in PAPER_ONLY_KEYS:
            if base["best"].get(k) is None:
                a = dream_by_bench.get(b["id"])
                if a and a["best"].get(k) is not None:
                    base["best"][k] = a["best"][k]
                    base["final"][k] = a["final"][k]
                    filled = True
        if filled:
            base["paper_label"] = "文献基线（DREAMPlace）"

    # ---- resolve control arms (dashed comparison reference) --------------
    arm_index = {}
    for a in arms:
        arm_index[(a["exp"], a["key"], a["bench"])] = a["id"]
    for exp in experiments:
        controls = {}
        spec = exp.get("control") or {}
        for bench in exp["benchmarks"]:
            ref = spec.get(bench) or spec.get("default")
            if not ref or "|" not in ref:
                continue
            e, k = ref.split("|", 1)
            aid = arm_index.get((e, k, bench))
            if aid:
                controls[bench] = aid
        exp["controls"] = controls

    # keep only experiments that produced at least one arm
    experiments = [e for e in experiments if e["arm_ids"]]
    experiments.sort(key=lambda e: (e["date"] or "99999999", e["id"]), reverse=True)

    payload = {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "repo_root": str(ROOT),
        "sources": {
            "records": "experiment_records/*/per_seed_metrics.csv",
            "offline": "data/batches/*/per_seed_metrics.csv",
            "additions": "data/additions/*.json",
            "ledger": "research/LEDGER.md",
            "overlay": "meta_overlay.json",
            "notes": "data/notes.json",
            "baselines": "data/baselines.json",
            "papers": "data/paper_results/paper_results.json (父仓库、公开)",
        },
        "data_layers": DATA_SCHEMA_NOTE,
        "metric_notes": {
            "hpwl": "mean best GP-HPWL，越低越好；Δ% < 0（绿色）= 比基线好。",
            "tns": "mean best TNS（负值，越接近 0 越好）；Δ% < 0（绿色）= 违规量变小。",
            "wns": "mean best WNS（负值，越接近 0 越好）；Δ% < 0（绿色）= 违规量变小。",
        },
        "benchmarks": benchmarks,
        "experiments": experiments,
        "arms": arms,
        "ledger_entries": [{k: e[k] for k in ("uid", "id", "title", "html", "dirs")}
                           for e in ledger_entries],
        "papers": papers,
        "registry": registry,
        "cross_paper": cross_cells,
        "stats": {
            "experiments": len(experiments),
            "arms": len(arms),
            "records_arms": sum(1 for a in arms if a["source"] == "records"),
            "ledger_arms": sum(1 for a in arms if a["source"] == "ledger"),
            "manual_arms": sum(1 for a in arms if a["source"] in ("manual", "csv")),
            "seeds": sum((a["n"] or 0) for a in arms),
        },
    }
    return payload


def classify_mode(key: str, title: str) -> str:
    s = f"{key} {title}".lower()
    if "uniform" in s:
        return "uniform"
    if "probe" in s or re.search(r"\bp_\w|探针", s):
        return "probe"
    if any(t in s for t in ("surrmix", "gae", "cong", "regneg", "order_", "orientation",
                            "warmdir", "info")):
        return "inner"
    if any(t in s for t in ("opening", "opc", "opa", "op_", "alpha", "开局")):
        return "opening"
    if any(t in s for t in ("e8", "e1b", "eval", "schedule", "评估")):
        return "evaluation"
    if any(t in s for t in ("e10", "grid", "frozen", "dfscan")):
        return "grid"
    if any(t in s for t in ("warm", "hierheavy", "dfhier", "dfinit", "df-hier")):
        return "warm"
    if "fixed" in s:
        return "frozen"
    if "adaptive" in s:
        return "adaptive"
    return "other"


VARIANT_LABELS = {
    # fixed_step = EXPlace 原论文的配置（固定人工权重 + step 奖励），页面上就叫 EXPlace
    "fixed_step": "EXPlace（fixed + step）",
    "fixed_global": "fixed · global",
    "adaptive_global": "adaptive · global",
    "adaptive_step": "adaptive · step",
}


def default_label(key: str, title: str) -> str:
    m = re.search(r"df(\d+)_hier(\d+)", key)
    if m:
        return (f"df={int(m.group(1)) / 100:.2f} × hier={int(m.group(2)) / 100:.2f}")
    if key in VARIANT_LABELS:
        return VARIANT_LABELS[key]
    return key.replace("_", " ")


def write_payload(payload) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    js = "window.__PLACERANK_DATA__ = " + json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")) + ";\n"
    (OUT_DIR / "site-data.js").write_text(js, encoding="utf-8")
    (OUT_DIR / "site-data.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return OUT_DIR / "site-data.json"


def main():
    payload = build()
    if "--print" in sys.argv:
        print(json.dumps(payload["stats"], ensure_ascii=False, indent=2))
        for b in payload["benchmarks"]:
            print(f"{b['label']:<14} arms={b['count']:>3}  baseline={b['baseline']['label']}")
        return
    out = write_payload(payload)
    print(f"wrote {out} "
          f"({out.stat().st_size/1024:.0f} KB), "
          f"arms={payload['stats']['arms']} "
          f"experiments={payload['stats']['experiments']}")


if __name__ == "__main__":
    main()
