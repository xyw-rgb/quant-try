"""回测引擎的 5 个确定性单测（设计文档 5.5）。

期望值全部由测试内按规则公式独立计算（不走引擎代码），与引擎实现对拍。
"""
import numpy as np
import pandas as pd
import pytest

from backtest.engine import run_backtest
from factors.momentum import compute as momentum

C, S = 0.0001, 0.001  # 手续费 / 滑点


def make_data(days, codes, open_price=10.0, close_price=10.0):
    dates = pd.date_range("2026-07-01", periods=days, freq="B")
    shape = (days, len(codes))
    open_ = pd.DataFrame(open_price, index=dates, columns=codes, dtype=float)
    close = pd.DataFrame(close_price, index=dates, columns=codes, dtype=float)
    return dates, open_, close


def factor_frame(dates, rows: list[dict]):
    return pd.DataFrame(rows, index=dates[: len(rows)], dtype=float).reindex(dates)


# ---------- 1. 费用算术测试 ----------

def test_fee_arithmetic():
    """买入后立即卖出：净值必须精确等于按规则手算的 (1-c)²(1-s)/(1+s)。"""
    dates, open_, close = make_data(4, ["AAA"])
    fv = factor_frame(dates, [
        {"AAA": 0.10},   # d0 出买入信号
        {"AAA": 0.10},   # d1 开盘买入，收盘持有
        {"AAA": np.nan}, # d2 因子缺失 → 卖出信号
        {"AAA": np.nan}, # d3 开盘卖出
    ])
    res = run_backtest(close, open_, fv, commission=C, slippage=S)

    shares = 100_000 * (1 - C) / (10 * (1 + S))          # 独立公式
    expected = shares * (10 * (1 - S)) * (1 - C) / 100_000
    assert res.nav.iloc[-1] == pytest.approx(expected, rel=1e-12)
    # 与设计文档的近似式 1-2c-2s 的量级一致
    assert abs(res.nav.iloc[-1] - (1 - 2 * C - 2 * S)) < 1e-4


# ---------- 2. 无未来函数测试 ----------

def test_no_lookahead():
    """数据截断到第 X 天重跑，前 X 天的净值和交易必须与全量跑逐位一致。"""
    rng = np.random.default_rng(42)
    n = 60
    dates = pd.date_range("2026-01-01", periods=n, freq="B")
    prices = {}
    for code, drift in [("AAA", 0.002), ("BBB", -0.001)]:
        rets = rng.normal(drift, 0.01, n)
        prices[code] = 10 * np.exp(np.cumsum(rets))
    close = pd.DataFrame(prices, index=dates)
    open_ = close.shift(1).fillna(close.iloc[0])  # 开盘价=昨收，仅测试用
    fv = momentum(close, lookback=10)

    full = run_backtest(close, open_, fv, commission=C, slippage=S)
    x = 40
    trunc = run_backtest(close.iloc[:x], open_.iloc[:x], fv.iloc[:x],
                         commission=C, slippage=S)

    pd.testing.assert_series_equal(trunc.nav, full.nav.iloc[:x],
                                   check_exact=True)
    trunc_trades = trunc.trades
    full_trades_x = full.trades[full.trades["date"] <= dates[x - 1]]
    pd.testing.assert_frame_equal(
        trunc_trades.reset_index(drop=True),
        full_trades_x.reset_index(drop=True), check_exact=True)


# ---------- 3. 成交时点测试 ----------

def test_execution_at_next_open():
    """t 日信号的成交价必须等于真实的 t+1 开盘价（+滑点）。"""
    dates, open_, close = make_data(3, ["AAA"])
    open_["AAA"] = [10.0, 11.0, 12.0]
    fv = factor_frame(dates, [{"AAA": 0.1}] * 3)

    res = run_backtest(close, open_, fv, commission=C, slippage=S)
    buy = res.trades.iloc[0]
    assert buy["date"] == dates[1]                    # t+1 日成交
    assert buy["price"] == pytest.approx(11.0 * (1 + S), rel=1e-12)  # 真实开盘价+滑点


# ---------- 4. 滞回规则测试 ----------

def test_hysteresis_sequence():
    """排名 1→2→4→1：持有 → 持有 → 换仓 → 不动（设计文档 5.4）。"""
    codes = ["AAA", "BBB", "CCC", "DDD"]
    dates, open_, close = make_data(5, codes)
    fv = factor_frame(dates, [
        {"AAA": 0.10, "BBB": 0.08, "CCC": 0.05, "DDD": 0.02},  # AAA 第1 → 买
        {"BBB": 0.11, "AAA": 0.09, "CCC": 0.05, "DDD": 0.02},  # AAA 第2 → 持有
        {"BBB": 0.11, "CCC": 0.09, "DDD": 0.08, "AAA": 0.02},  # AAA 第4 → 换仓
        {"AAA": 0.12, "BBB": 0.10, "CCC": 0.05, "DDD": 0.02},  # BBB 第2 → 不动
        {"AAA": 0.12, "BBB": 0.10, "CCC": 0.05, "DDD": 0.02},
    ])
    res = run_backtest(close, open_, fv, hold_buffer=3, commission=C, slippage=S)

    actions = list(res.trades[["date", "action", "code"]].itertuples(
        index=False, name=None))
    assert actions == [
        (dates[1], "buy", "AAA"),               # d0 信号 → d1 开盘买
        (dates[3], "sell", "AAA"),              # d2 换仓信号 → d3 开盘执行
        (dates[3], "buy", "BBB"),
    ]
    assert res.positions.iloc[-1] == "BBB"      # d3 信号(BBB第2)不换仓


# ---------- 5. 黄金测试 ----------

def test_golden_hand_computed():
    """4 天 2 只 ETF，每一天净值按规则公式独立计算后与引擎对拍。"""
    dates, open_, close = make_data(4, ["AAA", "BBB"])
    open_["AAA"] = [10.0, 10.0, 11.0, 11.0]
    close["AAA"] = [10.0, 10.5, 11.0, 11.5]
    open_["BBB"] = close["BBB"] = 20.0
    fv = factor_frame(dates, [{"AAA": 0.1, "BBB": 0.05}] * 4)  # 始终买/持有 AAA

    res = run_backtest(close, open_, fv, commission=C, slippage=S)

    # 独立计算：d1 开盘全仓买入 AAA
    shares = 100_000 * (1 - C) / (10.0 * (1 + S))
    expected_nav = [
        1.0,                      # d0 无持仓
        shares * 10.5 / 100_000,  # d1 收盘 10.5
        shares * 11.0 / 100_000,  # d2 收盘 11.0
        shares * 11.5 / 100_000,  # d3 收盘 11.5
    ]
    np.testing.assert_allclose(res.nav.to_numpy(), expected_nav, rtol=1e-12)
    assert len(res.trades) == 1
    trade = res.trades.iloc[0]
    assert trade["fee"] == pytest.approx(100_000 * C, rel=1e-12)
    assert trade["price"] == pytest.approx(10.0 * (1 + S), rel=1e-12)
