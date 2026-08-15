"""多源数据层测试（5.8）：注册表、代码转换、列映射、metadata 守卫、连续性检查。

全部离线：akshare/tushare 调用一律 monkeypatch，不碰网络。
"""
import pandas as pd
import pytest

from data.continuity import factor_continuity_report
from data.loader import update_universe
from data.paths import by_code_path, read_parquet_meta, write_by_code
from data.sources import (DataSource, EastMoneySource, SinaSource,
                          TushareSource, get_source)

SCHEMA = ["date", "open", "high", "low", "close", "volume"]


def _frame(closes, start="2026-01-05"):
    """构造 by_code 格式的假行情（统一 schema）。"""
    dates = pd.date_range(start, periods=len(closes), freq="B")
    return pd.DataFrame({
        "date": dates, "open": closes, "high": closes, "low": closes,
        "close": closes, "volume": [1000] * len(closes),
    })


class _FakeSource(DataSource):
    """测试注入用假源：不碰网络，fetch_daily 返回固定数据。"""

    def __init__(self, name="fake", adjust="qfq", df=None):
        self.name = name
        self.adjust = adjust
        self.emergency_only = adjust == "none"
        self._df = df if df is not None else _frame([1.0 + i * 0.01
                                                     for i in range(30)])

    def fetch_daily(self, code, start, end):
        return self._df.copy()


class TestRegistry:
    def test_get_known(self):
        src = get_source("eastmoney")
        assert isinstance(src, EastMoneySource)
        assert src.name == "eastmoney"

    def test_get_unknown(self):
        with pytest.raises(KeyError, match="未注册的数据源"):
            get_source("nope")

    def test_instance_passthrough(self):
        fake = _FakeSource()
        assert get_source(fake) is fake

    def test_declarations(self):
        # 复权方式/应急标记是语义契约：by_code 绝不混拼不同复权方式
        assert EastMoneySource.adjust == "qfq"
        assert EastMoneySource.emergency_only is False
        assert SinaSource.adjust == "none"
        assert SinaSource.emergency_only is True
        assert TushareSource.adjust == "qfq"
        assert TushareSource.emergency_only is False


class _FakePro:
    """假 tushare pro_api：记录 ts_code，返回固定原始价与复权因子。"""

    def __init__(self, adj_raises=False):
        self.calls = []
        self.adj_raises = adj_raises

    def fund_daily(self, ts_code, start_date, end_date):
        self.calls.append(ts_code)
        return pd.DataFrame({
            "ts_code": [ts_code, ts_code],
            "trade_date": ["20260105", "20260106"],
            "open": [4.0, 4.1], "high": [4.2, 4.3], "low": [3.9, 4.0],
            "close": [4.1, 4.2], "vol": [1000.0, 1100.0],
        })

    def fund_adj(self, ts_code, start_date, end_date):
        if self.adj_raises:
            raise RuntimeError("抱歉，您没有访问该接口的权限")
        return pd.DataFrame({
            "ts_code": [ts_code, ts_code],
            "trade_date": ["20260105", "20260106"],
            "adj_factor": [2.0, 1.0],
        })


class TestTushareSource:
    def _make(self, monkeypatch, pro):
        monkeypatch.setattr("tushare.pro_api", lambda token: pro)
        return TushareSource(token="fake-token")

    def test_code_format_and_qfq(self, monkeypatch):
        pro = _FakePro()
        src = self._make(monkeypatch, pro)
        df = src.fetch_daily("510300", "20260101", "20260131")
        assert pro.calls == ["510300.SH"]            # 代码格式转换
        assert list(df.columns) == SCHEMA
        assert str(df["date"].dtype) == "datetime64[ns]"
        assert df["date"].is_monotonic_increasing
        # 前复权：close × adj_factor / 最新 adj_factor
        # 因子 [2.0, 1.0] → 首日 close 4.1×2/1=8.2，末日 4.2×1/1=4.2（=原始价）
        assert df["close"].tolist() == pytest.approx([8.2, 4.2])
        assert df["open"].tolist() == pytest.approx([8.0, 4.1])
        assert df["volume"].tolist() == [1000.0, 1100.0]   # vol → volume

    def test_sz_code(self, monkeypatch):
        pro = _FakePro()
        src = self._make(monkeypatch, pro)
        src.fetch_daily("159915", "20260101", "20260131")
        assert pro.calls == ["159915.SZ"]

    def test_adj_permission_denied_raises(self, monkeypatch):
        # fund_adj 权限不足 → 明确报错，拒绝降级为不复权数据
        src = self._make(monkeypatch, _FakePro(adj_raises=True))
        with pytest.raises(RuntimeError, match="fund_adj"):
            src.fetch_daily("510300", "20260101", "20260131")

    def test_missing_token_file(self, monkeypatch, tmp_path):
        monkeypatch.setattr("settings.ROOT", tmp_path)
        with pytest.raises(RuntimeError, match="local.yaml"):
            TushareSource()


