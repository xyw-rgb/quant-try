"""信号流水测试：动作分类 + 持仓账本读写。"""
from live.signal import append_signal, classify, last_position


def test_classify_transitions():
    assert classify(None, "AAA") == "开仓"
    assert classify("AAA", "AAA") == "持有"
    assert classify("AAA", "BBB") == "换仓"
    assert classify("AAA", "") == "清仓"
    assert classify(None, "") == "空仓"


def test_signal_ledger_roundtrip(tmp_path):
    csv_path = tmp_path / "signals.csv"
    assert last_position(csv_path) is None          # 无文件 = 空仓

    append_signal("2026-07-27", "", "AAA", "开仓", csv_path)
    assert last_position(csv_path) == "AAA"

    append_signal("2026-07-28", "AAA", "", "清仓", csv_path)
    assert last_position(csv_path) is None          # 空字符串 = 空仓


def test_append_signal_dedup(tmp_path):
    # 与最后一行 (date, target) 相同则跳过：cron 周末/假期重复跑不堆积
    csv_path = tmp_path / "signals.csv"
    assert append_signal("2026-07-31", "", "AAA", "开仓", csv_path) is True
    assert append_signal("2026-07-31", "AAA", "AAA", "持有", csv_path) is False
    assert append_signal("2026-08-03", "AAA", "BBB", "换仓", csv_path) is True
    with open(csv_path, encoding="utf-8") as f:
        assert len(f.read().strip().splitlines()) == 1 + 2  # 表头 + 2 行


def test_old_format_csv_compatible(tmp_path):
    """5.8：旧格式流水（无 source 列）可读；续写按新 header（老行少一列）。"""
    csv_path = tmp_path / "signals.csv"
    csv_path.write_text("date,prev_code,target_code,action\n"
                        "2026-07-27,,AAA,开仓\n", encoding="utf-8")
    assert last_position(csv_path) == "AAA"

    append_signal("2026-07-28", "AAA", "", "清仓", csv_path, source="sina")
    assert last_position(csv_path) is None

    # 新格式文件：source 列落盘
    csv2 = tmp_path / "new.csv"
    append_signal("2026-07-28", "", "AAA", "开仓", csv2, source="sina")
    import csv
    with open(csv2, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["source"] == "sina"
