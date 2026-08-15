"""参数集成投票测试（5.4a）：全部离线合成数据，手工可验。

标的 AAA/BBB/C/D，hold_buffer=3、top_n=1、绝对动量过滤开启。
因子帧直接手工构造（不经过价格数据），每个窗口的投票行为可逐步推导。
"""
import pandas as pd
import pytest

from backtest.engine import run_backtest
from factors.momentum import compute as momentum
from model.ensemble import ensemble_signals
from model.rank import target_weights

CODES = ["AAA", "BBB", "C", "D"]

# 常用因子行（键: 情形）
ROW_AAA_TOP = {"AAA": 0.10, "BBB": 0.05, "C": 0.03, "D": 0.01}
ROW_BBB_TOP = {"BBB": 0.10, "C": 0.05, "D": 0.03, "AAA": 0.01}   # AAA 跌出前3
ROW_C_TOP = {"C": 0.10, "BBB": 0.05, "D": 0.03, "AAA": 0.01}     # AAA 跌出前3
ROW_C_TOP_BBB_OUT = {"C": 0.10, "AAA": 0.05, "D": 0.03, "BBB": 0.01}  # BBB 跌出前3


def _fv(rows: list[dict], dates) -> pd.DataFrame:
    return pd.DataFrame(rows, index=dates)[CODES]


class TestVoting:
    DATES = pd.bdate_range("2026-07-27", periods=4)  # 周一~周四

    def _scenario1(self):
        """d3 两票切 BBB；d4 w10/w25 各依自身滞回状态切 C（独立性关键）。"""
        w10 = _fv([ROW_AAA_TOP, ROW_AAA_TOP, ROW_BBB_TOP, ROW_C_TOP_BBB_OUT],
                  self.DATES)
        w20 = _fv([ROW_AAA_TOP, ROW_AAA_TOP, ROW_BBB_TOP, ROW_BBB_TOP],
                  self.DATES)
        w25 = _fv([ROW_AAA_TOP, ROW_AAA_TOP, ROW_AAA_TOP, ROW_C_TOP],
                  self.DATES)
        return {10: w10, 20: w20, 25: w25}

    def test_majority_switch(self):
        # ≥2 票一致 → 切换；d4 两票 C → 切 C
        s = ensemble_signals(self._scenario1())
        assert s.tolist() == ["AAA", "AAA", "BBB", "C"]

    def test_virtual_state_independent(self):
        # d3 实际已切 BBB，但 w25 的虚拟持仓仍是 AAA（不向实际持仓收敛）：
        # d4 w25 因子中 AAA 跌至第 4 → 卖出并买第 1 名 C → 投 C；
        # 若状态被实际持仓污染（held=BBB，BBB 排名第 2 在缓冲区内），它会投 BBB，
        # d4 结果将是 BBB 而非 C。
        s = ensemble_signals(self._scenario1())
        assert s.iloc[3] == "C"

    def test_split_votes_maintain(self):
        # 三票分散（BBB/C/AAA）→ 维持当前实际持仓
        w10 = _fv([ROW_AAA_TOP, ROW_AAA_TOP, ROW_BBB_TOP, ROW_BBB_TOP],
                  self.DATES)
        w20 = _fv([ROW_AAA_TOP, ROW_AAA_TOP, ROW_C_TOP, ROW_C_TOP], self.DATES)
        w25 = _fv([ROW_AAA_TOP] * 4, self.DATES)
        s = ensemble_signals({10: w10, 20: w20, 25: w25})
        assert s.tolist() == ["AAA", "AAA", "AAA", "AAA"]

    def test_no_votes_maintain(self):
        # 全负动量且旧持仓跌出缓冲区 → 各窗口目标为空（绝对动量过滤），
        # 无票 → 仍维持当前实际持仓
        neg1 = {"BBB": -0.01, "C": -0.02, "D": -0.03, "AAA": -0.04}
        neg2 = {"C": -0.01, "BBB": -0.02, "D": -0.03, "AAA": -0.04}
        neg3 = {"D": -0.01, "BBB": -0.02, "C": -0.03, "AAA": -0.04}
        w10 = _fv([ROW_AAA_TOP, ROW_AAA_TOP, neg1, neg1], self.DATES)
        w20 = _fv([ROW_AAA_TOP, ROW_AAA_TOP, neg2, neg2], self.DATES)
        w25 = _fv([ROW_AAA_TOP, ROW_AAA_TOP, neg3, neg3], self.DATES)
        s = ensemble_signals({10: w10, 20: w20, 25: w25})
        assert s.tolist() == ["AAA", "AAA", "AAA", "AAA"]

    def test_weekly_only_changes_on_week_first_day(self):
        # 2026-07-27 是周一；d3=07-29(周三) 多数票切 BBB，
        # weekly 模式下要到 08-03(下周一, ISO 周首个交易日) 才生效
        dates = pd.bdate_range("2026-07-27", periods=7)  # 07-27 ~ 08-04
        rows_a = [ROW_AAA_TOP] * 2 + [ROW_BBB_TOP] * 5
        w10 = w20 = _fv(rows_a, dates)
        w25 = _fv([ROW_AAA_TOP] * 7, dates)
        frames = {10: w10, 20: w20, 25: w25}

        daily = ensemble_signals(frames)
        assert daily.loc["2026-07-29"] == "BBB"   # 每日检查：周三即切换

        weekly = ensemble_signals(frames, weekly=True)
        assert weekly.loc["2026-07-29"] == "AAA"  # 非周首日：不许变
        assert weekly.loc["2026-07-31"] == "AAA"
        assert weekly.loc["2026-08-03"] == "BBB"  # 下周首个交易日：允许变
        assert weekly.loc["2026-08-04"] == "BBB"

    def test_no_lookahead(self):
        # 截断重跑：前段输出必须与全量逐位一致
        frames = self._scenario1()
        full = ensemble_signals(frames)
        cut = self.DATES[2]
        truncated = ensemble_signals({w: fv.loc[:cut]
                                      for w, fv in frames.items()})
        pd.testing.assert_series_equal(full.loc[:cut], truncated)


