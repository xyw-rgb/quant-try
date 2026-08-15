"""动量因子（设计文档 5.3）：momentum_N = close[t] / close[t-N] - 1。

前 N 日数据不足时值为 NaN，模型层会自动排除 NaN 标的。
"""
import pandas as pd

from factors.base import register


@register("momentum")
def compute(prices: pd.DataFrame, lookback: int = 25) -> pd.DataFrame:
    return prices / prices.shift(lookback) - 1
