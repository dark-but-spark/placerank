"""路径解析：让 `placerank` 既能 `pip install -e .`，也能直接在仓库里跑。

优先顺序：
1. 环境变量 PLACERANK_HOME
2. 包文件所在目录的父目录（editable install / 源码树）
3. 当前工作目录（只要那里有 build_data.py + web/）
"""

from __future__ import annotations

import os
from pathlib import Path


def _valid(p: Path) -> bool:
    return (p / "build_data.py").exists() and (p / "web").is_dir()


def find_home() -> Path:
    env = os.environ.get("PLACERANK_HOME")
    if env:
        return Path(env).expanduser().resolve()
    here = Path(__file__).resolve().parents[1]
    if _valid(here):
        return here
    cwd = Path.cwd()
    if _valid(cwd):
        return cwd
    raise SystemExit(
        "找不到 PlaceRank 目录：设 PLACERANK_HOME=<.../.local/PlaceRank> 或在仓库目录里运行"
    )


HOME = find_home()
ROOT = HOME.parents[1]                  # .local/PlaceRank -> EXPlace
WEB = HOME / "web"
DATA = HOME / "data"
BASELINES = DATA / "baselines.json"
NOTES = DATA / "notes.json"
def _public_papers_path() -> Path:
    env = os.environ.get("PLACERANK_PAPERS")
    if env:
        return Path(env).expanduser()
    local = HOME / "data" / "public" / "paper_results.json"
    if local.exists():
        return local
    return ROOT / "data" / "paper_results" / "paper_results.json"


PUBLIC_PAPERS = _public_papers_path()
COLLECTOR = (HOME / "tools" / "collect_paper_results.py"
             if (HOME / "tools" / "collect_paper_results.py").exists()
             else ROOT / "script" / "collect_paper_results.py")
