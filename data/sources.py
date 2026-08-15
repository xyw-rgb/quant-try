"""多源数据层（设计文档 5.8）：Source 协议 + 注册表。

动机：akshare 依赖东财等免费接口，存在隐性限流（按请求拒绝 → 硬封 IP）。
数据源必须可一行配置切换（settings.yaml 的 data_source），但切换必须保证
语义一致，绝不允许不同复权方式的数据混拼——每个 Source 必须声明 adjust。

统一输出 schema：date/open/high/low/close/volume，
date 为 datetime64[ns]，按 date 升序。
代码格式转换（510300 ↔ sh510300 / 510300.SH）封装在各 Source 内部，
不泄漏到 loader。

新增数据源的唯一要求：写一个类并注册——

    @register("my_source")
    class MySource(DataSource):
        name = "my_source"
        adjust = "qfq"
        emergency_only = False
        def fetch_daily(self, code, start, end): ...
"""
from __future__ import annotations

from typing import Literal

import pandas as pd
import yaml

SCHEMA = ["date", "open", "high", "low", "close", "volume"]

# akshare fund_etf_hist_em 返回中文列名，统一重命名为英文
EM_COLUMNS = {"日期": "date", "开盘": "open", "收盘": "close",
              "最高": "high", "最低": "low", "成交量": "volume"}

REGISTRY: dict[str, type["DataSource"]] = {}


def register(name: str):
    def deco(cls: type["DataSource"]) -> type["DataSource"]:
        REGISTRY[name] = cls
        return cls
    return deco


def get_source(source=None) -> "DataSource":
    """拿数据源实例：None=读配置 data_source；str=源名；Source 对象=直接返回（测试注入）。"""
    if isinstance(source, DataSource):
        return source
    if source is None:
        from settings import load_settings
        source = load_settings().get("data_source", "eastmoney")
    if source not in REGISTRY:
        raise KeyError(f"未注册的数据源: {source}（已有: {sorted(REGISTRY)}）")
    return REGISTRY[source]()


class DataSource:
    """数据源协议：统一输出 schema + 复权方式声明（5.8）。"""

    name: str
    adjust: Literal["qfq", "hfq", "none"]   # 必须声明复权方式
    emergency_only: bool                    # 是否仅供应急（信号仅供观察）

    def fetch_daily(self, code: str, start: str, end: str) -> pd.DataFrame:
        """下载单标的日线，start/end 格式 YYYYMMDD，输出统一 schema。"""
        raise NotImplementedError


def _empty() -> pd.DataFrame:
    """空表兜底：已是最新时接口返回空数据，保持 schema 一致。"""
    return pd.DataFrame(columns=SCHEMA, dtype=object).astype(
        {"date": "datetime64[ns]"})


def _to_date(s, **kw) -> pd.Series:
    """统一 date 列为 datetime64[ns]（pandas 3 字符串推断可能给 us 精度）。"""
    return pd.to_datetime(s, **kw).astype("datetime64[ns]")


def _sina_symbol(code: str) -> str:
    """510300 → sh510300，159915 → sz159915（5 开头沪市，其余深市）。"""
    return ("sh" if code.startswith("5") else "sz") + code


def _ts_code(code: str) -> str:
    """510300 → 510300.SH，159915 → 159915.SZ（tushare 代码格式）。"""
    return f"{code}.{'SH' if code.startswith('5') else 'SZ'}"


@register("eastmoney")
class EastMoneySource(DataSource):
    """东方财富（akshare fund_etf_hist_em），前复权，默认源。"""

    name = "eastmoney"
    adjust = "qfq"
    emergency_only = False

    def fetch_daily(self, code: str, start: str, end: str) -> pd.DataFrame:
        import akshare as ak
        raw = ak.fund_etf_hist_em(symbol=code, period="daily",
                                  start_date=start, end_date=end, adjust="qfq")
        if raw is None or raw.empty:  # 已是最新时接口返回空表（无列）
            return _empty()
        df = raw.rename(columns=EM_COLUMNS)[SCHEMA].copy()
        df["date"] = _to_date(df["date"])
        return df.sort_values("date").reset_index(drop=True)


