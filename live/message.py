"""微信推送消息构建（结构化格式 + 大白话说明）。

纯函数，不碰 IO，易测试。signal（收盘信号）与 brief（盘前播报）共用
排名/持仓行的格式化。策略规则见设计文档 5.4：
top_n=1、hold_buffer（跌出前 N 名缓冲区才换仓，换仓买第 1 名）、
绝对动量过滤（建仓要求动量 > 0）。
"""
from __future__ import annotations

import pandas as pd


def _ranked(factor_row: pd.Series) -> pd.Series:
    """动量降序排名（NaN 不参与）。"""
    return factor_row.dropna().sort_values(ascending=False)


def _rank(factor_row: pd.Series, code: str) -> int | None:
    """某标的的动量排名（1 起）；无动量值返回 None。"""
    ranked = _ranked(factor_row)
    if code not in ranked.index:
        return None
    return int(ranked.index.get_loc(code)) + 1


def _holding_lines(target: str, factor_row: pd.Series, names: dict) -> list[str]:
    """持仓行：代码 名称 | 仓位 100% | 动量 +x.x%；空仓单独一行。"""
    if not target:
        return ["空仓（不持有任何标的）"]
    v = factor_row.get(target)
    v_str = f"{v:+.1%}" if v is not None and pd.notna(v) else "无数据"
    return [f"{target} {names.get(target, '')} | 仓位 100% | 动量 {v_str}"]


def _top_lines(factor_row: pd.Series, names: dict, n: int = 3) -> list[str]:
    """动量排名 TopN 行。"""
    return [f"{i}. {c} {names.get(c, '')} {v:+.1%}"
            for i, (c, v) in enumerate(_ranked(factor_row).head(n).items(), 1)]


def _explain(action: str, prev: str, target: str,
             factor_row: pd.Series, hold_buffer: int) -> str:
    """大白话说明"发生了什么"：每种 action 一个模板。"""
    if action == "换仓":
        prev_rank = _rank(factor_row, prev)
        return (f"原持仓 {prev} 动量排名跌至第 {prev_rank}，已跌出前 "
                f"{hold_buffer} 名缓冲区，按规则换仓至排名第 1 的 {target}。")
    if action == "持有":
        rank = _rank(factor_row, target)
        return (f"{target} 当前动量排名第 {rank}，未跌出前 {hold_buffer} "
                "名缓冲区，继续持有。")
    if action == "开仓":
        v = factor_row.get(target)
        return (f"此前为空仓，{target} 动量排名第 1 且为正（{v:+.1%}），"
                "按规则开仓建仓。")
    if action == "清仓":
        return (f"{prev} 跌出缓冲区，且当前第 1 名动量为负（绝对动量过滤），"
                "按规则清仓转为空仓。")
    return "所有标的动量均不为正，继续空仓观望。"  # 空仓


def build_signal_message(date_str: str, action: str, prev: str, target: str,
                         factor_row: pd.Series, names: dict,
                         hold_buffer: int) -> tuple[str, str]:
    """收盘信号消息：(title, content)。换行用 \n（PushPlus txt 模板）。"""
    title = f"【量化信号】{date_str} 收盘信号"
    if action == "换仓":
        action_line = f"动作: 换仓 {prev} → {target}"
    elif action == "开仓":
        action_line = f"动作: 开仓 {target}"
    elif action == "清仓":
        action_line = f"动作: 清仓 {prev}"
    else:
        action_line = f"动作: {action}"  # 持有 / 空仓

    lines = [
        f"时间: {date_str}（数据截至今日收盘）",
        action_line,
        "",
        "持仓（明日开盘执行）:",
        *_holding_lines(target, factor_row, names),
        "",
        "动量排名 Top3:",
        *_top_lines(factor_row, names),
        "",
        f"说明: {_explain(action, prev, target, factor_row, hold_buffer)}",
    ]
    return title, "\n".join(lines)


def build_brief_message(now_str: str, data_date_str: str, target: str,
                        factor_row: pd.Series, names: dict,
                        hold_buffer: int, prev: str = "",
                        action: str = "") -> tuple[str, str]:
    """盘前播报消息：(title, content)。

    prev/action：昨晚信号的 prev_code 与动作（默认当日无调仓）。
    """
    title = f"【量化播报】{now_str.split(' ')[0]} 盘前"
    if action == "换仓":
        action_line = f"动作: 今日开盘需调仓: 卖出 {prev} 买入 {target}"
    elif action == "开仓":
        action_line = f"动作: 今日开盘需调仓: 买入 {target}"
    elif action == "清仓":
        action_line = f"动作: 今日开盘需调仓: 卖出 {prev}，转为空仓"
    else:
        action_line = ("动作: 持有（今日无调仓）" if target
                       else "动作: 空仓（今日无调仓）")

    # data_date_str "2026-07-28" → 显示为 "07-28"
    mmdd = data_date_str[5:] if len(data_date_str) >= 10 else data_date_str
    lines = [
        f"时间: {now_str}（基于 {mmdd} 收盘数据）",
        action_line,
        "",
        "今日持仓:",
        *_holding_lines(target, factor_row, names),
        "",
        f"说明: {_explain(action or ('持有' if target else '空仓'),
                          prev, target, factor_row, hold_buffer)}",
    ]
    return title, "\n".join(lines)
