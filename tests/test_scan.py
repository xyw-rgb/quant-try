"""参数敏感性扫描测试（W3）：离线合成数据，不碰网络与真实缓存。

合成行情设计：AAA 前段快涨后走平、BBB 前段走平后快涨、CCC 恒定——
不同动量窗口 N 会给出不同的排名与换仓时点，滑点只影响成交不影响信号。
"""
import pandas as pd
import pytest

from report.scan import (LOOKBACK_GRID, SLIPPAGE_GRID, format_scan_table,
                         run_param_scan)

DAYS = 130
_DATES = pd.bdate_range("2026-01-05", periods=DAYS)


def _series(first_half_up: bool) -> list[float]:
    """前 61 天日涨 1% 后走平（或前 61 天走平后日涨 1%）。"""
    if first_half_up:
        up = [100 * 1.01 ** i for i in range(61)]
        return up + [up[-1]] * (DAYS - 61)
    return [100.0] * 61 + [100 * 1.01 ** i for i in range(DAYS - 61)]


_CLOSE = pd.DataFrame({
    "AAA": _series(True),
    "BBB": _series(False),
    "CCC": [100.0] * DAYS,
}, index=_DATES)
_OPEN = _CLOSE.copy()


def _cfg() -> dict:
    return {
        "strategy": {"factor": "momentum", "lookback": 25, "top_n": 1,
                     "hold_buffer": 3, "abs_momentum_filter": True},
        "backtest": {"start": "2020-01-01", "initial_cash": 100000,
                     "commission": 0.0001, "slippage": 0.001},
    }


@pytest.fixture(scope="module")
def scan_df() -> pd.DataFrame:
    return run_param_scan(_cfg(), _CLOSE, _OPEN)


def test_row_count(scan_df):
    # 行数 = lookback 网格数 + 滑点网格数
    assert len(scan_df) == len(LOOKBACK_GRID) + len(SLIPPAGE_GRID)


def test_baseline_labels(scan_df):
    labels = scan_df["label"].tolist()
    assert "N=25*" in labels          # 基线 lookback 加 * 标注
    assert "滑点=0.10%*" in labels     # 基线滑点加 * 标注
    assert labels[0] == "N=10" and labels[-1] == "滑点=0.20%"


def test_lookback_actually_changes_results(scan_df):
    # N 不同 → 指标不同（验证真的传了参数，而不是跑了 7 次同样的回测）
    n_rows = scan_df[scan_df["label"].str.startswith("N=")]
    assert n_rows["年化收益"].nunique() > 1
    assert n_rows["夏普"].nunique() > 1


def test_slippage_reaches_engine(scan_df):
    slip_rows = scan_df[scan_df["label"].str.startswith("滑点=")]
    # 信号与滑点无关 → 同一批交易，年换手率基本不变
    t = slip_rows["年换手率"].tolist()
    assert max(t) / min(t) - 1 < 0.01
    # 佣金只随成交额微动，基本不变（滑点本身不计入"交易成本"列）
    c = slip_rows["交易成本"].tolist()
    assert max(c) / min(c) - 1 < 0.02
    # 滑点增大 → 年化收益严格下降：滑点参数真的进了引擎
    ann = slip_rows["年化收益"].tolist()
    assert ann[0] > ann[1] > ann[2]


def test_format_table(scan_df):
    text = format_scan_table(scan_df)
    for label in scan_df["label"]:
        assert label in text
