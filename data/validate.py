"""数据校验（设计文档 5.2）。

akshare 免费数据存在缺失、复权错误等问题，没有校验的回测结论不可信。
级别约定：error = 熔断（不出信号），warn = 告警。
"""
from __future__ import annotations

import pandas as pd

from data.paths import by_code_path

# ETF 涨跌停 10%/20%，单日 |涨跌幅| 超过此阈值基本可判定为复权错误
MAX_ABS_PCT = 0.21

Issue = tuple[str, str]  # (level, message)，level ∈ {"error", "warn"}


def validate_symbol(df: pd.DataFrame, code: str = "",
                    calendar: pd.DatetimeIndex | None = None,
                    escalate_missing: bool = True,
                    known_halts: list | None = None) -> list[Issue]:
    """校验单标的日线数据。返回问题列表，空 = 通过。"""
    issues: list[Issue] = []
    if df.empty:
        return [("error", f"{code}: 无数据")]

    if df["close"].isna().any():
        n = df["close"].isna().sum()
        issues.append(("error", f"{code}: 收盘价存在 {n} 个缺失"))
    if (df["high"] < df["low"]).any():
        issues.append(("error", f"{code}: 存在 high < low 异常"))
    if (df["close"] <= 0).any():
        issues.append(("error", f"{code}: 收盘价非正"))
    if df["date"].duplicated().any():
        issues.append(("error", f"{code}: 存在重复日期"))
    if not df["date"].is_monotonic_increasing:
        issues.append(("error", f"{code}: 日期非单调递增"))

    ret = df.set_index("date")["close"].pct_change().abs()
    bad = ret[ret > MAX_ABS_PCT]
    if not bad.empty:
        days = ", ".join(d.strftime("%Y-%m-%d") for d in bad.index[:5])
        issues.append(("error",
                       f"{code}: {len(bad)} 日涨跌幅超 {MAX_ABS_PCT:.0%}（疑似复权错误）: {days}"))

    if calendar is not None and not df.empty:
        cal = calendar[(calendar >= df["date"].min()) & (calendar <= df["date"].max())]
        missing = cal.difference(df["date"])
        if known_halts:
            missing = missing.difference(pd.DatetimeIndex(list(known_halts)))
        if len(missing):
            level = "error" if escalate_missing else "warn"
            days = ", ".join(d.strftime("%Y-%m-%d") for d in missing[:5])
            issues.append((level, f"{code}: 缺少 {len(missing)} 个交易日数据: {days}"))

    return issues


def validate_universe(store_dir, codes: list[str],
                      calendar: pd.DatetimeIndex | None = None,
                      known_halts: dict | None = None) -> list[Issue]:
    """校验全部标的。标的池小（<20）时缺交易日升级为熔断（设计文档 5.2）。

    known_halts: {code: [日期字符串,...]} 已核实的合理停牌白名单（须有据可查）。
    """
    known_halts = known_halts or {}
    escalate = len(codes) < 20
    issues: list[Issue] = []
    for code in codes:
        code = str(code)
        path = by_code_path(store_dir, code)
        if not path.exists():
            issues.append(("error", f"{code}: 数据文件不存在"))
            continue
        df = pd.read_parquet(path)
        issues.extend(validate_symbol(df, code, calendar, escalate,
                                      known_halts.get(code)))
    return issues
