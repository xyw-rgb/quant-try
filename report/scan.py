"""参数敏感性扫描（W3）：动量窗口 N 与滑点假设的稳健性检验。

回答两个问题：
  1. lookback N 变动时策略是否稳健（N 动一下就崩 → 回测收益是运气）
  2. 滑点假设变动时策略是否存活（年换手率高，对成本敏感）

严格复用现有组件：factors.base.get_factor / backtest.engine.run_backtest /
report.metrics.compute_metrics，不改任何现有行为。
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # 无界面环境出图

import matplotlib.pyplot as plt
import pandas as pd

import report.plot as _plot  # noqa: F401  复用其中文字体 rcParams 设置
from backtest.engine import run_backtest
from factors.base import get_factor
from report.metrics import _disp_width, _rjust, compute_metrics

LOOKBACK_GRID = [10, 20, 25, 30]            # 动量窗口 N 网格
SLIPPAGE_GRID = [0.0005, 0.001, 0.002]      # 滑点假设网格
SCAN_COLUMNS = ["label", "年化收益", "夏普", "最大回撤", "卡玛",
                "年换手率", "交易成本"]


def run_param_scan(cfg: dict, close: pd.DataFrame,
                   open_: pd.DataFrame) -> pd.DataFrame:
    """扫描两组网格并合并结果：每个参数组合跑一次完整回测，输出一行。

    ① lookback 网格（其余参数用配置值）；② slippage 网格（其余用配置值）。
    基线组合（= 配置值）label 加 * 标注。
    各组合净值序列存于返回 DataFrame 的 attrs["navs"]（画图用）。
    """
    import factors.momentum  # noqa: F401  触发因子注册

    strat = cfg["strategy"]
    bt = cfg["backtest"]
    factor_fn = get_factor(strat["factor"])
    base_n, base_slip = strat["lookback"], bt["slippage"]

    combos = []  # (label, lookback, slippage)
    for n in LOOKBACK_GRID:
        combos.append((f"N={n}" + ("*" if n == base_n else ""), n, base_slip))
    for s in SLIPPAGE_GRID:
        combos.append((f"滑点={s:.2%}" + ("*" if s == base_slip else ""),
                       base_n, s))

    rows, navs = [], {}
    for label, n, slip in combos:
        fv = factor_fn(close, lookback=n)
        res = run_backtest(close, open_, fv,
                           top_n=strat["top_n"],
                           hold_buffer=strat["hold_buffer"],
                           abs_momentum_filter=strat["abs_momentum_filter"],
                           initial_cash=bt["initial_cash"],
                           commission=bt["commission"],
                           slippage=slip,
                           start=bt["start"])
        m = compute_metrics(res.nav, res.trades, bt["initial_cash"])
        rows.append({"label": label, "年化收益": m["年化收益"], "夏普": m["夏普"],
                     "最大回撤": m["最大回撤"], "卡玛": m["卡玛"],
                     "年换手率": m["年换手率"], "交易成本": m["交易成本"]})
        navs[label] = res.nav

    df = pd.DataFrame(rows, columns=SCAN_COLUMNS)
    df.attrs["navs"] = navs
    return df


def format_scan_table(df: pd.DataFrame) -> str:
    """一行一个参数组合的扫描结果表（百分比列格式化，全角字符对齐）。"""
    pct_cols = {"年化收益", "最大回撤", "年换手率", "成本拖累"}
    formatted = []
    for _, row in df.iterrows():
        cells = {}
        for col in df.columns:
            v = row[col]
            if col == "label":
                cells[col] = str(v)
            elif col in pct_cols:
                cells[col] = f"{v:.2%}"
            elif col == "交易成本":
                cells[col] = f"{v:,.0f}"
            else:
                cells[col] = f"{v:.2f}"
        formatted.append(cells)

    pad = 3
    widths = {col: max([_disp_width(col)]
                       + [_disp_width(c[col]) for c in formatted]) + pad
              for col in df.columns}

    def _cell(s: str, col: str) -> str:
        # label 列左对齐，数值列右对齐
        return (s + " " * max(0, widths[col] - _disp_width(s))) \
            if col == "label" else _rjust(s, widths[col])

    lines = ["".join(_cell(col, col) for col in df.columns),
             "-" * sum(widths.values())]
    for cells in formatted:
        lines.append("".join(_cell(cells[col], col) for col in df.columns))
    return "\n".join(lines)


def plot_scan(results_nav: dict[str, pd.Series], out_path) -> Path:
    """各 N 的净值曲线叠加在一张图（滑点组不画，避免图太杂），存 png。"""
    fig, ax = plt.subplots(figsize=(10, 5))
    for label, nav in results_nav.items():
        if not label.startswith("N="):
            continue
        ax.plot(nav.index, nav, label=label, lw=1.2)
    ax.set_ylabel("净值")
    ax.set_title("动量窗口 N 敏感性：净值曲线")
    ax.legend()
    ax.grid(alpha=0.3)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=120, bbox_inches="tight")
    plt.close(fig)
    return out_path
