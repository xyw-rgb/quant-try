"""数据校验测试：合成数据覆盖设计文档 5.2 的全部校验项。"""
import pandas as pd
import pytest

from data.validate import validate_symbol


def make_df(closes=(10.0, 10.1, 10.2), dates=("2026-07-24", "2026-07-27", "2026-07-28")):
    closes = list(closes)
    return pd.DataFrame({
        "date": pd.to_datetime(list(dates)),
        "open": closes,
        "high": [c * 1.01 for c in closes],
        "low": [c * 0.99 for c in closes],
        "close": closes,
        "volume": [1000] * len(closes),
    })


def errors(issues):
    return [m for level, m in issues if level == "error"]


def test_clean_data_passes():
    assert validate_symbol(make_df(), "TEST") == []


def test_nan_close_is_error():
    df = make_df()
    df.loc[1, "close"] = None
    assert any("缺失" in m for m in errors(validate_symbol(df, "TEST")))


def test_high_below_low_is_error():
    df = make_df()
    df.loc[0, "high"], df.loc[0, "low"] = df.loc[0, "low"], df.loc[0, "high"]
    assert any("high < low" in m for m in errors(validate_symbol(df, "TEST")))


def test_non_positive_close_is_error():
    assert errors(validate_symbol(make_df(closes=(10.0, 0.0, 10.2)), "TEST"))


def test_duplicate_dates_is_error():
    df = make_df(dates=("2026-07-24", "2026-07-24", "2026-07-28"))
    assert any("重复日期" in m for m in errors(validate_symbol(df, "TEST")))


def test_non_monotonic_dates_is_error():
    df = make_df(dates=("2026-07-27", "2026-07-24", "2026-07-28"))
    assert any("单调递增" in m for m in errors(validate_symbol(df, "TEST")))


def test_extreme_return_is_error():
    # 单日 +30% 超过 21% 阈值，疑似复权错误
    assert any("复权" in m for m in errors(validate_symbol(
        make_df(closes=(10.0, 13.0, 13.1)), "TEST")))


def test_missing_trade_days_escalates_for_small_universe():
    calendar = pd.to_datetime(["2026-07-24", "2026-07-25", "2026-07-27", "2026-07-28"])
    df = make_df()  # 缺 2026-07-25
    issues = validate_symbol(df, "TEST", calendar=pd.DatetimeIndex(calendar),
                             escalate_missing=True)
    assert any("缺少" in m for m in errors(issues))
    # 大池子场景只告警不熔断
    warns = [m for level, m in validate_symbol(
        df, "TEST", calendar=pd.DatetimeIndex(calendar), escalate_missing=False)
        if level == "warn"]
    assert any("缺少" in m for m in warns)


def test_known_halts_whitelist():
    # 已核实的停牌日进入白名单后不再报错（513100 份额拆分停牌的情形）
    calendar = pd.DatetimeIndex(
        pd.to_datetime(["2026-07-24", "2026-07-25", "2026-07-27", "2026-07-28"]))
    df = make_df()  # 缺 2026-07-25
    issues = validate_symbol(df, "TEST", calendar=calendar,
                             escalate_missing=True,
                             known_halts=["2026-07-25"])
    assert issues == []
