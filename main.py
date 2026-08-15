"""轻量量化模型 —— 命令行入口。

命令语义见设计文档 5.1 / 5.7：
    python main.py update         增量更新数据（→ by_code → 宽表追加）
    python main.py update --force-refetch --source sina
                                  全量重拉换源（5.8：备份 + 确认 + 因子连续性检查）
    python main.py rebuild-wide   全量重建宽表缓存
    python main.py backtest       运行回测并输出绩效报告
    python main.py signal         每日信号：update → 校验 → 出信号 → 落盘
    python main.py brief          盘前播报：读缓存出"今日持仓"推微信（不下载数据）
    python main.py scan           参数敏感性扫描（N + 滑点网格）
    python main.py research1b     阶段1b 实验协议：投票集成矩阵 + 样本外验收
    python main.py research1c     阶段1c 实验协议：慢速双动量（长窗口+月度）

通用选项：
    --config PATH                 指定配置文件（默认 config/settings.yaml）
"""
from __future__ import annotations

import argparse
import sys

# Windows 控制台默认 GBK，统一为 UTF-8 避免中文输出乱码
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def cmd_update(config: str | None = None, since: str | None = None,
               force_refetch: bool = False, source: str | None = None,
               yes: bool = False) -> int:
    """增量更新数据 → 更新宽表缓存 → 数据校验。有 error 即熔断（退出码 1）。

    since（YYYYMMDD）：强制从该日期起重拉覆盖，用于修复历史数据。
    force_refetch + source：全量重拉换源（5.8，自动备份 + 手动确认 +
    因子连续性检查）；单独 --force-refetch 默认用配置源。
    """
    from data import loader, validate, wide
    from data.sources import get_source
    from settings import STORE_DIR, load_settings

    cfg = load_settings(config)
    codes = list(cfg["universe"].keys())

    if source and not force_refetch:
        print("结果: --source 必须与 --force-refetch 同时使用（换源禁止增量混拼）")
        return 1
    src = get_source(source or cfg.get("data_source"))

    backup_dir = None
    if force_refetch:
        backup_dir = _prepare_refetch(codes, src, yes)
        if backup_dir is None:
            return 1

    print(f"== 1/3 增量下载（数据源: {src.name}, adjust={src.adjust}）==")
    results, failures = loader.update_universe(STORE_DIR, codes,
                                               force_since=since, source=src)
    for code, r in results.items():
        tag = "缓存命中，零请求" if r.get("cached") else f"新增 {r['new_rows']}"
        print(f"  {code} {cfg['universe'][code]}: {r['rows']} 行 "
              f"（{tag}），最新 {r['last_date']}")
    for code, err in failures.items():
        print(f"  {code}: 下载失败 - {err}")

    print("== 2/3 宽表缓存 ==")
    if failures:
        print("  存在下载失败，跳过宽表更新（保持上次一致状态）")
    elif backup_dir is not None:
        print(f"  全量重拉后重建: {wide.rebuild_wide(STORE_DIR, codes)}")
    else:
        print(f"  {wide.update_wide(STORE_DIR, codes)}")

    print("== 3/3 数据校验 ==")
    calendar = None
    benchmark = cfg.get("benchmark", "510300")
    if benchmark in results or (not failures and benchmark in codes):
        calendar = loader.trade_calendar(STORE_DIR, benchmark)
    issues = validate.validate_universe(STORE_DIR, results.keys(), calendar,
                                        cfg.get("known_halts"))
    for level, msg in issues:
        print(f"  [{level.upper()}] {msg}")
    if not issues:
        print("  全部通过")

    if backup_dir is not None and not failures:
        _run_continuity_check(backup_dir, codes,
                              cfg["strategy"].get("lookback", 25))

    if failures or any(level == "error" for level, _ in issues):
        print("结果: 熔断（存在失败或校验错误）")
        return 1
    print("结果: 正常")
    return 0


