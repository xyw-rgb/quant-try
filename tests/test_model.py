"""排序模型测试：覆盖设计文档 5.4 的全部规则分支。"""
import pandas as pd

from model.rank import target_weights

# 排名: AAA > BBB > CCC > DDD
ROW = pd.Series({"AAA": 0.10, "BBB": 0.08, "CCC": 0.05, "DDD": 0.02})


def test_empty_position_buys_rank1():
    assert target_weights(ROW, held=None) == {"AAA": 1.0}


def test_abs_momentum_filter_blocks_all_negative():
    row = pd.Series({"AAA": -0.01, "BBB": -0.05})
    assert target_weights(row, held=None, abs_momentum_filter=True) == {}
    # 关闭过滤则买第 1 名
    assert target_weights(row, held=None, abs_momentum_filter=False) == {"AAA": 1.0}


def test_held_within_buffer_keeps():
    # 持有 BBB（第 2 名），hold_buffer=3 → 不动
    assert target_weights(ROW, held="BBB", hold_buffer=3) == {"BBB": 1.0}
    # 持有 CCC（第 3 名）→ 仍不动
    assert target_weights(ROW, held="CCC", hold_buffer=3) == {"CCC": 1.0}


def test_held_outside_buffer_switches_to_rank1():
    # 持有 DDD（第 4 名）> buffer 3 → 换到第 1 名 AAA
    assert target_weights(ROW, held="DDD", hold_buffer=3) == {"AAA": 1.0}


def test_held_with_nan_factor_is_sold():
    row = pd.Series({"AAA": 0.10, "BBB": float("nan")})
    assert target_weights(row, held="BBB") == {"AAA": 1.0}


def test_switch_respects_filter():
    # 全部动量为负：持仓跌出缓冲 → 卖出后空仓
    row = pd.Series({"AAA": -0.01, "DDD": -0.20})
    assert target_weights(row, held="DDD", hold_buffer=1) == {}


def test_all_nan_returns_empty():
    row = pd.Series({"AAA": float("nan"), "BBB": float("nan")})
    assert target_weights(row, held=None) == {}


def test_rank_hysteresis_sequence():
    # 设计文档 5.4 的场景：AAA 从第 1 滑到第 2 → 不动；跌到第 4 → 换仓
    day1 = pd.Series({"AAA": 0.10, "BBB": 0.08, "CCC": 0.05, "DDD": 0.02})
    day2 = pd.Series({"BBB": 0.11, "AAA": 0.09, "CCC": 0.05, "DDD": 0.02})
    day3 = pd.Series({"BBB": 0.11, "CCC": 0.09, "DDD": 0.08, "AAA": 0.02})

    held = list(target_weights(day1, held=None))[0]          # 买入 AAA
    assert held == "AAA"
    held = list(target_weights(day2, held=held))[0]          # AAA 第 2，持有
    assert held == "AAA"
    new = target_weights(day3, held=held)                    # AAA 第 4，换仓
    assert new == {"BBB": 1.0}
    assert list(target_weights(day2, held="BBB"))[0] == "BBB"  # 重回第 1 前已持有则不动
