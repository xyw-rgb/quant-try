"""绩效图表（设计文档 5.6）：净值曲线（含基准）+ 回撤曲线，存本地 png。"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # 无界面环境出图

import matplotlib.pyplot as plt
import pandas as pd

# Windows 中文字体
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False


def plot_report(nav: pd.Series, benchmark_nav: pd.Series,
                out_path: str | Path, bench_label: str = "基准") -> Path:
    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(10, 7), sharex=True,
        gridspec_kw={"height_ratios": [2, 1]})

    ax1.plot(nav.index, nav, label="策略", lw=1.3)
    ax1.plot(benchmark_nav.index, benchmark_nav, label=bench_label,
             lw=1.0, alpha=0.8)
    ax1.set_ylabel("净值")
    ax1.legend()
    ax1.grid(alpha=0.3)

    for ax, series, color in ((ax2, nav, None),):
        dd = series / series.cummax() - 1
        ax2.fill_between(dd.index, dd, 0, alpha=0.4, label="策略回撤")
    bdd = benchmark_nav / benchmark_nav.cummax() - 1
    ax2.plot(bdd.index, bdd, lw=0.8, alpha=0.8, label=f"{bench_label}回撤")
    ax2.set_ylabel("回撤")
    ax2.legend()
    ax2.grid(alpha=0.3)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=120, bbox_inches="tight")
    plt.close(fig)
    return out_path
