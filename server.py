#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PlaceRank dev server (std-lib only).

    python .local/PlaceRank/server.py              # http://127.0.0.1:8770
    python .local/PlaceRank/server.py --port 9000  # custom port
    python .local/PlaceRank/server.py --host 0.0.0.0

Routes
------
GET  /                web/index.html + assets (static)
GET  /api/data        generated bundle (metadata + all arms)
GET  /api/state       data/baselines.json + data/notes.json (what the page may edit)
POST /api/rebuild     re-scan records / data / LEDGER -> web/data/*
POST /api/baseline    {"bench","exp","key","label"}  or  {"bench","reset":true}
POST /api/notes       {"scope":"experiment"|"arm","id":...,"fields":{...}}

Writes only ever touch ``data/*.json`` inside .local/PlaceRank; the archive
(experiment_records/, research/LEDGER.md) is never modified.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
DATA = HERE / "data"
BUILDER = HERE / "build_data.py"
BASELINES = DATA / "baselines.json"
NOTES = DATA / "notes.json"
BUILD_LOCK = threading.Lock()
WRITE_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# data store (single source of truth for page-editable state)
# --------------------------------------------------------------------------- #
def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"{path.name} 不是合法 JSON：{exc}") from exc


def save_json(path: Path, obj) -> None:
    """原子写：先写临时文件再 replace，避免中断留下半截 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def bundle_arms():
    """读构建产物里的臂索引，用于校验用户提交的 exp/key。"""
    path = WEB / "data" / "site-data.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return {(a["exp"], a["key"]): a for a in payload.get("arms", [])}


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def run_build() -> dict:
    with BUILD_LOCK:
        proc = subprocess.run(
            [sys.executable, str(BUILDER)],
            cwd=str(HERE), capture_output=True, text=True, encoding="utf-8",
            errors="replace",
        )
    ok = proc.returncode == 0
    return {
        "ok": ok,
        "stdout": (proc.stdout or "").strip(),
        "error": None if ok else (proc.stderr or proc.stdout or "").strip()[-2000:],
    }


# --------------------------------------------------------------------------- #
# mutations
# --------------------------------------------------------------------------- #
def set_baseline(req: dict) -> dict:
    bench = (req.get("bench") or "").strip()
    if not bench:
        raise ValueError("缺少 bench")
    store = load_json(BASELINES, {})
    if req.get("reset"):
        store.pop(bench, None)
        save_json(BASELINES, store)
        return {"bench": bench, "reset": True}
    exp = (req.get("exp") or "").strip()
    key = (req.get("key") or "").strip()
    if not exp or not key:
        raise ValueError("缺少 exp / key")
    if exp.startswith("paper:"):
        raise ValueError("文献臂不能当内部基线（它只有论文指标，没有 HPWL）")
    arms = bundle_arms()
    if arms is not None and (exp, key) not in arms:
        raise ValueError(f"找不到臂 {exp}|{key}（先重建数据再选）")
    store[bench] = {"exp": exp, "key": key}
    if req.get("label"):
        store[bench]["label"] = str(req["label"]).strip()
    save_json(BASELINES, store)
    return {"bench": bench, "exp": exp, "key": key}


NOTE_FIELDS = {
    "experiment": ("title", "question", "note", "purpose_md", "conclusion_md", "tags"),
    "arm": ("label", "note", "mode"),
}


def set_notes(req: dict) -> dict:
    scope = req.get("scope")
    ident = (req.get("id") or "").strip()
    if scope not in NOTE_FIELDS:
        raise ValueError("scope 必须是 experiment 或 arm")
    if not ident:
        raise ValueError("缺少 id")
    fields = req.get("fields") or {}
    if not isinstance(fields, dict):
        raise ValueError("fields 必须是对象")

    store = load_json(NOTES, {})
    bucket = store.setdefault("experiments" if scope == "experiment" else "arms", {})
    rec = dict(bucket.get(ident) or {})
    for k, v in fields.items():
        if k not in NOTE_FIELDS[scope]:
            continue  # 忽略未知字段，避免把页面表单塞脏数据写进来
        if v is None:
            rec.pop(k, None)
        elif isinstance(v, str) and not v.strip():
            rec.pop(k, None)          # 空值 = 删除覆盖（回落 meta_overlay）
        else:
            rec[k] = v.strip() if isinstance(v, str) else v
    if rec:
        bucket[ident] = rec
    else:
        bucket.pop(ident, None)
    save_json(NOTES, store)
    return {"scope": scope, "id": ident, "fields": rec}


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB), **kwargs)

    def log_message(self, fmt, *args):  # keep the console readable
        sys.stderr.write("  %s\n" % (fmt % args))

    def _send(self, status: int, obj) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"请求体不是 JSON：{exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return obj

    def do_POST(self):
        route = self.path.split("?")[0]
        try:
            if route == "/api/rebuild":
                result = run_build()
                self._send(200 if result["ok"] else 500, result)
                return
            if route in ("/api/baseline", "/api/notes"):
                req = self._read_body()
                with WRITE_LOCK:
                    payload = (set_baseline if route == "/api/baseline" else set_notes)(req)
                result = run_build()
                self._send(200 if result["ok"] else 500,
                           {"ok": result["ok"], "changed": payload,
                            "build": result})
                return
        except ValueError as exc:
            self._send(400, {"ok": False, "error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001
            self._send(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        self.send_error(404, "not found")

    def do_GET(self):
        route = self.path.split("?")[0]
        if route == "/api/data":
            path = WEB / "data" / "site-data.json"
            if not path.exists():
                result = run_build()
                if not result["ok"]:
                    self._send(500, {"ok": False, "error": result["error"]})
                    return
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if route == "/api/state":
            try:
                self._send(200, {
                    "ok": True,
                    "baselines": load_json(BASELINES, {}),
                    "notes": load_json(NOTES, {}),
                    "paths": {"baselines": str(BASELINES), "notes": str(NOTES)},
                })
            except ValueError as exc:
                self._send(500, {"ok": False, "error": str(exc)})
            return
        return super().do_GET()

    def end_headers(self):
        if self.path.endswith(("site-data.js", "site-data.json")):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-build", action="store_true",
                    help="skip the build on startup")
    args = ap.parse_args()

    if not (WEB / "data" / "site-data.js").exists() and not args.no_build:
        print("data missing -> building ...")
        print(run_build()["stdout"])

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"PlaceRank  ->  http://{args.host}:{args.port}/")
    print(f"可写状态   ->  {BASELINES.relative_to(HERE)}  {NOTES.relative_to(HERE)}")
    print("POST /api/rebuild | /api/baseline | /api/notes")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
