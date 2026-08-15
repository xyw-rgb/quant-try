"""参数集成投票（设计文档 5.4a，阶段 1b）与调仓门控（7.4，阶段 1c）。

动机：W3 证明单一动量窗口 N 的收益有明显运气成分。不选任何一个 N，
让 N∈{10,20,25} 三个窗口各自独立模拟虚拟子策略（各自的动量截面、
各自的虚拟持仓 held_w、同一套 target_weights 规则），每日多数票合成：
换仓需要多数同意，单一窗口的抖动被另外两票否决——投票机制本身就是
换手阻尼器，这是它同时承担"降换手"职责的原因。

rebalance 调仓门控：daily/weekly/monthly，仅每 ISO 周/自然月的首个
交易日允许实际目标变化（1c 慢速双动量 = 单窗口 + monthly）。
单窗口输入（len(factor_frames)==1）时 quorum 自动为 1，退化为
单策略 + 调仓门控：目标 = 窗口自己的目标（空 → 空仓）。

铁律 3 不变：回测与每日信号共用同一段合成代码（合成器是决策代码的一部分）。
"""
from __future__ import annotations

import pandas as pd

from model.rank import target_weights

VOTE_WINDOWS = [10, 20, 25]   # 契约 5.4a：N∈{10,20,25}
VOTE_QUORUM = 2               # 多数票门槛：≥2 票才能成为实际目标
REBALANCE_MODES = ("daily", "weekly", "monthly")


def ensemble_signals(factor_frames: dict[int, pd.DataFrame], *,
                     top_n: int = 1, hold_buffer: int = 3,
                     abs_momentum_filter: bool = True,
                     rebalance: str = "daily",
                     weekly: bool | None = None) -> pd.Series:
    """逐日迭代：各窗口虚拟子策略出票 → 多数票合成每日目标持仓。

    factor_frames: {窗口 N: 因子值宽表（索引=日期，列=标的）}，索引需一致。
    返回每日目标持仓代码 Series（""=空仓），索引为交易日。
    rebalance：daily=每日可换仓；weekly=仅 ISO 周首个交易日；monthly=仅
    自然月首个交易日（其他日子继承前一目标）。weekly=True/False 是
    rebalance="weekly"/"daily" 的兼容别名（1b 遗留）。
    无未来函数：t 日信号只用 t 日及之前的因子值（虚拟状态逐日迭代天然满足）。
    """
    if weekly is not None:  # 兼容别名（1b 的调用与测试）
        rebalance = "weekly" if weekly else "daily"
    if rebalance not in REBALANCE_MODES:
        raise ValueError(f"未知 rebalance: {rebalance}（可选 {REBALANCE_MODES}）")

    dates = factor_frames[next(iter(factor_frames))].index
    single = len(factor_frames) == 1
    quorum = 1 if single else VOTE_QUORUM  # 单窗口退化为单策略 + 门控
    held_w = {w: None for w in factor_frames}  # 各窗口虚拟持仓，独立演化
    held = ""                                  # 实际持仓（合成结果）
    prev_period: tuple | None = None
    records: dict[pd.Timestamp, str] = {}

    for date in dates:
        # 各窗口先出自己的虚拟目标并更新 held_w（子策略互不影响，
        # 状态不向实际持仓收敛）
        votes: dict[str, int] = {}
        for w, fv in factor_frames.items():
            target = target_weights(fv.loc[date], held=held_w[w],
                                    top_n=top_n, hold_buffer=hold_buffer,
                                    abs_momentum_filter=abs_momentum_filter)
            held_w[w] = next(iter(target), None)
            if held_w[w] is not None:
                votes[held_w[w]] = votes.get(held_w[w], 0) + 1

        is_check_day = True
        if rebalance != "daily":
            if rebalance == "monthly":
                period = (date.year, date.month)          # 自然月
            else:
                iso = date.isocalendar()
                period = (iso.year, iso.week)             # ISO 周
            is_check_day = period != prev_period
            prev_period = period

        if is_check_day:
            if single:
                # 单窗口退化：目标 = 窗口自己的目标（空 → 空仓，绝对动量过滤）
                held = held_w[next(iter(factor_frames))] or ""
            else:
                # 某标的获 ≥2 票 → 实际目标；三票分散或无票 → 维持当前实际持仓
                winners = [c for c, n in votes.items() if n >= quorum]
                if winners:  # 3 窗口下至多 1 个；更多窗口平票时确定性取票数高者
                    held = min(winners, key=lambda c: (-votes[c], c))
        records[date] = held

    return pd.Series(records, name="ensemble_target")