def _prepare_refetch(codes: list[str], src, yes: bool):
    """全量重拉前置（5.8）：显式提示覆盖风险 + 确认 + 自动备份 + 删旧文件。

    返回备份目录；用户取消或无 TTY 中止时返回 None。
    """
    import shutil
    from datetime import datetime

    from data.loader import HISTORY_YEARS
    from data.paths import by_code_dir, by_code_path, read_parquet_meta
    from settings import STORE_DIR

    codes = [str(c) for c in codes]
    existing = [by_code_path(STORE_DIR, c) for c in codes
                if by_code_path(STORE_DIR, c).exists()]
    old = read_parquet_meta(existing[0]) if existing \
        else {"source": "（无存量数据）", "adjust": "-"}
    print(f"!! 全量重拉：将覆盖 {len(existing)} 个标的的 {HISTORY_YEARS} 年数据、"
          f"来源从 {old['source']} 变为 {src.name}"
          f"（adjust: {old['adjust']} → {src.adjust}）")
    if not yes:
        if not sys.stdin.isatty():
            print("无 TTY 环境（cron/计划任务）默认中止；"
                  "无人值守运行请显式加 --yes")
            return None
        try:
            answer = input("确认覆盖？[y/N] ")
        except EOFError:
            # Git Bash 重定向下 isatty 可能误判，EOF 同样按无 TTY 中止
            print("无法读取确认输入，默认中止；无人值守请显式加 --yes")
            return None
        if answer.strip().lower() != "y":
            print("已取消")
            return None

    backup_dir = STORE_DIR / "backup" / datetime.now().strftime("%Y%m%d_%H%M%S")
    if by_code_dir(STORE_DIR).exists():
        shutil.copytree(by_code_dir(STORE_DIR), backup_dir)
        print(f"已备份旧数据到 {backup_dir}")
    for p in existing:
        p.unlink()
    return backup_dir


def _run_continuity_check(backup_dir, codes: list[str], lookback: int) -> None:
    """重拉后因子连续性检查（5.8）：新数据 vs 备份的动量因子对拍。"""
    import pandas as pd

    from data.continuity import factor_continuity_report
    from data.paths import by_code_path
    from settings import STORE_DIR

    print("== 因子连续性检查 ==")
    codes = [str(c) for c in codes]
    old = {c: pd.read_parquet(backup_dir / f"{c}.parquet")
           for c in codes if (backup_dir / f"{c}.parquet").exists()}
    new = {c: pd.read_parquet(by_code_path(STORE_DIR, c)) for c in codes
           if by_code_path(STORE_DIR, c).exists()}
    text, flagged = factor_continuity_report(old, new, lookback=lookback)
    print(text)
    if flagged:
        print(f"  [WARNING] 以下标的因子偏差超阈值: {', '.join(flagged)}"
              "（分红除权日附近可能合理，请人工核对）")


def cmd_rebuild_wide(config: str | None = None) -> int:
    """全量重建宽表缓存（设计文档 5.1 的四个明确场景）。"""
    from data import wide
    from settings import STORE_DIR, load_settings

    cfg = load_settings(config)
    codes = list(cfg["universe"].keys())
    result = wide.rebuild_wide(STORE_DIR, codes)
    print(f"宽表重建完成: {result['shape_close'][0]} 个交易日 x "
          f"{result['shape_close'][1]} 只标的")
    return 0


def cmd_backtest(config: str | None = None) -> int:
    """回测 + 绩效报告（指标对比表 + 净值/回撤图）。"""
    import factors.momentum  # noqa: F401  触发因子注册
    from backtest.engine import run_backtest
    from data import wide
    from factors.base import get_factor
    from settings import STORE_DIR, load_settings

    cfg = load_settings(config)
    codes = list(cfg["universe"].keys())
    problems = wide.check_freshness(STORE_DIR, codes)
    if problems:
        for p in problems:
            print(f"  [ERROR] {p}")
        return 1

    close = wide.load_wide(STORE_DIR, "close")
    open_ = wide.load_wide(STORE_DIR, "open")
    strat = cfg["strategy"]
    factor_fn = get_factor(strat["factor"])
    fv = factor_fn(close, lookback=strat["lookback"])

    bt = cfg["backtest"]
    res = run_backtest(close, open_, fv,
                       top_n=strat["top_n"],
                       hold_buffer=strat["hold_buffer"],
                       abs_momentum_filter=strat["abs_momentum_filter"],
                       initial_cash=bt["initial_cash"],
                       commission=bt["commission"],
                       slippage=bt["slippage"],
                       start=bt["start"])

    # 基准：沪深300ETF 买入持有，与策略同一区间归一化
    bench_code = str(cfg["benchmark"])
    bench = close[bench_code].loc[res.nav.index].ffill()
    bench_nav = bench / bench.iloc[0]

    from report.metrics import compute_metrics, format_comparison
    from report.plot import plot_report
    from settings import ROOT

    m_strategy = compute_metrics(res.nav, res.trades, bt["initial_cash"])
    m_bench = compute_metrics(bench_nav)
    print(f"回测区间: {res.nav.index[0].date()} ~ {res.nav.index[-1].date()}")
    print(format_comparison([
        ("策略", m_strategy),
        (f"基准({cfg['universe'][bench_code]})", m_bench),
    ]))

    out = plot_report(res.nav, bench_nav,
                      ROOT / "report" / "output" / "backtest.png",
                      bench_label=f"基准({bench_code})")
    holding = res.positions.iloc[-1]
    print(f"\n当前持仓: {holding or '空仓'}"
          + (f"（{cfg['universe'][holding]}）" if holding else ""))
    print(f"净值/回撤图: {out}")
    return 0


