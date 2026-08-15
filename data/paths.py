"""存储路径约定（设计文档 5.1：by_code 权威源 + wide 派生缓存）。

另含 5.8 的 parquet 内嵌 metadata：by_code 写入时在 schema metadata 盖章
source/adjust；无 metadata 的存量文件按已知来源（eastmoney/qfq）默认处理。
"""
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

# 存量无 metadata 文件的已知来源（本项目历史数据全部来自东财前复权）
DEFAULT_META = {"source": "eastmoney", "adjust": "qfq"}


def by_code_dir(store_dir) -> Path:
    return Path(store_dir) / "by_code"


def by_code_path(store_dir, code: str) -> Path:
    return by_code_dir(store_dir) / f"{code}.parquet"


def wide_dir(store_dir) -> Path:
    return Path(store_dir) / "wide"


def wide_path(store_dir, field: str) -> Path:
    return wide_dir(store_dir) / f"{field}.parquet"


def wide_meta_path(store_dir) -> Path:
    return wide_dir(store_dir) / "meta.json"


def request_state_path(store_dir) -> Path:
    return Path(store_dir) / "request_budget.json"


def read_parquet_meta(path) -> dict:
    """读 by_code parquet 的 source/adjust metadata；无 metadata 按默认值处理。"""
    meta = pq.read_schema(path).metadata or {}
    return {k: meta.get(k.encode(), v.encode()).decode()
            for k, v in DEFAULT_META.items()}


def write_by_code(path, df, source: str, adjust: str) -> None:
    """写 by_code 并在 schema metadata 盖章来源/复权方式（每次写入重新盖章）。"""
    table = pa.Table.from_pandas(df, preserve_index=False)
    table = table.replace_schema_metadata({
        **(table.schema.metadata or {}),
        b"source": source.encode(),
        b"adjust": adjust.encode(),
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)
