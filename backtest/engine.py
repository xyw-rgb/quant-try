"""回测引擎（设计文档 5.5）。

主循环（t 日收盘出信号 → t+1 日开盘成交）：
  1) 开盘：执行昨日收盘的信号（买入价 = 开盘×(1+滑点)，卖出价 = 开盘×(1-滑点)，
     双边收手续费）。成交价 NaN（停牌）则整笔订单顺延，直到可成交
  2) 收盘：估值（收盘价前向填充，停牌日按最后可得价估值）
  3) 收盘后：用 t 日及之前的因子值出信号（未来函数红线：绝不碰 t 日之后的数据）
信号来源二选一：target_weights 单窗口（默认）或 signal_series 预合成
序列（5.4a 投票集成），撮合/费用/估值逻辑完全一致。
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from model.rank import target_weights


@dataclass
class BacktestResult:
    nav: pd.Series        # 每日收盘净值（首日 = 1.0）
    trades: pd.DataFrame  # date, action, code, price, shares, fee
    positions: pd.Series  # 每日收盘持仓代码（空仓为 ""）


def run_backtest(close: pd.DataFrame,
                 open_: pd.DataFrame,
                 factor_values: pd.DataFrame | None = None,
                 *,
                 top_n: int = 1,
                 hold_buffer: int = 3,
                 abs_momentum_filter: bool = True,
                 initial_cash: float = 100_000.0,
                 commission: float = 0.0001,
                 slippage: float = 0.001,
                 start: str | None = None,
                 signal_series: pd.Series | None = None) -> BacktestResult:
    """signal_series：预合成的每日目标持仓 Series（""=空仓，5.4a 投票集成用）。
    给出时每日信号直接取它（代码→{code:1.0}，""→{}），不再调 target_weights，
    factor_values 可为 None；不给时行为与原先完全一致。"""
    if signal_series is None and factor_values is None:
        raise ValueError("factor_values 与 signal_series 至少给一个")
    dates = close.index
    if start is not None:
        dates = dates[dates >= pd.Timestamp(start)]
    close_ff = close.ffill()  # 估值用：停牌日按最后可得价

    cash = float(initial_cash)
    shares: dict[str, float] = {}
    pending: dict[str, float] | None = None
    nav_records: dict[pd.Timestamp, float] = {}
    pos_records: dict[pd.Timestamp, str] = {}
    trade_records: list[tuple] = []

    for date in dates:
        # 1) 开盘：执行昨日收盘的信号
        if pending is not None:
            to_sell = [c for c in shares if c not in pending]
            to_buy = [c for c in pending if c not in shares]
            opens = open_.loc[date]
            if all(not pd.isna(opens.get(c)) for c in to_sell + to_buy):
                for c in to_sell:  # 先卖后买
                    price = opens[c] * (1 - slippage)
                    amount = shares[c] * price
                    fee = amount * commission
                    cash += amount - fee
                    trade_records.append((date, "sell", c, price, shares[c], fee))
                    del shares[c]
                if to_buy:
                    equity_est = cash + sum(
                        sh * opens[c] for c, sh in shares.items())
                    for c in to_buy:
                        spend = min(pending[c] * equity_est, cash)
                        price = opens[c] * (1 + slippage)
                        fee = spend * commission
                        shares[c] = (spend - fee) / price
                        cash -= spend
                        trade_records.append(
                            (date, "buy", c, price, shares[c], fee))
                pending = None
            # 成交价缺失（停牌）：pending 保留，顺延至下一交易日

        # 2) 收盘估值
        nav = cash + sum(sh * close_ff.loc[date, c] for c, sh in shares.items())
        nav_records[date] = nav / initial_cash
        pos_records[date] = next(iter(shares), "")

        # 3) 收盘后出信号（与每日信号共用的同一个 target_weights）
        if signal_series is not None:
            code = signal_series.get(date, "")
            target = {code: 1.0} if code else {}
        else:
            held = next(iter(shares), None)
            target = target_weights(factor_values.loc[date], held=held,
                                    top_n=top_n, hold_buffer=hold_buffer,
                                    abs_momentum_filter=abs_momentum_filter)
        if set(target) != set(shares):
            pending = target

    return BacktestResult(
        nav=pd.Series(nav_records, name="nav"),
        trades=pd.DataFrame(
            trade_records,
            columns=["date", "action", "code", "price", "shares", "fee"]),
        positions=pd.Series(pos_records, name="position"),
    )
