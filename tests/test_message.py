"""消息构建与盘前播报测试：全部离线，不碰网络与真实缓存。"""
import pandas as pd
import pytest

from live.brief import run_brief
from live.message import build_brief_message, build_signal_message

NAMES = {
    "513330": "恒生互联网ETF", "159985": "豆粕ETF", "510880": "红利ETF",
    "510300": "沪深300ETF", "510500": "中证500ETF", "159915": "创业板ETF",
}
# 已知排名：513330(1) 159985(2) 510880(3) 510300(4) 510500(5) 159915(6)
FACTOR_ROW = pd.Series({
    "513330": 0.103, "159985": 0.064, "510880": 0.041,
    "510300": 0.020, "510500": -0.010, "159915": -0.050,
})
# 全负动量（绝对动量过滤触发空仓/清仓的场景）
NEG_ROW = pd.Series({"510300": -0.02, "513330": -0.03, "159985": -0.05})
HOLD_BUFFER = 3


class TestSignalMessage:
    def test_switch(self):
        title, content = build_signal_message(
            "2026-07-28", "换仓", "510300", "513330",
            FACTOR_ROW, NAMES, HOLD_BUFFER)
        assert title == "【量化信号】2026-07-28 收盘信号"
        assert "时间: 2026-07-28（数据截至今日收盘）" in content
        assert "动作: 换仓 510300 → 513330" in content
        assert "513330 恒生互联网ETF | 仓位 100% | 动量 +10.3%" in content
        assert "1. 513330 恒生互联网ETF +10.3%" in content
        assert "3. 510880 红利ETF +4.1%" in content
        # 大白话：原持仓跌至第 4，跌出前 3 名缓冲区，换至第 1 名
        assert "原持仓 510300 动量排名跌至第 4，已跌出前 3 名缓冲区" in content
        assert "换仓至排名第 1 的 513330" in content

    def test_hold(self):
        _, content = build_signal_message(
            "2026-07-28", "持有", "159985", "159985",
            FACTOR_ROW, NAMES, HOLD_BUFFER)
        assert "动作: 持有" in content
        assert "159985 豆粕ETF | 仓位 100% | 动量 +6.4%" in content
        assert "159985 当前动量排名第 2，未跌出前 3 名缓冲区，继续持有" in content

    def test_open(self):
        _, content = build_signal_message(
            "2026-07-28", "开仓", "", "513330",
            FACTOR_ROW, NAMES, HOLD_BUFFER)
        assert "动作: 开仓 513330" in content
        assert "此前为空仓，513330 动量排名第 1 且为正（+10.3%）" in content

    def test_close(self):
        _, content = build_signal_message(
            "2026-07-28", "清仓", "510300", "",
            NEG_ROW, NAMES, HOLD_BUFFER)
        assert "动作: 清仓 510300" in content
        assert "空仓（不持有任何标的）" in content
        assert "510300 跌出缓冲区，且当前第 1 名动量为负（绝对动量过滤）" in content

    def test_empty(self):
        _, content = build_signal_message(
            "2026-07-28", "空仓", "", "",
            NEG_ROW, NAMES, HOLD_BUFFER)
        assert "动作: 空仓" in content
        assert "所有标的动量均不为正，继续空仓观望" in content


class TestBriefMessage:
    def test_hold_no_rebalance(self):
        title, content = build_brief_message(
            "2026-07-29 09:07", "2026-07-28", "513330",
            FACTOR_ROW, NAMES, HOLD_BUFFER, action="持有")
        assert title == "【量化播报】2026-07-29 盘前"
        assert "时间: 2026-07-29 09:07（基于 07-28 收盘数据）" in content
        assert "动作: 持有（今日无调仓）" in content
        assert "今日持仓:" in content
        assert "513330 恒生互联网ETF | 仓位 100% | 动量 +10.3%" in content
        assert "说明:" in content

    def test_rebalance_today(self):
        _, content = build_brief_message(
            "2026-07-29 09:07", "2026-07-28", "513330",
            FACTOR_ROW, NAMES, HOLD_BUFFER, prev="510300", action="换仓")
        assert "动作: 今日开盘需调仓: 卖出 510300 买入 513330" in content
        assert "换仓至排名第 1 的 513330" in content

    def test_empty_position(self):
        _, content = build_brief_message(
            "2026-07-29 09:07", "2026-07-28", "",
            NEG_ROW, NAMES, HOLD_BUFFER, action="空仓")
        assert "动作: 空仓（今日无调仓）" in content
        assert "空仓（不持有任何标的）" in content


_CFG = """\
universe:
  "510300": 沪深300ETF
strategy:
  factor: momentum
  lookback: 25
  top_n: 1
  hold_buffer: 3
  abs_momentum_filter: true
"""


class TestRunBrief:
    def _write_cfg(self, tmp_path):
        p = tmp_path / "cfg.yaml"
        p.write_text(_CFG, encoding="utf-8")
        return str(p)

    def test_stale_data_aborts(self, monkeypatch, tmp_path):
        # 宽表最后日期远在 4 天前 → 昨晚 signal 没跑成，退出码 2
        close = pd.DataFrame(
            {"510300": [1.0] * 40},
            index=pd.bdate_range("2020-01-06", periods=40))
        monkeypatch.setattr("data.wide.check_freshness", lambda s, c: [])
        monkeypatch.setattr("data.wide.load_wide", lambda s, f: close)
        monkeypatch.setattr("live.brief.notify", lambda *a, **k: None)
        assert run_brief(self._write_cfg(tmp_path)) == 2

    def test_fresh_data_pushes(self, monkeypatch, tmp_path):
        close = pd.DataFrame(
            {"510300": [1.0 + i * 0.01 for i in range(40)]},
            index=pd.bdate_range(end=pd.Timestamp.now().normalize(),
                                 periods=40))
        sent = {}
        monkeypatch.setattr("data.wide.check_freshness", lambda s, c: [])
        monkeypatch.setattr("data.wide.load_wide", lambda s, f: close)
        monkeypatch.setattr("live.brief.notify", lambda *a, **k: None)
        monkeypatch.setattr("live.brief.last_signal_row", lambda: {
            "date": "2026-07-28", "prev_code": "", "target_code": "510300",
            "action": "持有", "source": "eastmoney"})
        monkeypatch.setattr("live.brief.push_pushplus",
                            lambda t, c: sent.update(title=t, content=c)
                            or True)
        assert run_brief(self._write_cfg(tmp_path)) == 0
        assert sent["title"].startswith("【量化播报】")
        assert "510300 沪深300ETF | 仓位 100%" in sent["content"]