def cmd_signal(config: str | None = None) -> int:
    """每日信号：下载 → 校验 → 出信号 → 落盘。失败熔断（退出码非零）。"""
    from live.signal import run_signal
    return run_signal(config)


def cmd_brief(config: str | None = None) -> int:
    """盘前播报：读缓存出"今日持仓"推微信（不下载数据）。"""
    from live.brief import run_brief
    return run_brief(config)


def cmd_scan(config: str | None = None) -> int:
    """参数敏感性扫描（W3）：N 网格 + 滑点网格 → 表格 + 净值叠加图。"""
    from data import wide
    from report.scan import format_scan_table, plot_scan, run_param_scan
    from settings import ROOT, STORE_DIR, load_settings

    cfg = load_settings(config)
    codes = list(cfg["universe"].keys())
    problems = wide.check_freshness(STORE_DIR, codes)
    if problems:
        for p in problems:
            print(f"  [ERROR] {p}")
        return 1

    close = wide.load_wide(STORE_DIR, "close")
    open_ = wide.load_wide(STORE_DIR, "open")
    print("参数敏感性扫描（每组一次完整回测）...")
    df = run_param_scan(cfg, close, open_)
    print(format_scan_table(df))

    out = plot_scan(df.attrs["navs"], ROOT / "report" / "output" / "scan.png")
    print(f"\n净值对比图: {out}")

    # 基线结论：N 组夏普极值 + 滑点从 0.05% 到 0.2% 的年化收益变化幅度
    n_rows = df[df["label"].str.startswith("N=")]
    s_rows = df[df["label"].str.startswith("滑点=")]
    slip_delta = (s_rows["年化收益"].iloc[-1] - s_rows["年化收益"].iloc[0]) * 100
    print(f"基线结论: N 组夏普 {n_rows['夏普'].min():.2f} ~ "
          f"{n_rows['夏普'].max():.2f}；滑点 0.05%→0.20% 年化收益变化 "
          f"{slip_delta:+.1f} 个百分点")
    return 0