class TestRebalanceGating:
    """rebalance 门控（7.4）：月度 = 自然月首个交易日才允许变化；
    单窗口输入 quorum=1，退化为单策略 + 门控。"""

    # 2026-07-01 是周三；08-01/02 是周末 → 8 月首个交易日是 08-03（周一）
    DATES = pd.bdate_range("2026-07-01", periods=45)  # 07-01 ~ 08-28

    def _frames(self):
        # 07-15 及以前 AAA 居首；07-16 起 BBB 居首（AAA 跌出前 3）
        n_aaa = 11  # 07-01 ~ 07-15
        fv = _fv([ROW_AAA_TOP] * n_aaa
                 + [ROW_BBB_TOP] * (len(self.DATES) - n_aaa), self.DATES)
        return {120: fv}

    def test_monthly_only_changes_on_month_first_day(self):
        frames = self._frames()
        daily = ensemble_signals(frames, rebalance="daily")
        assert daily.loc["2026-07-16"] == "BBB"      # 每日模式：月中即切换

        monthly = ensemble_signals(frames, rebalance="monthly")
        assert monthly.loc["2026-07-16"] == "AAA"    # 非月首日：不许变
        assert monthly.loc["2026-07-31"] == "AAA"
        assert monthly.loc["2026-08-03"] == "BBB"    # 8 月首个交易日：允许变
        assert monthly.loc["2026-08-04"] == "BBB"

    def test_single_window_degenerates_to_single_strategy(self):
        # quorum=1 退化：与手写单策略逐日循环逐位一致（含动量转空 → 空仓）
        dates = pd.bdate_range("2026-07-27", periods=5)
        # d5 全负动量且持仓 BBB 跌至第 4（出缓冲区）→ 绝对动量过滤 → 空仓
        neg = {"AAA": -0.01, "C": -0.02, "D": -0.03, "BBB": -0.04}
        fv = _fv([ROW_AAA_TOP, ROW_AAA_TOP, ROW_BBB_TOP, ROW_BBB_TOP, neg],
                 dates)
        held, sig = None, {}
        for d in dates:  # 参考实现：单策略逐日 target_weights
            t = target_weights(fv.loc[d], held=held, top_n=1, hold_buffer=3,
                               abs_momentum_filter=True)
            held = next(iter(t), None)
            sig[d] = held or ""
        expected = pd.Series(sig)
        assert expected.iloc[-1] == ""               # 动量转空 → 空仓
        actual = ensemble_signals({120: fv}, rebalance="daily")
        pd.testing.assert_series_equal(actual, expected.rename(
            "ensemble_target"))

    def test_weekly_alias_compatible(self):
        frames = TestVoting()._scenario1()
        pd.testing.assert_series_equal(
            ensemble_signals(frames, weekly=True),
            ensemble_signals(frames, rebalance="weekly"))
        pd.testing.assert_series_equal(
            ensemble_signals(frames, weekly=False),
            ensemble_signals(frames, rebalance="daily"))

    def test_invalid_rebalance_raises(self):
        with pytest.raises(ValueError, match="rebalance"):
            ensemble_signals(self._frames(), rebalance="biweekly")

    def test_monthly_no_lookahead(self):
        # 1c 形态（单窗口 + 月度）截断重跑：前段逐位一致
        frames = self._frames()
        full = ensemble_signals(frames, rebalance="monthly")
        cut = pd.Timestamp("2026-07-20")
        truncated = ensemble_signals({120: frames[120].loc[:cut]},
                                     rebalance="monthly")
        pd.testing.assert_series_equal(full.loc[:cut], truncated)


