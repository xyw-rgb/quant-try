"""绩效指标测试：已知性质的净值序列对拍。"""
import numpy as np
import pandas as pd
import pytest

from report.metrics import compute_metrics, max_drawdown


def test_max_drawdown_known():
    nav = pd.Series([1.0, 1.2, 0.9, 1.1],
                    index=pd.date_range("2026-07-01", periods=4, freq="B"))
    mdd, peak, trough = max_drawdown(nav)
    assert mdd == pytest.approx(0.9 / 1.2 - 1)  # -25%
    assert peak == nav.index[1]
    assert trough == nav.index[2]


def test_flat_nav():
    nav = pd.Series(1.0, index=pd.date_range("2026-01-01", periods=100, freq="B"))
    m = compute_metrics(nav)
    assert m["年化波动"] == 0.0
    assert m["夏普"] == 0.0
    assert m["最大回撤"] == 0.0
    assert m["累计收益"] == 0.0


def test_annualized_return():
    # 恰好 244 个交易日内净值 1 → 2，年化必须 = 100%
    dates = pd.date_range("2025-01-01", periods=244, freq="B")
    nav = pd.Series(np.geomspace(1, 2, 244), index=dates)
    m = compute_metrics(nav)
    assert m["年化收益"] == pytest.approx(1.0, rel=1e-9)
    assert m["累计收益"] == pytest.approx(1.0, rel=1e-9)


def test_turnover_and_cost():
    dates = pd.date_range("2025-01-01", periods=244, freq="B")
    nav = pd.Series(1.0, index=dates)
    trades = pd.DataFrame({
        "date": [dates[0], dates[1]],
        "action": ["buy", "sell"],
        "code": ["AAA", "AAA"],
        "price": [10.0, 10.0],
        "shares": [100.0, 100.0],
        "fee": [0.1, 0.1],
    })
    m = compute_metrics(nav, trades, initial_cash=10_000)
    # 成交总额 2000 / 本金 10000 / 1 年 = 20%
    assert m["年换手率"] == pytest.approx(0.2)
    assert m["交易成本"] == pytest.approx(0.2)
