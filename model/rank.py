"""排序模型：因子值 → 目标持仓（设计文档 5.4，规则确定性无歧义）。

语义定义：
  top_n              持仓数量，只管"买几个"
  hold_buffer        卖出阈值排名，只作卖出门槛；不是持有数量上限
  abs_momentum_filter 绝对动量过滤，只在建仓时生效（建仓要求动量 > 0）

确定性规则（与设计文档 5.4 伪代码一致）：
  - 持仓排名 ≤ hold_buffer → 继续持有（第 2、3 名也不动，防来回打脸）
  - 持仓排名 > hold_buffer（或因子值缺失）→ 卖出，买入当前第 1 名
  - 空仓 → 买入第 1 名（须通过绝对动量过滤，否则保持空仓）
  - 因子值降序时若第 1 名动量 ≤ 0，则全部 ≤ 0，自然无候选可买

回测引擎与每日信号共用本函数，保证回测/实盘逻辑一致。
"""
from __future__ import annotations

import pandas as pd


def target_weights(factor_row: pd.Series,
                   held: str | None = None,
                   top_n: int = 1,
                   hold_buffer: int = 3,
                   abs_momentum_filter: bool = True) -> dict[str, float]:
    """输入某日因子值截面 + 当前持仓，输出 {标的: 权重}。空仓返回 {}。"""
    valid = factor_row.dropna().sort_values(ascending=False)
    if valid.empty:
        return {}

    rank_of = {code: i + 1 for i, code in enumerate(valid.index)}
    held_list = [held] if held is not None else []

    # 留在缓冲区内的持仓继续持有
    chosen = [h for h in held_list
              if h in rank_of and rank_of[h] <= hold_buffer]

    # 空出的仓位按排名依次补入（建仓须通过绝对动量过滤）
    for code in valid.index:
        if len(chosen) >= top_n:
            break
        if code in chosen:
            continue
        if abs_momentum_filter and valid[code] <= 0:
            continue
        chosen.append(code)

    weight = 1.0 / top_n  # 未填满的仓位留作现金
    return {code: weight for code in chosen}