class TestEngineSignalSeries:
    """引擎 signal_series 模式：与 target_weights 单窗口路径结果一致（无侵入）。"""

    def _data(self):
        dates = pd.bdate_range("2026-01-05", periods=60)
        aaa = [100 * 1.01 ** i for i in range(40)] + [100 * 1.01 ** 40] * 20
        bbb = [100.0] * 40 + [100 * 1.02 ** i for i in range(20)]
        close = pd.DataFrame({"AAA": aaa, "BBB": bbb}, index=dates)
        return close, close.copy()

    def test_equivalent_to_single_window_path(self):
        close, open_ = self._data()
        fv = momentum(close, lookback=10)

        held, sig = None, {}
        for d in close.index:  # 复现单窗口逐日信号逻辑
            t = target_weights(fv.loc[d], held=held, top_n=1, hold_buffer=3,
                               abs_momentum_filter=True)
            held = next(iter(t), None)
            sig[d] = held or ""

        kw = dict(top_n=1, hold_buffer=3, abs_momentum_filter=True,
                  initial_cash=100000, commission=0.0001, slippage=0.001)
        r1 = run_backtest(close, open_, fv, **kw)
        r2 = run_backtest(close, open_, None, signal_series=pd.Series(sig), **kw)
        pd.testing.assert_series_equal(r1.nav, r2.nav)
        pd.testing.assert_frame_equal(r1.trades, r2.trades)

    def test_signal_series_actually_drives_trades(self):
        # 防守性检查：signal_series 模式确实发生了交易（不是空仓跑完全程）
        close, open_ = self._data()
        fv = momentum(close, lookback=10)
        s = ensemble_signals({10: fv, 20: fv, 25: fv})  # 三帧相同 = 单窗口
        res = run_backtest(close, open_, None, signal_series=s,
                           initial_cash=100000)
        assert len(res.trades) > 0
        assert res.positions.iloc[-1] in ("AAA", "BBB")
