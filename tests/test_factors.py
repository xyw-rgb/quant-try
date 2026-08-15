"""动量因子测试：手算对拍。"""
import numpy as np
import pandas as pd

from factors.momentum import compute


def test_momentum_hand_computed():
    dates = pd.date_range("2026-07-01", periods=5, freq="B")
    prices = pd.DataFrame({
        "AAA": [10.0, 11.0, 12.0, 13.0, 14.0],
        "BBB": [20.0, 20.0, 22.0, 22.0, 24.2],
    }, index=dates)

    mom = compute(prices, lookback=2)

    # 前 lookback 行必须是 NaN
    assert mom.iloc[:2].isna().all().all()
    # 手算: close[t] / close[t-2] - 1
    assert mom["AAA"].iloc[2] == 12.0 / 10.0 - 1
    assert mom["AAA"].iloc[4] == 14.0 / 12.0 - 1
    assert mom["BBB"].iloc[4] == 24.2 / 22.0 - 1


def test_momentum_nan_propagates():
    dates = pd.date_range("2026-07-01", periods=4, freq="B")
    prices = pd.DataFrame({"AAA": [10.0, np.nan, 12.0, 13.0]}, index=dates)
    mom = compute(prices, lookback=1)
    assert np.isnan(mom["AAA"].iloc[2])  # 依赖缺失的前值 → NaN