def cmd_research1b(config: str | None = None) -> int:
    """阶段 1b 实验协议（设计文档 7.3，v1.6 标准）：扫描矩阵 A-D + 选优 + 样本外验收。

    样本内 2021-07~2024-12 只允许看这段调方案；选优规则预先写死：
    B/C/D 中满足「夏普 > 基线A - 0.1 且 成本拖累 < 4%/年」者取夏普最高。
    无达标者按协议停止，不跑样本外。研究命令，不改任何配置/策略默认值。
    """
    import factors.momentum  # noqa: F401  触发因子注册
    import pandas as pd

    from backtest.engine import run_backtest
    from data import wide
    from factors.base import get_factor
    from model.ensemble import VOTE_WINDOWS, ensemble_signals
    from report.metrics import compute_metrics, format_comparison
    from report.scan import format_scan_table
    from settings import STORE_DIR, load_settings

    IN_SAMPLE = ("2021-07-01", "2024-12-31")
    OUT_SAMPLE = ("2025-01-01", "2026-07-31")
    DRAG_LIMIT = 0.04       # 成本拖累 < 4%/年 = 年换手 × (佣金+滑点)（v1.6）
    SHARPE_SLACK = 0.1      # 选优约束：夏普 > 基线 A - 0.1

    cfg = load_settings(config)
    codes = list(cfg["universe"].keys())
    problems = wide.check_freshness(STORE_DIR, codes)
    if problems:
        for p in problems:
            print(f"  [ERROR] {p}")
        return 1

    close = wide.load_wide(STORE_DIR, "close")
    open_ = wide.load_wide(STORE_DIR, "open")
    strat, bt = cfg["strategy"], cfg["backtest"]
    bench_code = str(cfg["benchmark"])
    factor_fn = get_factor(strat["factor"])
    fvs = {n: factor_fn(close, lookback=n) for n in VOTE_WINDOWS}

    def _run(kind: str, hold_buffer: int, weekly: bool,
             start: str, end: str):
        """kind: single=基线单窗口 / vote=投票集成。区间 [start, end]。"""
        cs, os_ = close.loc[start:end], open_.loc[start:end]
        common = dict(top_n=strat["top_n"], hold_buffer=hold_buffer,
                      abs_momentum_filter=strat["abs_momentum_filter"],
                      initial_cash=bt["initial_cash"],
                      commission=bt["commission"], slippage=bt["slippage"])
        if kind == "single":
            return run_backtest(cs, os_, fvs[strat["lookback"]], **common)
        signals = ensemble_signals(fvs, weekly=weekly,
                                   **{k: common[k] for k in
                                      ("top_n", "hold_buffer",
                                       "abs_momentum_filter")})
        return run_backtest(cs, os_, **common, signal_series=signals)

    # 扫描矩阵（契约 7.3）：A 基线 / B 投票每日 / C 投票每周 / D 投票+buffer=5
    matrix = [
        ("A 基线N=25", "single", strat["hold_buffer"], False),
        ("B 投票每日", "vote", strat["hold_buffer"], False),
        ("C 投票每周", "vote", strat["hold_buffer"], True),
        ("D 投票buf=5", "vote", 5, False),
    ]
    print(f"== 样本内扫描矩阵（{IN_SAMPLE[0]} ~ {IN_SAMPLE[1]}）==")
    rows, schemes = [], {}
    for label, kind, hb, weekly in matrix:
        res = _run(kind, hb, weekly, *IN_SAMPLE)
        m = compute_metrics(res.nav, res.trades, bt["initial_cash"])
        rows.append({"label": label, "年化收益": m["年化收益"],
                     "夏普": m["夏普"], "最大回撤": m["最大回撤"],
                     "卡玛": m["卡玛"], "年换手率": m.get("年换手率", 0.0),
                     "交易成本": m.get("交易成本", 0.0)})
        schemes[label] = (kind, hb, weekly)
    df = pd.DataFrame(rows)
    print(format_scan_table(df))

    # 选优（预先写死，v1.6）：B/C/D 中达标者取夏普最高；无达标者协议停止
    cost_rate = bt["commission"] + bt["slippage"]  # 单边成本率
    drag = lambda r: r["年换手率"] * cost_rate     # 成本拖累/年
    base, cands = rows[0], rows[1:]
    qualified = [r for r in cands
                 if r["夏普"] > base["夏普"] - SHARPE_SLACK
                 and drag(r) < DRAG_LIMIT]
    print(f"\n选优规则: B/C/D 中「夏普 > A-0.1（{base['夏普'] - SHARPE_SLACK:.2f}）"
          f"且 成本拖累 < 4%/年」者取夏普最高")
    for r in cands:
        ok = "✓" if r in qualified else "✗"
        print(f"  [{ok}] {r['label']}: 夏普 {r['夏普']:.2f}, "
              f"年换手 {r['年换手率']:.2%}, 成本拖累 {drag(r):.2%}/年")
    if not qualified:
        print("样本内无达标方案，按协议停止，不跑样本外")
        return 0
    best = max(qualified, key=lambda r: r["夏普"])
    print(f"冻结方案: {best['label']}")

    # 样本外验收（方案冻结后只跑一次；标准预先写死，不过线 = 策略不成立）
    print(f"\n== 样本外验收（{OUT_SAMPLE[0]} ~ {OUT_SAMPLE[1]}）==")
    kind, hb, weekly = schemes[best["label"]]
    res = _run(kind, hb, weekly, *OUT_SAMPLE)
    m_strategy = compute_metrics(res.nav, res.trades, bt["initial_cash"])
    bench = close[bench_code].loc[OUT_SAMPLE[0]:OUT_SAMPLE[1]].ffill()
    m_bench = compute_metrics(bench / bench.iloc[0])
    print(format_comparison([
        (f"策略({best['label']})", m_strategy),
        (f"基准({cfg['universe'][bench_code]})", m_bench),
    ]))

    checks = [
        ("扣费净夏普 > 基准", m_strategy["夏普"], m_bench["夏普"],
         m_strategy["夏普"] > m_bench["夏普"], "{:.2f}"),
        ("最大回撤 < 基准", m_strategy["最大回撤"], m_bench["最大回撤"],
         m_strategy["最大回撤"] > m_bench["最大回撤"], "{:.2%}"),
        ("成本拖累 < 4%/年",
         m_strategy.get("年换手率", 0.0) * cost_rate, DRAG_LIMIT,
         m_strategy.get("年换手率", 0.0) * cost_rate < DRAG_LIMIT, "{:.2%}"),
    ]
    print("验收判定（预先写死标准）:")
    for name, v, ref, ok, fmt in checks:
        print(f"  [{'✓' if ok else '✗'}] {name}: "
              f"{fmt.format(v)}（对照 {fmt.format(ref)}）")
    passed = all(ok for _, _, _, ok, _ in checks)
    verdict = "达标" if passed else \
        "不达标（按协议接受策略不成立，禁止继续调参再试）"
    print(f"总体: {verdict}")
    return 0 if passed else 1


