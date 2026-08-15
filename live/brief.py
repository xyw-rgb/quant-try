"""盘前播报（开盘前 9:07）：今日持仓 + 今日是否需要调仓，推微信。

不下载数据（开盘前没有新数据），直接读宽表缓存 close。
数据太旧（> STALE_DAYS 天）说明昨晚 signal 没跑成，播报不可信
→ notify ERROR 推送 + 退出码 2；推送失败 → 退出码 1
（盘前播报推送失败用户会完全感知不到，必须显式失败）。
"""
from __future__ import annotations

from datetime import datetime

import factors.momentum  # noqa: F401  触发因子注册
from data import wide
from factors.base import get_factor
from live.alert import notify, push_pushplus
from live.message import build_brief_message
from live.signal import last_signal_row
from settings import STORE_DIR, load_settings

STALE_DAYS = 4


def run_brief(config_path: str | None = None) -> int:
    cfg = load_settings(config_path)
    codes = [str(c) for c in cfg["universe"].keys()]
    names = {str(k): v for k, v in cfg["universe"].items()}
    strat = cfg["strategy"]

    # 1) 宽表新鲜度校验（与 signal/backtest 同一道闸门）
    problems = wide.check_freshness(STORE_DIR, codes)
    if problems:
        for p in problems:
            notify("ERROR", p)
        notify("ERROR", "宽表缓存过期，盘前播报中止")
        return 2

    # 2) 数据太旧 → 昨晚 signal 没跑成，播报不可信
    close = wide.load_wide(STORE_DIR, "close")
    last_date = close.index[-1]
    if (datetime.now() - last_date).days > STALE_DAYS:
        notify("ERROR", f"数据最新日期 {last_date.date()} 距今超过 "
                        f"{STALE_DAYS} 天，昨晚 signal 可能未运行，"
                        "播报不可信，中止")
        return 2

    # 3) 因子重算（配置参数）+ 持仓账本（signals.csv 最后一行）
    fv = get_factor(strat["factor"])(close, lookback=strat["lookback"])
    factor_row = fv.iloc[-1]
    row = last_signal_row() or {}
    target = row.get("target_code", "") or ""
    prev = row.get("prev_code", "") or ""
    action = row.get("action", "") or ""

    # 4) 推送（失败显式报错）
    title, content = build_brief_message(
        datetime.now().strftime("%Y-%m-%d %H:%M"),
        last_date.strftime("%Y-%m-%d"),
        target, factor_row, names, strat["hold_buffer"],
        prev=prev, action=action)
    if not push_pushplus(title, content):
        notify("ERROR", f"盘前播报推送失败（PushPlus 未配置或请求失败）: {title}")
        return 1
    notify("INFO", f"盘前播报已推送: {title}")
    return 0