class TestSinaSource:
    def _fake_sina(self, captured):
        def fake(symbol):
            captured["symbol"] = symbol
            return pd.DataFrame({
                "date": ["2026-01-05", "2026-01-06"],
                "open": ["4.0", "4.1"], "high": ["4.2", "4.3"],
                "low": ["3.9", "4.0"], "close": ["4.1", "4.2"],
                "volume": ["1000", "1100"],
            })
        return fake

    def test_sh_prefix_and_mapping(self, monkeypatch):
        captured = {}
        monkeypatch.setattr("akshare.fund_etf_hist_sina",
                            self._fake_sina(captured))
        df = SinaSource().fetch_daily("510300", "20260101", "20260131")
        assert captured["symbol"] == "sh510300"
        assert list(df.columns) == SCHEMA
        assert str(df["date"].dtype) == "datetime64[ns]"
        assert df["close"].tolist() == [4.1, 4.2]
        assert df["volume"].tolist() == [1000, 1100]

    def test_sz_prefix(self, monkeypatch):
        captured = {}
        monkeypatch.setattr("akshare.fund_etf_hist_sina",
                            self._fake_sina(captured))
        SinaSource().fetch_daily("159915", "20260101", "20260131")
        assert captured["symbol"] == "sz159915"


class TestParquetMeta:
    def test_roundtrip(self, tmp_path):
        p = tmp_path / "x.parquet"
        write_by_code(p, _frame([1.0, 2.0]), "sina", "none")
        assert read_parquet_meta(p) == {"source": "sina", "adjust": "none"}
        df = pd.read_parquet(p)  # 数据本体不受 metadata 影响
        assert df["close"].tolist() == [1.0, 2.0]

    def test_legacy_defaults(self, tmp_path):
        # 无 metadata 的存量文件按已知来源 eastmoney/qfq 默认处理
        p = tmp_path / "x.parquet"
        _frame([1.0]).to_parquet(p, index=False)
        assert read_parquet_meta(p) == {"source": "eastmoney", "adjust": "qfq"}


class TestAdjustGuard:
    def test_mismatch_rejected(self, tmp_path):
        # 存量 qfq + 配置 none 源 → 拒绝增量更新，提示全量重拉流程
        write_by_code(by_code_path(tmp_path, "510300"), _frame([1.0, 2.0]),
                      "eastmoney", "qfq")
        with pytest.raises(RuntimeError, match="force-refetch"):
            update_universe(tmp_path, ["510300"], sleep_s=0,
                            source=_FakeSource("sina", "none"))

    def test_legacy_file_compatible_with_eastmoney(self, tmp_path):
        # 无 metadata 存量文件（默认 eastmoney/qfq）与东财源一致 → 正常
        p = by_code_path(tmp_path, "510300")
        p.parent.mkdir(parents=True)
        _frame([1.0 + i * 0.01 for i in range(30)]).to_parquet(p, index=False)
        results, failures = update_universe(
            tmp_path, ["510300"], sleep_s=0, round_sleep=0,
            source=_FakeSource("eastmoney", "qfq"),
            today="20260130")
        assert not failures
        assert "510300" in results
        # 下次写入补章
        assert read_parquet_meta(p) == {"source": "eastmoney", "adjust": "qfq"}

    def test_fresh_store_stamps_meta(self, tmp_path):
        results, failures = update_universe(
            tmp_path, ["510300"], sleep_s=0, round_sleep=0,
            source=_FakeSource("tushare", "qfq"), today="20260130")
        assert not failures
        assert results["510300"]["rows"] == 30
        meta = read_parquet_meta(by_code_path(tmp_path, "510300"))
        assert meta == {"source": "tushare", "adjust": "qfq"}


class TestContinuity:
    BASE = [100 + i * 0.1 for i in range(80)]

    def test_identical_passes(self):
        old = {"AAA": _frame(self.BASE)}
        new = {"AAA": _frame([c * 1.001 for c in self.BASE])}  # 等比缩放动量不变
        text, flagged = factor_continuity_report(old, new)
        assert flagged == []
        assert "AAA" in text

    def test_threshold_flags_outlier(self):
        old = {"AAA": _frame(self.BASE), "BBB": _frame(self.BASE)}
        new = {
            "AAA": _frame([c * 1.001 for c in self.BASE]),
            "BBB": _frame(self.BASE[:60]
                          + [c * 1.05 for c in self.BASE[60:]]),  # 尾部跳变 5%
        }
        text, flagged = factor_continuity_report(old, new, lookback=25,
                                                 days=60, threshold=0.005)
        assert flagged == ["BBB"]
        assert "超阈值" in text

    def test_tiny_diff_below_threshold(self):
        base = self.BASE
        old = {"AAA": _frame(base)}
        new = {"AAA": _frame([c * (1 + 1e-4) for c in base])}
        _, flagged = factor_continuity_report(old, new)
        assert flagged == []
