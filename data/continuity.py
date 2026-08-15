"""因子连续性检查（设计文档 5.8）。

全量重拉换源后，用备份的旧数据和新数据分别计算最近 N 个交易日的动量因子，
逐标的对拍重叠日期，报告每标的最大绝对偏差。超阈值标的列出并 WARNING
（分红除权日附近可能合理，需人工核对）。
注意：这不是引擎黄金测试——黄金测试用合成数据测引擎逻辑，
证明不了新源数据的连续性。
"""
from __future__ import annotations

import pandas as pd


def factor_continuity_report(old: dict[str, pd.DataFrame],
                             new: dict[str, pd.DataFrame],
                             lookback: int = 25, days: int = 60,
                             threshold: float = 0.005
                             ) -> tuple[str, list[str]]:
    """逐标的对比新旧数据的动量因子值（动量定义同设计文档 5.3）。

    old/new: {code: by_code 格式的 DataFrame}。
    返回 (报告文本, 超阈值标的列表)。
    """
    lines = [f"动量因子连续性检查（lookback={lookback}，最近 {days} 个交易日，"
             f"阈值 {threshold:.2%}）"]
    flagged = []
    for code in sorted(set(old) & set(new)):
        mom = {}
        for key, frames in (("old", old), ("new", new)):
            close = frames[code].set_index("date")["close"].sort_index()
            mom[key] = (close / close.shift(lookback) - 1).dropna().tail(days)
        common = mom["old"].index.intersection(mom["new"].index)
        if common.empty:
            lines.append(f"  {code}: 无重叠交易日，跳过")
            continue
        dev = (mom["old"].loc[common] - mom["new"].loc[common]).abs().max()
        over = dev > threshold
        lines.append(f"  {code}: 最大绝对偏差 {dev:.4%}"
                     f"{'  ⚠ 超阈值' if over else ''}")
        if over:
            flagged.append(code)
    return "\n".join(lines), flagged
