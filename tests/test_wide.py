"""宽表缓存测试：重建、增量合并、新鲜度校验（设计文档 5.1）。"""
import pandas as pd
import pytest

from data import wide
from data.paths import by_code_path


def write_by_code(store_dir, code, closes, start="2026-07-24"):
    dates = pd.date_range(start, periods=len(closes), freq="B")
    df = pd.DataFrame({
        "date": dates, "open": closes, "high": closes, "low": closes,
        "close": closes, "volume": [1000] * len(closes),
    })
    path = by_code_path(store_dir, code)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)


@pytest.fixture
def store(tmp_path):
    codes = ["AAA", "BBB"]
    write_by_code(tmp_path, "AAA", [10.0, 10.1, 10.2])
    write_by_code(tmp_path, "BBB", [20.0, 20.1, 20.2])
    wide.rebuild_wide(tmp_path, codes)
    return tmp_path, codes


def test_rebuild_produces_wide_tables_and_meta(store):
    tmp_path, codes = store
    close = wide.load_wide(tmp_path, "close")
    assert close.shape == (3, 2)
    assert list(close.columns) == codes
    assert close["AAA"].iloc[-1] == 10.2
    meta = wide.read_meta(tmp_path)
    assert meta["codes"] == codes
    assert wide.check_freshness(tmp_path, codes) == []


def test_freshness_detects_stale_cache_and_update_fixes(store):
    tmp_path, codes = store
    # 模拟 update：AAA 新增一天，宽表未更新 →  freshness 必须报过期
    write_by_code(tmp_path, "AAA", [10.0, 10.1, 10.2, 10.3])
    problems = wide.check_freshness(tmp_path, codes)
    assert len(problems) == 1 and "AAA" in problems[0]

    result = wide.update_wide(tmp_path, codes)
    assert result["action"] == "updated" and result["changed"] == ["AAA"]
    assert wide.check_freshness(tmp_path, codes) == []
    close = wide.load_wide(tmp_path, "close")
    assert close.shape == (4, 2)
    assert close["AAA"].iloc[-1] == 10.3
    assert pd.isna(close["BBB"].iloc[-1])  # BBB 当天无数据，应为 NaN


def test_update_wide_rejects_universe_change(store):
    tmp_path, _ = store
    with pytest.raises(RuntimeError, match="rebuild-wide"):
        wide.update_wide(tmp_path, ["AAA", "BBB", "CCC"])


def test_update_wide_first_call_builds(tmp_path):
    codes = ["AAA"]
    write_by_code(tmp_path, "AAA", [1.0, 1.1])
    result = wide.update_wide(tmp_path, codes)
    assert result["action"] == "rebuilt"
    assert wide.load_wide(tmp_path, "close").shape == (2, 1)
