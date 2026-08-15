"""绩效指标（设计文档 5.6）。

约定：年交易日 244；夏普按 rf=0 简化；年换手率 = 成交总额 / 初始本金 / 年数。
"""
from __future__ import annotations

import unicodedata

import numpy as np
import pandas as pd

TRADING_DAYS = 244


def _disp_width(s: str) -> int:
    """显示宽度：全角字符算 2（终端对齐用）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def _rjust(s: str, width: int) -> str:
    return " " * max(0, width - _disp_width(s)) + s


def max_drawdown(nav: pd.Series) -> tuple[float, pd.Timestamp, pd.Timestamp]:
    """返回 (最大回撤, 峰值日, 谷值日)。"""
    dd = nav / nav.cummax() - 1
    trough = dd.idxmin()
    peak = nav.loc[:trough].idxmax()
    return float(dd.min()), peak, trough


def compute_metrics(nav: pd.Series, trades: pd.DataFrame | None = None,
                    initial_cash: float = 1.0) -> dict:
    nav = nav.dropna()
    days = len(nav)
    rets = nav.pct_change().dropna()

    ann_ret = float(nav.iloc[-1] ** (TRADING_DAYS / days) - 1)
    ann_vol = float(rets.std() * np.sqrt(TRADING_DAYS))
    mdd, peak, trough = max_drawdown(nav)
    monthly = nav.resample("ME").last().pct_change().dropna()

    result = {
        "累计收益": float(nav.iloc[-1] - 1),
        "年化收益": ann_ret,
        "年化波动": ann_vol,
        "夏普": ann_ret / ann_vol if ann_vol > 0 else 0.0,
        "最大回撤": mdd,
        "回撤区间": f"{peak.date()} ~ {trough.date()}",
        "卡玛": ann_ret / abs(mdd) if mdd < 0 else 0.0,
        "月胜率": float((monthly > 0).mean()) if len(monthly) else np.nan,
    }
    if trades is not None and len(trades):
        years = days / TRADING_DAYS
        turnover_value = float((trades["price"] * trades["shares"]).sum())
        result["年换手率"] = turnover_value / initial_cash / years
        result["交易成本"] = float(trades["fee"].sum())
    return result


def format_comparison(named_metrics: list[tuple[str, dict]]) -> str:
    """多列对比表：[(名称, metrics), ...] → 对齐文本。"""
    pct_keys = {"累计收益", "年化收益", "年化波动", "最大回撤", "月胜率", "年换手率"}
    keys: list[str] = []
    for _, m in named_metrics:
        keys += [k for k in m if k not in keys]

    label_w = max(_disp_width(k) for k in keys + ["指标"]) + 4

    # 先格式化全部单元格，再按最长内容定列宽
    table: dict[str, list[str]] = {}
    max_cell_w = 0
    for name, m in named_metrics:
        cells = []
        for k in keys:
            v = m.get(k)
            if v is None:
                cell = "-"
            elif k in pct_keys:
                cell = f"{v:.2%}"
            elif k == "交易成本":
                cell = f"{v:,.0f}"
            elif isinstance(v, float):
                cell = f"{v:.2f}"
            else:
                cell = str(v)
            cells.append(cell)
            max_cell_w = max(max_cell_w, _disp_width(cell))
        table[name] = cells

    col_w = max(max_cell_w, *(_disp_width(n) for n, _ in named_metrics)) + 4
    header = "指标".ljust(label_w) + "".join(
        _rjust(n, col_w) for n, _ in named_metrics)
    lines = [header, "-" * (label_w + col_w * len(named_metrics))]
    for i, k in enumerate(keys):
        row = k + " " * (label_w - _disp_width(k))
        for name, _ in named_metrics:
            row += _rjust(table[name][i], col_w)
        lines.append(row)
    return "\n".join(lines)
