"""数据层三层保护测试：请求间隔、单日上限、缓存优先。"""
import time
from datetime import datetime, timedelta

import pandas as pd
import pytest

from data.loader import RateLimiter, _fetch_start, _is_fresh


class TestRateLimiter:
    def test_enforces_interval(self, tmp_path):
        rl = RateLimiter(tmp_path / "s.json", min_interval=0.3, daily_limit=10)
        rl.acquire()
        t0 = time.monotonic()
        rl.acquire()
        # 下限是 min_interval，留出系统计时与文件写入的误差余量
        assert time.monotonic() - t0 >= 0.25

    def test_daily_cap_fuses(self, tmp_path):
        state = tmp_path / "s.json"
        rl = RateLimiter(state, min_interval=0, daily_limit=2)
        rl.acquire()
        rl.acquire()
        with pytest.raises(RuntimeError, match="单日请求上限"):
            rl.acquire()

    def test_cap_persists_across_processes(self, tmp_path):
        # 状态落盘：新实例（模拟新进程）仍受同一上限约束
        state = tmp_path / "s.json"
        rl = RateLimiter(state, min_interval=0, daily_limit=1)
        rl.acquire()
        rl2 = RateLimiter(state, min_interval=0, daily_limit=1)
        with pytest.raises(RuntimeError, match="单日请求上限"):
            rl2.acquire()


class TestIsFresh:
    # 2026-07-28 是周二；缓存优先只在"今天不是交易日"时生效
    TUE_CLOSE = datetime(2026, 7, 28, 20, 0)   # 周二收盘后
    TUE_OPEN = datetime(2026, 7, 28, 10, 0)    # 周二盘中

    def test_trading_day_never_fresh(self):
        # 交易日一律重拉：盘中 bar 不完整；本地当日 bar 也可能是盘中拉的
        assert not _is_fresh(pd.Timestamp("2026-07-28"), self.TUE_CLOSE)
        assert not _is_fresh(pd.Timestamp("2026-07-28"), self.TUE_OPEN)
        assert not _is_fresh(pd.Timestamp("2026-07-27"), self.TUE_CLOSE)

    def test_weekend_uses_friday(self):
        # 周日跑：最近交易日是周五，有周五数据即 fresh
        sun = datetime(2026, 8, 2, 12, 0)
        assert _is_fresh(pd.Timestamp("2026-07-31"), sun)
        assert not _is_fresh(pd.Timestamp("2026-07-30"), sun)


class TestFetchStart:
    TUE = datetime(2026, 7, 28, 20, 0)

    def test_last_is_today_refetches_today(self):
        # 本地最后日期就是今天 → 从 today 重拉，覆盖盘中 partial bar
        assert _fetch_start(pd.Timestamp("2026-07-28"), self.TUE) == "20260728"

    def test_normal_increment(self):
        assert _fetch_start(pd.Timestamp("2026-07-27"), self.TUE) == "20260728"

    def test_force_since_wins(self):
        assert _fetch_start(pd.Timestamp("2026-07-28"), self.TUE,
                            force_since="20260701") == "20260701"
