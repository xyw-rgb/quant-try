"""复盘追问分析（复盘报告的四个遗留问题）：

Q1 防御性叙事检验：逐自然年度拆分——2022 熊市/2023 震荡市有没有显著少跌？
Q2 成本敏感性：滑点 0.1%/0.05%/0.02% 下 1c-G 的样本外表现
Q3 池子与 regime：1c-G 的月度收益分布——最大单月亏损、亏损月是否集中在某 regime
"""
import factors.momentum  # noqa: F401  触发因子注册
import pandas as pd

from backtest.engine import run_backtest
from data import wide
from factors.base import get_factor
from model.ensemble import ensemble_signals
from report.metrics import compute_metrics
from settings import STORE_DIR, load_settings

cfg = load_settings()
codes = list(cfg["universe"].keys())
close = wide.load_wide(STORE_DIR, "close")
open_ = wide.load_wide(STORE_DIR, "open")
strat, bt = cfg["strategy"], cfg["backtest"]
bench_code = str(cfg["benchmark"])
factor_fn = get_factor("momentum")

fvs = {n: factor_fn(close, lookback=n) for n in (10, 20, 25)}
fv250 = factor_fn(close, lookback=250)
COMMON = dict(top_n=1, abs_momentum_filter=True,
              initial_cash=bt["initial_cash"],
              commission=bt["commission"], slippage=bt["slippage"])

sig_D = ensemble_signals(fvs, hold_buffer=5, **{k: COMMON[k] for k in
                         ("top_n", "abs_momentum_filter")})
sig_G = ensemble_signals({250: fv250}, hold_buffer=1, rebalance="monthly",
                         **{k: COMMON[k] for k in ("top_n", "abs_momentum_filter")})

STRATEGIES = {
    "A 基线N=25": lambda cs, os_: run_backtest(cs, os_, fvs[25], hold_buffer=3, **COMMON),
    "D 投票buf=5": lambda cs, os_: run_backtest(cs, os_, signal_series=sig_D, hold_buffer=5, **COMMON),
    "G N=250月度": lambda cs, os_: run_backtest(cs, os_, signal_series=sig_G, hold_buffer=1, **COMMON),
}

# ---------- Q1：年度拆分 ----------
print("=" * 72)
print("Q1 防御性叙事检验：逐自然年度 收益/回撤（策略 vs 基准）")
print("=" * 72)
for year in ["2022", "2023", "2024", "2025", "2026"]:
    cs, os_ = close.loc[year], open_.loc[year]
    if len(cs) < 20:
        continue
    bench = cs[bench_code].ffill()
    mb = compute_metrics(bench / bench.iloc[0])
    print(f"\n--- {year}（基准: 收益 {mb['累计收益']:+.2%}, 回撤 {mb['最大回撤']:.2%}）---")
    for name, fn in STRATEGIES.items():
        res = fn(cs, os_)
        m = compute_metrics(res.nav, res.trades, bt["initial_cash"])
        beat = "✓少跌" if m["最大回撤"] > mb["最大回撤"] else "✗"
        print(f"  {name:<14} 收益 {m['累计收益']:+7.2%}  回撤 {m['最大回撤']:6.2%}  "
              f"夏普 {m['夏普']:5.2f}  防御检验 {beat}")

# ---------- Q2：成本敏感性 ----------
print()
print("=" * 72)
print("Q2 成本敏感性：G（N=250 月度）不同滑点的样本外表现（佣金万1不变）")
print("=" * 72)
OOS = ("2025-01-01", "2026-07-31")
cs, os_ = close.loc[OOS[0]:OOS[1]], open_.loc[OOS[0]:OOS[1]]
bench = cs[bench_code].ffill()
mb = compute_metrics(bench / bench.iloc[0])
print(f"基准: 夏普 {mb['夏普']:.2f}, 回撤 {mb['最大回撤']:.2%}\n")
for slip in (0.001, 0.0005, 0.0002):
    res = run_backtest(cs, os_, signal_series=sig_G, hold_buffer=1,
                       **{**COMMON, "slippage": slip})
    m = compute_metrics(res.nav, res.trades, bt["initial_cash"])
    drag = m.get("年换手率", 0) * (bt["commission"] + slip)
    s_ok = "✓" if m["夏普"] > mb["夏普"] else "✗"
    d_ok = "✓" if m["最大回撤"] > mb["最大回撤"] else "✗"
    print(f"滑点 {slip:.2%}: 年化 {m['年化收益']:+.2%}  夏普 {m['夏普']:.2f} {s_ok}  "
          f"回撤 {m['最大回撤']:.2%} {d_ok}  拖累 {drag:.2%}/年")

# ---------- Q3：月度收益分布 ----------
print()
print("=" * 72)
print("Q3 池子与 regime：G 全期月度收益分布（最差 8 个月）")
print("=" * 72)
res = run_backtest(close, open_, signal_series=sig_G, hold_buffer=1, **COMMON)
monthly = res.nav.resample("ME").last().pct_change().dropna()
bmonthly = close[bench_code].ffill().reindex(res.nav.index)
bmonthly = bmonthly.resample("ME").last().pct_change().dropna()
cmp = pd.DataFrame({"策略": monthly, "基准": bmonthly}).dropna()
print(f"月度胜率: 策略 {(cmp['策略'] > 0).mean():.1%}，基准 {(cmp['基准'] > 0).mean():.1%}")
print(f"策略最差单月: {cmp['策略'].min():.2%}（{cmp['策略'].idxmin():%Y-%m}）")
print(f"基准最差单月: {cmp['基准'].min():.2%}（{cmp['基准'].idxmin():%Y-%m}）")
print("\n策略最差 8 个月（对照基准同月）:")
worst = cmp.nsmallest(8, "策略")
for dt, row in worst.iterrows():
    print(f"  {dt:%Y-%m}: 策略 {row['策略']:+7.2%}   基准 {row['基准']:+7.2%}")