def cmd_research1c(config: str | None = None) -> int:
    """阶段 1c 实验协议（设计文档 7.4）：慢速双动量（长窗口 + 月度调仓）。

    单窗口策略（无投票）：E=N=120 月度、F=N=120 月度+buffer=3、G=N=250 月度，
    均带绝对动量过滤。样本内选优 = 夏普最高且成本拖累 < 4%/年
    （成本拖累 = 年换手率 × (佣金+滑点)）；样本外冻结跑一次，三条验收。
    研究命令，现行每日信号策略（A：N=25）不变。
    """
    import factors.momentum  # noqa: F401  触发因子注册
    import pandas as pd

    from backtest.engine import run_backtest
    from data import wide
    from factors.base import get_factor
    from model.ensemble import ensemble_signals
    from report.metrics import compute_metrics, format_comparison
    from report.scan import format_scan_table
    from settings import STORE_DIR, load_settings

    IN_SAMPLE = ("2021-07-01", "2024-12-31")
    OUT_SAMPLE = ("2025-01-01", "2026-07-31")
    DRAG_LIMIT = 0.04       # 成本拖累 < 4%/年

    cfg = load_settings(config)
    codes = list(cfg["universe"].keys())
    problems = wide.check_freshness(STORE_DIR, codes)
    if problems:
        for p in problems:
            print(f"  [ERROR] {p}")
        return 1

    close = wide.load_wide(STORE_DIR, "close")
    open_ = wide.load_wide(STORE_DIR, "open")
    strat, bt = cfg["strategy"], cfg["backtest"]
    bench_code = str(cfg["benchmark"])
    factor_fn = get_factor(strat["factor"])
    cost_rate = bt["commission"] + bt["slippage"]

    # 扫描矩阵（契约 7.4）：(label, 窗口 N, hold_buffer)
    # E/G 无滞回 → hold_buffer=1（只留第 1 名）；F 带 hold_buffer=3 滞回
    matrix = [("E N=120月度", 120, 1),
              ("F N=120月度buf=3", 120, 3),
              ("G N=250月度", 250, 1)]

    def _run(lookback: int, hold_buffer: int, start: str, end: str):
        fvs = {lookback: factor_fn(close, lookback=lookback)}
        signals = ensemble_signals(
            fvs, top_n=strat["top_n"], hold_buffer=hold_buffer,
            abs_momentum_filter=strat["abs_momentum_filter"],
            rebalance="monthly")
        return run_backtest(close.loc[start:end], open_.loc[start:end],
                            top_n=strat["top_n"], hold_buffer=hold_buffer,
                            abs_momentum_filter=strat["abs_momentum_filter"],
                            initial_cash=bt["initial_cash"],
                            commission=bt["commission"],
                            slippage=bt["slippage"],
                            signal_series=signals)

    print(f"== 样本内扫描矩阵（{IN_SAMPLE[0]} ~ {IN_SAMPLE[1]}）==")
    rows = []
    for label, n, hb in matrix:
        res = _run(n, hb, *IN_SAMPLE)
        m = compute_metrics(res.nav, res.trades, bt["initial_cash"])
        turnover = m.get("年换手率", 0.0)
        rows.append({"label": label, "年化收益": m["年化收益"],
                     "夏普": m["夏普"], "最大回撤": m["最大回撤"],
                     "卡玛": m["卡玛"], "年换手率": turnover,
                     "成本拖累": turnover * cost_rate,
                     "交易成本": m.get("交易成本", 0.0),
                     "_n": n, "_hb": hb})
    df = pd.DataFrame([{k: v for k, v in r.items()
                        if not k.startswith("_")} for r in rows])
    print(format_scan_table(df))

    # 选优（预先写死）：成本拖累 < 4%/年 者取样本内夏普最高
    qualified = [r for r in rows if r["成本拖累"] < DRAG_LIMIT]
    print(f"\n选优规则: E/F/G 中「成本拖累 < 4%/年」者取样本内夏普最高")
    for r in rows:
        ok = "✓" if r in qualified else "✗"
        print(f"  [{ok}] {r['label']}: 夏普 {r['夏普']:.2f}, "
              f"成本拖累 {r['成本拖累']:.2%}")
    if not qualified:
        print("样本内无达标方案，按协议停止，不跑样本外")
        return 0
    best = max(qualified, key=lambda r: r["夏普"])
    print(f"冻结方案: {best['label']}")

    # 样本外验收（方案冻结后只跑一次；标准预先写死，不过线 = 方向证伪）
    print(f"\n== 样本外验收（{OUT_SAMPLE[0]} ~ {OUT_SAMPLE[1]}）==")
    res = _run(best["_n"], best["_hb"], *OUT_SAMPLE)
    m_strategy = compute_metrics(res.nav, res.trades, bt["initial_cash"])
    bench = close[bench_code].loc[OUT_SAMPLE[0]:OUT_SAMPLE[1]].ffill()
    m_bench = compute_metrics(bench / bench.iloc[0])
    print(format_comparison([
        (f"策略({best['label']})", m_strategy),
        (f"基准({cfg['universe'][bench_code]})", m_bench),
    ]))

    drag = m_strategy.get("年换手率", 0.0) * cost_rate
    checks = [
        ("扣费净夏普 > 基准", m_strategy["夏普"], m_bench["夏普"],
         m_strategy["夏普"] > m_bench["夏普"], "{:.2f}"),
        ("最大回撤 < 基准", m_strategy["最大回撤"], m_bench["最大回撤"],
         m_strategy["最大回撤"] > m_bench["最大回撤"], "{:.2%}"),
        ("成本拖累 < 4%/年", drag, DRAG_LIMIT, drag < DRAG_LIMIT, "{:.2%}"),
    ]
    print("验收判定（预先写死标准）:")
    for name, v, ref, ok, fmt in checks:
        print(f"  [{'✓' if ok else '✗'}] {name}: "
              f"{fmt.format(v)}（对照 {fmt.format(ref)}）")
    passed = all(ok for _, _, _, ok, _ in checks)
    verdict = "达标" if passed else \
        "不达标（按协议：ETF 动量方向整体证伪，转向其他策略族另行立项）"
    print(f"总体: {verdict}")
    return 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="轻量量化模型")
    parser.add_argument("--config", default=None,
                        help="配置文件路径（默认 config/settings.yaml）")
    sub = parser.add_subparsers(dest="command", required=True)
    p_update = sub.add_parser("update", help="增量更新数据")
    p_update.add_argument("--since", default=None,
                          help="强制从该日期起重拉覆盖（YYYYMMDD），修复历史数据用")
    p_update.add_argument("--force-refetch", action="store_true",
                          help="全量重拉（自动备份+确认），换源必须走此流程")
    p_update.add_argument("--source", default=None,
                          help="全量重拉的数据源（须与 --force-refetch 同用）")
    p_update.add_argument("--yes", action="store_true",
                          help="跳过确认（无 TTY 无人值守场景必须显式给出）")
    sub.add_parser("rebuild-wide", help="全量重建宽表缓存")
    sub.add_parser("backtest", help="运行回测")
    sub.add_parser("signal", help="每日信号")
    sub.add_parser("brief", help="盘前播报（今日持仓，推微信）")
    sub.add_parser("scan", help="参数敏感性扫描（N + 滑点）")
    sub.add_parser("research1b", help="阶段1b：投票集成扫描矩阵 + 样本外验收")
    sub.add_parser("research1c", help="阶段1c：慢速双动量（长窗口+月度调仓）")
    args = parser.parse_args()

    handlers = {
        "update": lambda c: cmd_update(c, args.since, args.force_refetch,
                                       args.source, args.yes),
        "rebuild-wide": cmd_rebuild_wide,
        "backtest": cmd_backtest,
        "signal": cmd_signal,
        "brief": cmd_brief,
        "scan": cmd_scan,
        "research1b": cmd_research1b,
        "research1c": cmd_research1c,
    }
    return handlers[args.command](args.config)


if __name__ == "__main__":
    sys.exit(main())