@register("sina")
class SinaSource(DataSource):
    """新浪应急源（akshare fund_etf_hist_sina），不复权，带手铐：

    emergency_only=True——跑出的信号仅供观察，不用于实际交易（5.8 使用纪律）。
    诚实预期：只是"应急桥"撑过封禁期，长期用会系统性扭曲动量因子
    （高分红标的的分红跳空被误读为暴跌）。
    """

    name = "sina"
    adjust = "none"
    emergency_only = True

    def fetch_daily(self, code: str, start: str, end: str) -> pd.DataFrame:
        import akshare as ak
        raw = ak.fund_etf_hist_sina(symbol=_sina_symbol(code))
        if raw is None or raw.empty:
            return _empty()
        df = raw.rename(columns=str.lower)[SCHEMA].copy()
        df["date"] = _to_date(df["date"])
        for col in SCHEMA[1:]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df[df["date"] >= pd.to_datetime(start)]
        df = df[df["date"] <= pd.to_datetime(end)]
        return df.sort_values("date").reset_index(drop=True)


def _load_tushare_token() -> str:
    """token 从 config/local.yaml 读（不入库，模板见 local.yaml.example）。"""
    from settings import ROOT
    p = ROOT / "config" / "local.yaml"
    if not p.exists():
        raise RuntimeError(
            "缺少 config/local.yaml：请参照 config/local.yaml.example "
            "填入 tushare_token（https://tushare.pro 注册获取）")
    token = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) \
        .get("tushare_token")
    if not token:
        raise RuntimeError("config/local.yaml 中缺少 tushare_token")
    return str(token)


@register("tushare")
class TushareSource(DataSource):
    """tushare pro 源：fund_daily 原始价 + fund_adj 复权因子算前复权。

    fund_adj 需要积分权限；不可用时直接报错——应急备用不允许用
    adjust="none" 蒙混（复权方式声明必须与数据实际一致）。
    """

    name = "tushare"
    adjust = "qfq"
    emergency_only = False

    def __init__(self, token: str | None = None):
        import tushare as ts
        self._pro = ts.pro_api(token or _load_tushare_token())

    def fetch_daily(self, code: str, start: str, end: str) -> pd.DataFrame:
        ts_code = _ts_code(code)
        daily = self._pro.fund_daily(ts_code=ts_code,
                                     start_date=start, end_date=end)
        if daily is None or daily.empty:
            return _empty()
        try:
            adj = self._pro.fund_adj(ts_code=ts_code,
                                     start_date=start, end_date=end)
        except Exception as e:
            raise RuntimeError(
                f"tushare fund_adj 复权因子接口不可用（多为积分/权限不足）: {e}。"
                "拒绝降级为不复权数据，请修复权限或切换其他数据源") from e
        if adj is None or adj.empty:
            raise RuntimeError(
                "tushare fund_adj 返回空，无法计算前复权价；"
                "拒绝降级为不复权数据，请修复权限或切换其他数据源")

        df = daily.merge(adj[["trade_date", "adj_factor"]],
                         on="trade_date", how="left")
        df = df.sort_values("trade_date").reset_index(drop=True)
        df["adj_factor"] = pd.to_numeric(df["adj_factor"]).ffill()
        # 标准前复权：所有因子除以最新因子再乘（最新交易日价格 = 原始价）
        ratio = df["adj_factor"] / df["adj_factor"].iloc[-1]
        out = pd.DataFrame({
            "date": _to_date(df["trade_date"], format="%Y%m%d"),
            "open": pd.to_numeric(df["open"]) * ratio,
            "high": pd.to_numeric(df["high"]) * ratio,
            "low": pd.to_numeric(df["low"]) * ratio,
            "close": pd.to_numeric(df["close"]) * ratio,
            "volume": pd.to_numeric(df["vol"]),
        })
        return out[SCHEMA].reset_index(drop=True)
