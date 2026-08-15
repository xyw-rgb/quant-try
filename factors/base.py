"""因子接口约定与注册表（设计文档 4.3）。

新增因子的唯一要求：写一个 compute 函数并注册——

    @register("my_factor")
    def compute(prices: pd.DataFrame, **params) -> pd.DataFrame:
        # 输入: 索引=日期, 列=标的代码, 值=收盘价（来自宽表）
        # 输出: 同形状的因子值 DataFrame（缺失为 NaN）

配置里 strategy.factor 写名字即可接入，回测与信号自动共用。
"""
from collections.abc import Callable

import pandas as pd

FactorFn = Callable[..., pd.DataFrame]
REGISTRY: dict[str, FactorFn] = {}


def register(name: str):
    def deco(fn: FactorFn) -> FactorFn:
        REGISTRY[name] = fn
        return fn
    return deco


def get_factor(name: str) -> FactorFn:
    if name not in REGISTRY:
        raise KeyError(f"未注册的因子: {name}（已有: {sorted(REGISTRY)}）")
    return REGISTRY[name]
