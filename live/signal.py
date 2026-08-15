"""每日信号（设计文档 5.7）。

流程：增量下载 → 宽表更新+新鲜度校验 → 数据校验 → 出信号 → 落盘。
熔断契约：任何一步失败 → notify(ERROR) + 非零退出码 + 绝不写 signals.csv。
信号计算与回测共用同一个 target_weights，保证回测/实盘逻辑一致。
signals.csv 是不可篡改的信号流水（只追加），也是"当前持仓"的账本。
"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

import factors.momentum  # noqa: F401  触发因子注册
from data import loader, validate, wide
from data.sources import get_source
from factors.base import get_factor
from live.alert import notify, push_pushplus
from live.message import build_signal_message
from model.rank import target_weights
from settings import ROOT, STORE_DIR, load_settings

SIGNALS_CSV = ROOT / "live" / "signals.csv"
# 5.8：新增 source 列记录信号来源；旧格式（无 source 列）流水仍可读取
CSV_HEADER = ["date", "prev_code", "target_code", "action", "source"]


def classify(prev: str | None, target: str) -> str:
    """动作分类：prev=昨日信号持仓（None/"" 为空仓），target=今日目标。"""
    prev = prev or ""
    if prev == target:
        return "持有" if target else "空仓"
    if not prev:
        return "开仓"
    if not target:
        return "清仓"
    return "换仓"


def last_signal_row(csv_path: Path = SIGNALS_CSV) -> dict | None:
    """读信号流水最后一行（账本）；无记录返回 None。"""
    if not csv_path.exists():
        return None
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows[-1] if rows else None


def last_position(csv_path: Path = SIGNALS_CSV) -> str | None:
    """从信号流水读最近一条目标持仓（账本）；无记录视为空仓。"""
    row = last_signal_row(csv_path)
    return (row["target_code"] or None) if row else None


def append_signal(date: str, prev: str, target: str, action: str,
                  csv_path: Path = SIGNALS_CSV, source: str = "eastmoney") -> bool:
    """追加信号行。与最后一行 (date, target) 完全相同则跳过（去重），
    避免 cron 在周末/假期/重复运行时堆积重复行。返回是否实际写入。"""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    if csv_path.exists():
        with open(csv_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        if rows and rows[-1]["date"] == date and rows[-1]["target_code"] == target:
            return False
    write_header = not csv_path.exists()
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if write_header:
            w.writerow(CSV_HEADER)
        # 旧格式流水（无 source 列）直接按新 header 续写：老行少一列，仍可读
        w.writerow([date, prev, target, action, source])
    return True


def run_signal(config_path: str | None = None) -> int:
    cfg = load_settings(config_path)
    codes = [str(c) for c in cfg["universe"].keys()]
    names = {str(k): v for k, v in cfg["universe"].items()}
    strat = cfg["strategy"]

    # 5.8：数据源一行配置切换；应急源（不复权）信号仅供观察
    src = get_source(cfg.get("data_source"))
    if src.emergency_only:
        notify("WARNING", f"应急数据源 {src.name}（adjust={src.adjust}），"
                          "信号仅供观察，不用于实际交易")

    # 1) 增量下载（逐标的回调，进度实时可见）
    def _on_result(code, info, err):
        if info:
            tag = "缓存命中，零请求" if info.get("cached") \
                else f"新增 {info['new_rows']}"
            notify("INFO", f"{code} {names[code]}: {info['rows']} 行"
                           f"（{tag}），最新 {info['last_date']}")
        else:
            notify("WARNING", f"{code} 本轮下载失败: {err}")

    results, failures = loader.update_universe(STORE_DIR, codes,
                                               on_result=_on_result, source=src)
    if failures:
        for code, err in failures.items():
            notify("ERROR", f"{code} 下载失败: {err}")
        notify("ERROR", "数据更新失败，熔断：不出信号")
        return 2

    # 2) 宽表更新 + 新鲜度校验
    try:
        info = wide.update_wide(STORE_DIR, codes)
        notify("INFO", f"宽表: {info}")
    except RuntimeError as e:
        notify("ERROR", f"宽表更新失败: {e}，熔断：不出信号")
        return 2
    problems = wide.check_freshness(STORE_DIR, codes)
    if problems:
        for p in problems:
            notify("ERROR", p)
        notify("ERROR", "宽表缓存过期，熔断：不出信号")
        return 2

    # 3) 数据校验
    bench = str(cfg.get("benchmark", "510300"))
    calendar = loader.trade_calendar(STORE_DIR, bench)
    issues = validate.validate_universe(STORE_DIR, codes, calendar,
                                        cfg.get("known_halts"))
    for level, msg in issues:
        notify(level.upper(), msg)
    if any(level == "error" for level, _ in issues):
        notify("ERROR", "数据校验未通过，熔断：不出信号")
        return 2

    # 4) 出信号（与回测同一个 target_weights）
    close = wide.load_wide(STORE_DIR, "close")
    last_date = close.index[-1]
    if (datetime.now() - last_date).days > 4:
        notify("WARNING", f"数据最新日期 {last_date.date()} 距今较久（假期或未更新）")
    fv = get_factor(strat["factor"])(close, lookback=strat["lookback"])
    factor_row = fv.iloc[-1]
    prev = last_position()
    target = target_weights(
        factor_row, held=prev, top_n=strat["top_n"],
        hold_buffer=strat["hold_buffer"],
        abs_momentum_filter=strat["abs_momentum_filter"])
    target_code = next(iter(target), "")
    action = classify(prev, target_code)

    # 5) 落盘 + 输出（每日信号结果推微信）
    date_str = last_date.strftime("%Y-%m-%d")
    written = append_signal(date_str, prev or "", target_code, action,
                            source=src.name)

    ranked = factor_row.dropna().sort_values(ascending=False)
    notify("INFO", "动量排名: " + ", ".join(
        f"{c} {v:+.1%}" for c, v in ranked.head(3).items()))
    top3 = ", ".join(f"{c} {v:+.1%}" for c, v in ranked.head(3).items())
    if target_code:
        msg = (f"{date_str} 目标持仓: {target_code} {names[target_code]} "
               f"100%（当前: {prev or '空仓'}）→ {action}")
    else:
        msg = f"{date_str} 目标持仓: 空仓（当前: {prev or '空仓'}）→ {action}"
    notify("INFO", msg + f"｜动量Top3: {top3}")
    # 结构化消息推微信（build_signal_message 大白话说明，见 live/message.py）
    title, content = build_signal_message(
        date_str, action, prev or "", target_code, factor_row, names,
        strat["hold_buffer"])
    push_pushplus(title, content)
    if not written:
        notify("INFO", "与上一条信号相同，signals.csv 未追加")
    return 0
