"""数据下载与 by_code 权威源维护（设计文档 5.1 + 5.8 多源数据层）。

数据源经 data.sources 注册表一行配置切换（settings.yaml 的 data_source），
loader 不直接依赖具体接口；三层保护（间隔/缓存/上限）在 loader 层，
对所有源统一生效：
  1. 请求间隔：每次 HTTP 请求前强制 ≥ MIN_REQUEST_INTERVAL 秒（硬下限）
  2. 缓存优先：本地数据已覆盖到最近交易日则零请求，直接复用
  3. 单日上限：请求计数跨进程持久化，超限即熔断，防止重试风暴升级封禁

熔断原则：下载失败/超限 → 抛错由上层熔断退出，绝不用旧数据冒充新数据。
单标的失败不阻塞其他标的，失败体现在返回的 failures 中。
by_code 是权威源：写入时用 parquet metadata 盖章 source/adjust（5.8），
配置源与存量数据 adjust 不一致时拒绝增量更新（走全量重拉流程）。
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from data.paths import (by_code_path, read_parquet_meta, request_state_path,
                        write_by_code)
from data.sources import get_source

HISTORY_YEARS = 5
RETRY = 3

MIN_REQUEST_INTERVAL = 1.0   # 保护层 1：请求间隔硬下限（秒）
DAILY_REQUEST_LIMIT = 60     # 保护层 3：单日请求上限（防重试风暴）


class RateLimiter:
    """请求间隔 + 单日上限。计数落盘，跨进程生效。"""

    def __init__(self, state_path, min_interval: float = MIN_REQUEST_INTERVAL,
                 daily_limit: int = DAILY_REQUEST_LIMIT):
        self.state_path = Path(state_path)
        self.min_interval = min_interval
        self.daily_limit = daily_limit
        self._last = 0.0
        self._state = {"date": "", "count": 0}
        try:
            if self.state_path.exists():
                self._state = json.loads(
                    self.state_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass  # 状态文件损坏则重置，不阻塞

    def acquire(self) -> None:
        """每次 HTTP 请求前调用；超单日上限直接抛错（熔断）。"""
        today = date.today().isoformat()
        if self._state.get("date") != today:
            self._state = {"date": today, "count": 0}
        if self._state["count"] >= self.daily_limit:
            raise RuntimeError(
                f"已达单日请求上限（{self.daily_limit} 次），今天不再请求")
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        self._state["count"] += 1
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self._state), encoding="utf-8")


def _is_fresh(last: pd.Timestamp, now: datetime) -> bool:
    """保护层 2：本地数据是否已是最新（缓存优先）。

    只有"今天不是交易日"时才可能 fresh（本地覆盖最近交易日即可）。
    交易日当天一律不 fresh：盘中 bar 不完整；且本地当日 bar 可能是盘中
    拉取的（partial），收盘后必须重拉覆盖——杜绝把盘中数据当收盘价。
    （节假日按工作日启发判断，代价是一次无害的空拉取，不会漏数据。）
    """
    if now.weekday() < 5:
        return False
    d = now.date()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return last.date() >= d


def _fetch_start(last: pd.Timestamp, now: datetime,
                 force_since: str | None = None) -> str:
    """计算增量拉取起点（YYYYMMDD）。

    force_since 强制从该日期重拉（修复历史数据用）；
    本地最后日期就是今天 → 重拉当日行，用完整数据覆盖盘中 partial bar。
    """
    if force_since:
        return force_since
    if last.date() == now.date():
        return now.strftime("%Y%m%d")
    return (last + timedelta(days=1)).strftime("%Y%m%d")


def fetch_daily(code: str, start: str, end: str,
                limiter: RateLimiter | None = None,
                source=None) -> pd.DataFrame:
    """下载单标的日线。start/end 格式 YYYYMMDD。失败重试 RETRY 次。

    数据源经 get_source(source) 解析（None=配置 / 源名 / Source 对象），
    重试与退避在 loader 层，对所有源统一生效。
    """
    src = get_source(source)
    last_err: Exception | None = None
    for attempt in range(RETRY):
        try:
            if limiter is not None:
                limiter.acquire()
            return src.fetch_daily(code, start, end)
        except Exception as e:  # 数据源异常类型不稳定，统一兜底重试
            last_err = e
            time.sleep(5 * (2 ** attempt))  # 限流场景需要较长的退避：5/10/20s
    raise RuntimeError(f"{code} 下载失败（重试 {RETRY} 次）: {last_err}")


def _check_adjust_compat(store_dir, codes: list[str], src) -> None:
    """5.8 一致性守卫：配置源与存量数据 adjust 不一致 → 拒绝增量更新。

    绝不混拼不同复权方式的数据；换源必须走全量重拉流程（自动备份）。
    无 metadata 的存量文件按 eastmoney/qfq 默认处理（read_parquet_meta），
    与东财源一致，不触发重拉。
    """
    for code in codes:
        path = by_code_path(store_dir, code)
        if not path.exists():
            continue
        meta = read_parquet_meta(path)
        if meta["adjust"] != src.adjust:
            raise RuntimeError(
                f"{code} 存量数据为 {meta['source']}/adjust={meta['adjust']}，"
                f"与数据源 {src.name}/adjust={src.adjust} 不一致，拒绝增量更新。"
                f"请运行 update --force-refetch --source {src.name} 走全量重拉流程")


def update_universe(store_dir, codes: list[str], sleep_s: float = 2.0,
                    history_years: int = HISTORY_YEARS, today: str | None = None,
                    max_rounds: int = 3, round_sleep: float = 30.0,
                    on_result=None, force_since: str | None = None,
                    source=None) -> tuple[dict, dict]:
    """增量更新所有标的：读本地最后日期 → 缓存优先 → 只拉缺的部分。

    对失败标的做多轮补拉（最多 max_rounds 轮，轮间冷却 round_sleep 秒）。
    on_result(code, info, err)：每标的完成后的回调（进度可视化用）。
    force_since：强制从该日期（YYYYMMDD）起重拉并覆盖，用于修复历史数据
    （如盘中 partial bar 污染），此时跳过缓存优先。
    source：数据源（None=读配置 / 源名 / Source 对象，测试可注入假源）。

    返回 (results, failures)：
      results[code]  = {"rows", "new_rows", "last_date", "cached"?}
      failures[code] = 错误信息（最后一轮仍失败的）
    """
    src = get_source(source)
    pending = [str(c) for c in codes]  # str 防御：YAML 可能把代码解析成整数
    _check_adjust_compat(store_dir, pending, src)
    today = today or datetime.now().strftime("%Y%m%d")
    limiter = RateLimiter(request_state_path(store_dir))
    results: dict[str, dict] = {}
    failures: dict[str, str] = {}

    for round_i in range(max_rounds):
        if round_i:
            time.sleep(round_sleep)
        failures = {}
        for i, code in enumerate(pending):
            if i:
                time.sleep(sleep_s)
            try:
                results[code] = _update_one(store_dir, code, today,
                                            history_years, limiter,
                                            force_since, src)
                if on_result:
                    on_result(code, results[code], None)
            except Exception as e:
                failures[code] = str(e)
                if on_result:
                    on_result(code, None, str(e))
        pending = list(failures)
        if not pending:
            break

    return results, failures


def _update_one(store_dir, code: str, today: str, history_years: int,
                limiter: RateLimiter, force_since: str | None = None,
                src=None) -> dict:
    """增量更新单标的，返回 {"rows", "new_rows", "last_date"}。"""
    src = get_source(src)
    now = datetime.now()
    path = by_code_path(store_dir, code)
    if path.exists():
        old = pd.read_parquet(path)
        if force_since is None and _is_fresh(old["date"].max(), now):
            return {"rows": len(old), "new_rows": 0,
                    "last_date": old["date"].max().strftime("%Y-%m-%d"),
                    "cached": True}
        start = _fetch_start(old["date"].max(), now, force_since)
    else:
        old = None
        start = force_since or (
            now - timedelta(days=history_years * 365)).strftime("%Y%m%d")

    new = fetch_daily(code, start, today, limiter, src)

    if old is not None and not new.empty:
        df = pd.concat([old, new]).drop_duplicates("date", keep="last")
    elif old is not None:
        df = old
    else:
        df = new

    if df.empty:
        raise RuntimeError("接口返回空数据")

    df = df.sort_values("date").reset_index(drop=True)
    write_by_code(path, df, src.name, src.adjust)  # 每次写入重新盖章（5.8）
    return {
        "rows": len(df),
        "new_rows": len(new),
        "last_date": df["date"].max().strftime("%Y-%m-%d"),
    }


def trade_calendar(store_dir, code: str = "510300") -> pd.DatetimeIndex:
    """交易日历：以基准标的（默认沪深300ETF）的日期序列为准（设计文档 5.1）。"""
    df = pd.read_parquet(by_code_path(store_dir, code), columns=["date"])
    return pd.DatetimeIndex(df["date"])
