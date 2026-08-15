"""宽表派生缓存：构建、增量合并、新鲜度校验（设计文档 5.1）。

by_code 是唯一权威源（管"写"）；宽表是派生缓存（管"读"）。
因子/回测/信号只读宽表。meta.json 记录构建信息用于新鲜度校验：
缓存过期时报错要求 rebuild-wide，绝不用过期缓存出信号。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from data.paths import by_code_path, wide_dir, wide_meta_path, wide_path

FIELDS = ["open", "high", "low", "close", "volume"]


def _read_by_code(store_dir, code: str) -> pd.DataFrame:
    return pd.read_parquet(by_code_path(store_dir, code))


def _last_date(store_dir, code: str) -> str:
    df = pd.read_parquet(by_code_path(store_dir, code), columns=["date"])
    return df["date"].max().strftime("%Y-%m-%d")


def read_meta(store_dir) -> dict | None:
    p = wide_meta_path(store_dir)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _write_meta(store_dir, codes: list[str]) -> None:
    meta = {
        "built_at": datetime.now().isoformat(timespec="seconds"),
        "codes": list(codes),
        "last_dates": {c: _last_date(store_dir, c) for c in codes},
    }
    wide_meta_path(store_dir).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def rebuild_wide(store_dir, codes: list[str]) -> dict:
    """全量重建：读所有 by_code → 重写宽表缓存 + 元信息。"""
    frames = {c: _read_by_code(store_dir, c).set_index("date") for c in codes}
    wd = wide_dir(store_dir)
    wd.mkdir(parents=True, exist_ok=True)
    shapes = {}
    for field in FIELDS:
        wide = pd.DataFrame({c: f[field] for c, f in frames.items()}).sort_index()
        wide.to_parquet(wide_path(store_dir, field))
        shapes[field] = wide.shape
    _write_meta(store_dir, codes)
    return {"action": "rebuilt", "shape_close": shapes["close"]}


def update_wide(store_dir, codes: list[str]) -> dict:
    """增量合并：只把 by_code 中比缓存新的行追加进宽表。

    缓存不存在（首次）自动全量构建；标的池不一致时拒绝并要求 rebuild-wide。
    """
    meta = read_meta(store_dir)
    if meta is None:
        return rebuild_wide(store_dir, codes)
    if set(meta["codes"]) != set(codes):
        raise RuntimeError("标的池与宽表缓存不一致，请先运行 rebuild-wide")

    changed = [c for c in codes
               if _last_date(store_dir, c) > meta["last_dates"].get(c, "")]
    if not changed:
        return {"action": "up-to-date", "changed": []}

    new_rows = {}
    for c in changed:
        threshold = pd.Timestamp(meta["last_dates"][c])
        df = _read_by_code(store_dir, c)
        new_rows[c] = df[df["date"] > threshold].set_index("date")
    for field in FIELDS:
        wide = pd.read_parquet(wide_path(store_dir, field))
        for c in changed:
            s = new_rows[c][field]
            if not s.index.difference(wide.index).empty:
                wide = wide.reindex(wide.index.union(s.index))
            wide.loc[s.index, c] = s
        wide.sort_index().to_parquet(wide_path(store_dir, field))

    _write_meta(store_dir, codes)
    return {"action": "updated", "changed": changed}


def check_freshness(store_dir, codes: list[str]) -> list[str]:
    """新鲜度校验：宽表缓存是否与 by_code 一致。返回问题列表，空 = 新鲜。"""
    meta = read_meta(store_dir)
    if meta is None:
        return ["宽表缓存不存在，请运行 rebuild-wide"]
    problems = []
    if set(meta["codes"]) != set(codes):
        problems.append("标的池配置与宽表缓存不一致，请运行 rebuild-wide")
        return problems
    for c in codes:
        actual = _last_date(store_dir, c)
        cached = meta["last_dates"].get(c, "")
        if actual != cached:
            problems.append(
                f"{c}: by_code 最后日期 {actual} ≠ 宽表记录 {cached}，请运行 rebuild-wide")
    return problems


def load_wide(store_dir, field: str) -> pd.DataFrame:
    """读宽表（因子/回测/信号的唯一数据入口）。索引=日期，列=标的代码。"""
    return pd.read_parquet(wide_path(store_dir, field))
